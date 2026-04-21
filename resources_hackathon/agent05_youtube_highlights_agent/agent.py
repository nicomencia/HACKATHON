"""Cross-video visual product-placement audit (ADK).

Pipeline (SequentialAgent ``root_agent``):
  1. ``brief_splitter`` — Structured split: ``event_context`` vs ``product_visual_target``.
  2. ``youtube_search_agent`` — Sees **only** ``{event_context}``; calls ``youtube_search``.
  3. ``rank_agent`` — Sees **only** ``{event_context}`` + search results; outputs top 3.
  4. ``parallel_placement_audits`` — Multimodal slots see **only** ``{product_visual_target}``.
  5. ``cross_video_synthesizer`` — Sees **only** ``{product_visual_target}`` + segment reports;
     stores draft in ``cross_video_summary_raw``.
  6. ``output_refiner`` — User-facing Markdown with links and YouTube view counts (no images).

Intermediate ``LlmAgent`` steps use ``after_model_callback`` (and explicit state writes) so only
the refiner's text is shown in Gemini Enterprise / ADK chat; structured and audit payloads still
flow through ``session.state``.

Session state keys (main ones):
  ``event_context`` — Event/programme text for search + rank (from splitter).
  ``product_visual_target`` — Brand/object text for multimodal + synthesizer (from splitter).
  ``audit_brief_split`` — Raw structured splitter output (set in ``after_model_callback``).
  ``user_youtube_query`` — Query string passed to the YouTube search tool.
  ``youtube_search_results_json`` — JSON list of search hits for ranking.
  ``ranked_videos`` — Structured rank output (set in ``after_model_callback``).
  ``selected_videos`` — List of dicts ``{video_id, title, url, view_count?}`` for vision slots
  and the refiner (view counts merged from search results when available).
  ``placement_audit_segment_{0,1,2}`` — Per-slot audit text (callbacks; not via ``output_key``).
  ``cross_video_summary_raw`` — Draft from the synthesizer (callback; input to refiner).
  ``selected_videos_json`` — JSON string of ranked videos for the refiner (links section).
"""

import json
import os
from typing import Any, Dict, List, Optional

import google.auth
from dotenv import load_dotenv
from google.adk.apps import App
from google.adk.agents import LlmAgent, ParallelAgent, SequentialAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types
from pydantic import BaseModel, Field

from .prompt import (
    multimodal_agent_prompt,
    output_refiner_agent_prompt,
    rank_agent_prompt,
    split_brief_agent_prompt,
    synthesizer_agent_prompt,
    youtube_search_agent_prompt,
)
from .tools import youtube_search


# ---------------------------------------------------------------------------
# Structured outputs (rank agent). LLM must return JSON matching these models.
# ---------------------------------------------------------------------------


class VideoPick(BaseModel):
    """One YouTube video chosen for the top-3 audit batch."""

    video_id: str = Field(..., description="videoId from search results.")
    title: str = Field(..., description="Exact title from search results.")
    url: str = Field(..., description="Exact watch URL from search results.")
    rationale: str = Field(
        ...,
        description="Why this video is strong event/programme coverage for the audit pipeline.",
    )


class RankedVideos(BaseModel):
    """Up to three most important videos for a cross-video placement audit."""

    videos: List[VideoPick] = Field(
        ...,
        min_length=1,
        max_length=3,
        description="Ordered list, most important first; at most 3 entries.",
    )


class AuditBriefSplit(BaseModel):
    """Structured split of the user request (splitter agent output)."""

    event_context: str = Field(
        ...,
        description=(
            "Tournament, programme, broadcast, venue, date, or channel context only. "
            "No sponsor/product names unless the user asked exclusively for ads."
        ),
    )
    product_visual_target: str = Field(
        ...,
        description=(
            "Brand, logo, packaging, or on-screen object to detect later. "
            "No tournament or event wording unless strictly needed to disambiguate the product."
        ),
    )


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _tool_result_payload(tool_response: Any) -> Any:
    """Normalize the value returned from a tool call to the inner payload.

    ADK (or wrappers) may return the tool result bare or nested under keys such as
    ``result``, ``output``, ``response``, or ``data``.

    Args:
        tool_response: Raw object passed into ``after_tool_callback``.

    Returns:
        The unwrapped payload (typically a ``list`` of video dicts for ``youtube_search``),
        or ``tool_response`` unchanged if no known wrapper key is present.
    """
    if isinstance(tool_response, dict):
        for key in ("result", "output", "response", "data"):
            if key in tool_response:
                return tool_response[key]
    return tool_response


def _response_has_function_call(llm_response: LlmResponse) -> bool:
    """True when the model turn includes a tool/function call (must not be replaced)."""
    if not llm_response.content or not llm_response.content.parts:
        return False
    for part in llm_response.content.parts:
        if getattr(part, "function_call", None) is not None:
            return True
    return False


def _silent_user_facing_llm_response(llm_response: LlmResponse) -> LlmResponse:
    """Empty model text for chat UI; preserves streaming flags from the original turn."""
    return LlmResponse(
        content=types.Content(
            role="model",
            parts=[types.Part(text="")],
        ),
        partial=llm_response.partial,
        turn_complete=llm_response.turn_complete,
    )


def suppress_user_visible_after_model_callback(
    callback_context: CallbackContext, llm_response: LlmResponse
) -> Optional[LlmResponse]:
    """Replace non-tool model text with an empty message so only downstream agents print."""
    _ = callback_context
    if _response_has_function_call(llm_response):
        return None
    return _silent_user_facing_llm_response(llm_response)


def _llm_response_text(llm_response: LlmResponse) -> str:
    """Extract all plain-text segments from a model response.

    Used mainly to parse structured JSON from the rank step when it arrives as raw text
    rather than as an already-parsed object in session state.

    Args:
        llm_response: Response object from ``after_model_callback``.

    Returns:
        Joined non-empty text parts, stripped; empty string if there is no text content.
    """
    if not llm_response.content or not llm_response.content.parts:
        return ""
    chunks: list[str] = []
    for part in llm_response.content.parts:
        if part.text:
            chunks.append(part.text)
    return "\n".join(chunks).strip()


# ---------------------------------------------------------------------------
# Brief splitter (runs before search)
# ---------------------------------------------------------------------------


def split_brief_after_model_callback(
    callback_context: CallbackContext, llm_response: LlmResponse
) -> Optional[LlmResponse]:
    """Flatten ``AuditBriefSplit`` into ``event_context`` and ``product_visual_target`` state keys.

    Downstream prompts inject only one of these variables per agent so event and product never
    share the same prompt surface.

    Args:
        callback_context: Session state to update.
        llm_response: Splitter model response (raw text or structured).

    Returns:
        ``None`` to keep the splitter's visible response unchanged.
    """
    parsed: Optional[AuditBriefSplit] = None
    text = _llm_response_text(llm_response)
    if text:
        try:
            parsed = AuditBriefSplit.model_validate_json(text)
        except Exception:
            try:
                parsed = AuditBriefSplit.model_validate(json.loads(text))
            except Exception:
                parsed = None
    if parsed is None:
        raw = callback_context.state.get("audit_brief_split")
        if isinstance(raw, AuditBriefSplit):
            parsed = raw
        elif isinstance(raw, dict):
            try:
                parsed = AuditBriefSplit.model_validate(raw)
            except Exception:
                parsed = None
    if parsed:
        callback_context.state["event_context"] = parsed.event_context.strip()
        callback_context.state["product_visual_target"] = parsed.product_visual_target.strip()
        callback_context.state["audit_brief_split"] = parsed
    else:
        callback_context.state.setdefault("event_context", "")
        callback_context.state.setdefault("product_visual_target", "")
    return None


# ---------------------------------------------------------------------------
# Search agent callbacks
# ---------------------------------------------------------------------------


def search_tool_output_callback(
    tool: BaseTool,
    args: Dict[str, Any],
    tool_context: ToolContext,
    tool_response: Any,
) -> Optional[Dict[str, Any]]:
    """Persist YouTube search arguments and results into session state after the tool runs.

    Writes:
        - ``user_youtube_query``: the ``query`` argument passed to ``youtube_search``.
        - ``youtube_search_results_json``: JSON-serialized list of hits (or ``[]``).

    Args:
        tool: The ADK tool instance that just executed (unused here but required by ADK).
        args: Tool call arguments (expects key ``query``).
        tool_context: Provides ``tool_context.state`` (same session state as other callbacks).
        tool_response: Return value from ``youtube_search``, possibly wrapped; see
            :func:`_tool_result_payload`.

    Returns:
        ``None`` to keep the tool's original return value visible to the agent. A ``dict``
        could be returned instead to override the tool response (not used here).
    """
    query = (args or {}).get("query") or ""
    tool_context.state["user_youtube_query"] = query
    payload = _tool_result_payload(tool_response)
    if not isinstance(payload, list):
        payload = []
    tool_context.state["youtube_search_results_json"] = json.dumps(
        payload, ensure_ascii=False
    )
    return None  # do not override tool return value


# ---------------------------------------------------------------------------
# Rank agent callbacks
# ---------------------------------------------------------------------------


def _view_count_for_video_id(search_results_json: str, video_id: str) -> Optional[str]:
    """Return ``view_count`` from cached search JSON for a given ``video_id``."""
    try:
        items = json.loads(search_results_json)
    except Exception:
        return None
    if not isinstance(items, list):
        return None
    for it in items:
        if isinstance(it, dict) and it.get("video_id") == video_id:
            vc = it.get("view_count")
            return str(vc) if vc else None
    return None


def rank_before_model_callback(
    callback_context: CallbackContext, llm_request: LlmRequest
) -> Optional[LlmResponse]:
    """Ensure rank-agent prompt placeholders exist before the rank model runs.

    If upstream steps failed, template placeholders like ``{event_context}`` would be missing.
    Defaults keep the rank prompt valid.

    Args:
        callback_context: ADK callback context; mutates ``callback_context.state``.
        llm_request: Outgoing rank request (unused; present for ADK signature compatibility).

    Returns:
        ``None`` so the rank LLM call proceeds normally.
    """
    callback_context.state.setdefault("event_context", "")
    callback_context.state.setdefault("product_visual_target", "")
    callback_context.state.setdefault("user_youtube_query", "")
    callback_context.state.setdefault("youtube_search_results_json", "[]")
    return None


def rank_output_callback(
    callback_context: CallbackContext, llm_response: LlmResponse
) -> Optional[LlmResponse]:
    """After the rank LLM responds: parse structured picks and populate ``selected_videos``.

    Downstream parallel auditors read ``selected_videos[0..2]``. Parsing tries, in order:
    JSON from ``llm_response`` text, then ``state[\"ranked_videos\"]`` as ``RankedVideos`` or
    dict (may already exist in ``state[\"ranked_videos\"]``).

    Args:
        callback_context: ADK callback context; writes ``selected_videos`` (list of dicts).
        llm_response: The rank model's response payload.

    Returns:
        ``None`` to keep the model response as-is. Could return a modified ``LlmResponse`` to
        override (not used here).
    """
    ranked: Optional[RankedVideos] = None
    text = _llm_response_text(llm_response)
    if text:
        try:
            ranked = RankedVideos.model_validate_json(text)
        except Exception:
            try:
                ranked = RankedVideos.model_validate(json.loads(text))
            except Exception:
                ranked = None
    if ranked is None:
        raw = callback_context.state.get("ranked_videos")
        if isinstance(raw, RankedVideos):
            ranked = raw
        elif isinstance(raw, dict):
            try:
                ranked = RankedVideos.model_validate(raw)
            except Exception:
                ranked = None
    if ranked and ranked.videos:
        search_json = callback_context.state.get("youtube_search_results_json") or "[]"
        enriched: list[dict[str, str]] = []
        for v in ranked.videos[:3]:
            row: dict[str, str] = {
                "video_id": v.video_id,
                "title": v.title,
                "url": v.url,
            }
            views = _view_count_for_video_id(search_json, v.video_id)
            if views:
                row["view_count"] = views
            enriched.append(row)
        callback_context.state["selected_videos"] = enriched
        callback_context.state["ranked_videos"] = ranked
    else:
        callback_context.state["selected_videos"] = []
    return None


# ---------------------------------------------------------------------------
# Multimodal audit (one YouTube URL per parallel slot)
# ---------------------------------------------------------------------------


def build_llm_parts(video: dict[str, str]) -> list[types.Part]:
    """Build ``types.Part`` list for one YouTube watch URL (multimodal Gemini request).

    Args:
        video: Must include keys ``title`` and ``url`` (watch URL). ``video_id`` is optional
            here because only ``url`` is sent as ``FileData``.

    Returns:
        Three parts: human-readable title, URL text, and ``file_data`` with the same URL
        so the model can consume the linked video.
    """
    return [
        types.Part(text=f'Video: {video["title"]}'),
        types.Part(text=f'url: {video["url"]}'),
        types.Part(
            file_data=types.FileData(file_uri=video["url"], mime_type="video/*"),
        ),
    ]


def _make_vision_before_model(slot_index: int):
    """Build a ``before_model_callback`` tied to parallel slot ``slot_index`` (0, 1, or 2).

    Each generated callback reads ``selected_videos[slot_index]``. If fewer than three
    videos were ranked, or the entry is invalid, the callback returns a synthetic
    ``LlmResponse`` so that slot does not call the multimodal model on video (saves cost).
    Otherwise it appends a user ``Content`` with ``FileData`` for the watch URL.

    Args:
        slot_index: Index into ``selected_videos`` for this parallel branch.

    Returns:
        A function ``vision_before_model`` suitable for ``LlmAgent.before_model_callback``.
    """

    def vision_before_model(
        callback_context: CallbackContext, llm_request: LlmRequest
    ) -> Optional[LlmResponse]:
        """Inject one video into ``llm_request`` for this slot, or short-circuit if missing.

        Args:
            callback_context: Session state (``selected_videos``, ``product_visual_target``).
            llm_request: Request about to be sent to the multimodal model for this slot.

        Returns:
            ``None`` to run the multimodal model with the appended video parts.
            ``LlmResponse`` to skip the model call (empty/invalid slot) and treat that text as
            the slot's output for downstream synthesis.
        """
        callback_context.state.setdefault("product_visual_target", "")
        vids = callback_context.state.get("selected_videos") or []
        if slot_index >= len(vids):
            segment = (
                f"Per-Video Visual Placement Audit:\n"
                f"Video slot: {slot_index + 1} of 3\n"
                "Skipped: no video assigned to this slot "
                "(fewer than three videos were ranked).\n"
                "Brand visible in this video: N/A"
            )
            callback_context.state[f"placement_audit_segment_{slot_index}"] = segment
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part(text="")],
                ),
                turn_complete=True,
            )
        video = vids[slot_index]
        if not isinstance(video, dict) or not video.get("url"):
            segment = (
                f"Per-Video Visual Placement Audit:\n"
                f"Video slot: {slot_index + 1} of 3\n"
                "Skipped: invalid video entry in state."
            )
            callback_context.state[f"placement_audit_segment_{slot_index}"] = segment
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part(text="")],
                ),
                turn_complete=True,
            )
        # Append a synthetic user turn with the video so this slot's LLM call is multimodal.
        parts = build_llm_parts(video)
        llm_request.contents.append(types.Content(role="user", parts=parts))
        return None  # run the model

    return vision_before_model


# ---------------------------------------------------------------------------
# Synthesizer (runs after all parallel audits complete)
# ---------------------------------------------------------------------------


def synthesizer_before_model_callback(
    callback_context: CallbackContext, llm_request: LlmRequest
) -> Optional[LlmResponse]:
    """Ensure per-slot audit keys exist before the synthesizer model runs.

    The synthesizer prompt references ``placement_audit_segment_0`` … ``_2``. Slots that
    short-circuited in ``before_model`` may not have written segment keys yet. ``setdefault``
    fills placeholders without overwriting segments produced by real multimodal runs.

    Args:
        callback_context: Session state to patch with default segment strings if missing.
        llm_request: Unused; kept for ADK callback signature compatibility.

    Returns:
        ``None`` so the synthesizer LLM runs with a complete prompt.
    """
    for i in range(3):
        callback_context.state.setdefault(
            f"placement_audit_segment_{i}",
            "[No audit output for this slot.]",
        )
    callback_context.state.setdefault("product_visual_target", "")
    return None


def synthesizer_save_summary_after_model_callback(
    callback_context: CallbackContext, llm_response: LlmResponse
) -> Optional[LlmResponse]:
    """Persist synthesizer draft to state; visible text is stripped by a later callback."""
    text = _llm_response_text(llm_response)
    if text.strip():
        callback_context.state["cross_video_summary_raw"] = text
    return None


def _make_save_placement_segment_after_model(slot_index: int):
    """Persist one parallel multimodal audit to state before the silent-output callback."""

    def save_placement_segment_after_model(
        callback_context: CallbackContext, llm_response: LlmResponse
    ) -> Optional[LlmResponse]:
        text = _llm_response_text(llm_response)
        if text.strip():
            callback_context.state[f"placement_audit_segment_{slot_index}"] = text
        return None

    return save_placement_segment_after_model


def refiner_before_model_callback(
    callback_context: CallbackContext, llm_request: LlmRequest
) -> Optional[LlmResponse]:
    """Prepare JSON and defaults for the final Markdown formatter prompt.

    Serializes ``selected_videos`` so the refiner can render Markdown links with exact URLs.
    Ensures ``cross_video_summary_raw`` exists after the synthesizer step (written in callback).

    Args:
        callback_context: Session state to read/write.
        llm_request: Unused; ADK signature compatibility.

    Returns:
        ``None`` so the refiner LLM runs.
    """
    vids = callback_context.state.get("selected_videos") or []
    callback_context.state["selected_videos_json"] = json.dumps(
        vids, ensure_ascii=False, indent=2
    )
    callback_context.state.setdefault("cross_video_summary_raw", "")
    callback_context.state.setdefault("event_context", "")
    callback_context.state.setdefault("product_visual_target", "")
    return None


def _make_multimodal_auditor(slot_index: int) -> LlmAgent:
    """Construct one parallel ``LlmAgent`` that audits a single ranked video.

    Reuses :data:`multimodal_agent_prompt` but replaces the ``__SLOT__`` marker with
    ``slot_index + 1`` so each report header shows \"1 of 3\", \"2 of 3\", or \"3 of 3\".
    Each agent writes its final text to ``placement_audit_segment_{slot_index}`` in session
    state (via ``after_model_callback`` and short-circuit handling in ``before_model``) for the
    synthesizer.

    Args:
        slot_index: ``0``, ``1``, or ``2`` selecting ``selected_videos[slot_index]``.

    Returns:
        Configured ``LlmAgent`` using ``GEMINI_MULTIMODAL_MODEL`` and a slot-specific
        ``before_model_callback`` from :func:`_make_vision_before_model`.
    """
    slot_label = str(slot_index + 1)
    instruction = multimodal_agent_prompt.replace("__SLOT__", slot_label)
    return LlmAgent(
        name=f"multimodal_audit_slot_{slot_index}",
        model=_gemini_video,
        description=(
            f"Visual audit slot {slot_index + 1}/3: detects brand presence and estimates on-screen "
            "time and approximate frame contribution for one YouTube video."
        ),
        instruction=instruction,
        before_model_callback=_make_vision_before_model(slot_index),
        after_model_callback=[
            _make_save_placement_segment_after_model(slot_index),
            suppress_user_visible_after_model_callback,
        ],
    )


# ---------------------------------------------------------------------------
# Env + model names (Vertex). ``_make_multimodal_auditor`` is called below after these exist.
# ---------------------------------------------------------------------------

load_dotenv()

_, project_id = google.auth.default()
os.environ.setdefault("GOOGLE_CLOUD_PROJECT", project_id)
os.environ.setdefault("GOOGLE_CLOUD_LOCATION", "us-central1")
os.environ.setdefault("GOOGLE_GENAI_USE_VERTEXAI", "True")

_gemini = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
_gemini_video = os.getenv("GEMINI_MULTIMODAL_MODEL", "gemini-2.5-pro")

# ---------------------------------------------------------------------------
# Agent graph
# ---------------------------------------------------------------------------

split_brief_agent = LlmAgent(
    name="brief_splitter",
    model=_gemini,
    description=(
        "Parses the user message into event_context (search/rank) and product_visual_target "
        "(multimodal/synthesizer) using structured output."
    ),
    instruction=split_brief_agent_prompt,
    output_schema=AuditBriefSplit,
    after_model_callback=[
        split_brief_after_model_callback,
        suppress_user_visible_after_model_callback,
    ],
    disallow_transfer_to_peers=True,
)

youtube_search_agent = LlmAgent(
    name="youtube_search_agent",
    model=_gemini,
    description=(
        "Builds a YouTube query from **event_context** only (injected via prompt), calls "
        "youtube_search once, and returns candidate videos."
    ),
    instruction=youtube_search_agent_prompt,
    tools=[youtube_search],
    after_tool_callback=search_tool_output_callback,
    after_model_callback=suppress_user_visible_after_model_callback,
)

rank_agent = LlmAgent(
    name="rank_agent",
    model=_gemini,
    description=(
        "Ranks the **top 3** YouTube results by **event/programme** fit using ``event_context`` "
        "and search JSON only."
    ),
    instruction=rank_agent_prompt,
    output_schema=RankedVideos,
    before_model_callback=rank_before_model_callback,
    after_model_callback=[
        rank_output_callback,
        suppress_user_visible_after_model_callback,
    ],
    disallow_transfer_to_peers=True,
)

_parallel_audits = ParallelAgent(
    name="parallel_placement_audits",
    description=(
        "Runs up to three multimodal visual audits in parallel—one dedicated model call per ranked video."
    ),
    sub_agents=[
        _make_multimodal_auditor(0),
        _make_multimodal_auditor(1),
        _make_multimodal_auditor(2),
    ],
)

synthesizer_agent = LlmAgent(
    name="cross_video_synthesizer",
    model=_gemini,
    description=(
        "Aggregates the three per-video reports using **product_visual_target** plus segment "
        "text only (no full user prompt)."
    ),
    instruction=synthesizer_agent_prompt,
    before_model_callback=synthesizer_before_model_callback,
    after_model_callback=[
        synthesizer_save_summary_after_model_callback,
        suppress_user_visible_after_model_callback,
    ],
)

output_refiner_agent = LlmAgent(
    name="output_refiner",
    model=_gemini,
    description=(
        "Turns the technical cross-video summary into user-friendly Markdown with headings, "
        "bullets, and clickable links for every ranked video."
    ),
    instruction=output_refiner_agent_prompt,
    before_model_callback=refiner_before_model_callback,
)

root_agent = SequentialAgent(
    name="youtube_highlights_root",
    description=(
        "Split event vs product; search/rank on event; multimodal + synthesizer on product; "
        "final Markdown report with video links—Vertex AI / Gemini Enterprise ready."
    ),
    sub_agents=[
        split_brief_agent,
        youtube_search_agent,
        rank_agent,
        _parallel_audits,
        synthesizer_agent,
        output_refiner_agent,
    ],
)

# ADK / Agent Engine entry: ``agent_engine_app`` imports ``app`` from this module.
app = App(root_agent=root_agent, name="agent05_youtube_highlights_agent")
