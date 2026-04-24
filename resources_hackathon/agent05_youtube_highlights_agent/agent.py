"""Cross-video visual product-placement audit (ADK).

Pipeline (SequentialAgent ``root_agent``):
  1. ``brief_splitter`` — Structured split: ``event_context`` vs ``product_visual_target``.
  2. ``youtube_search_agent`` — Sees **only** ``{event_context}``; calls ``youtube_search``.
  3. ``rank_agent`` — Sees **only** ``{event_context}`` + search results; outputs top 3.
  4. ``parallel_placement_audits`` — Multimodal slots see **only** ``{product_visual_target}``.
  5. ``cross_video_synthesizer`` — Sees **only** ``{product_visual_target}`` + segment reports;
     stores draft in ``cross_video_summary_raw``.
  6. ``output_refiner`` — User-facing Markdown with links and YouTube view counts (no images).

Session state keys (main ones):
  ``event_context`` — Event/programme text for search + rank (from splitter).
  ``product_visual_target`` — Brand/object text for multimodal + synthesizer (from splitter).
  ``audit_brief_split`` — Raw structured output of the splitter (optional debug).
  ``user_youtube_query`` — Query string passed to the YouTube search tool.
  ``youtube_search_results_json`` — JSON list of search hits for ranking.
  ``ranked_videos`` — Structured output from rank agent.
  ``selected_videos`` — List of dicts ``{video_id, title, url, view_count?}`` for vision slots
  and the refiner (view counts merged from search results when available).
  ``placement_audit_segment_{0,1,2}`` — Per-slot audit text for the synthesizer.
  ``cross_video_summary_raw`` — Draft text from the synthesizer (input to refiner).
  ``selected_videos_json`` — JSON string of ranked videos for the refiner (links section).
"""

import json
import os
from typing import Any, AsyncGenerator, Dict, List, Optional

import google.auth
from dotenv import load_dotenv
from google.adk.apps import App
from google.adk.agents import BaseAgent, LlmAgent, ParallelAgent, SequentialAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.adk.utils.context_utils import Aclosing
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
        llm_response: Splitter model response (parsed if ``output_key`` not yet applied).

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


def _search_row_for_video_id(
    search_results_json: str, video_id: str
) -> Optional[dict]:
    """Return the full cached search-result row for ``video_id`` (or None)."""
    try:
        items = json.loads(search_results_json)
    except Exception:
        return None
    if not isinstance(items, list):
        return None
    for it in items:
        if isinstance(it, dict) and it.get("video_id") == video_id:
            return it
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
    dict (ADK may have already stored ``output_key``).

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
            cached = _search_row_for_video_id(search_json, v.video_id) or {}
            views = cached.get("view_count")
            if views:
                row["view_count"] = str(views)
            dur_secs = cached.get("duration_seconds")
            if dur_secs:
                row["duration_seconds"] = str(dur_secs)
            dur_str = cached.get("duration_str")
            if dur_str:
                row["duration_str"] = str(dur_str)
            # Carry the ranker's per-video rationale through to the refiner so
            # the final report can explain *why* each clip was picked.
            rationale = (v.rationale or "").strip()
            if rationale:
                row["rationale"] = rationale
            enriched.append(row)
        callback_context.state["selected_videos"] = enriched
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
            here because only ``url`` is sent as ``FileData``. Optional ``duration_seconds``
            and ``duration_str`` are surfaced to the model as ground-truth video length so
            screen-time percentages are computed against the real denominator.

    Returns:
        Parts: human-readable title, URL text, optional duration line, and ``file_data``
        with the same URL so the model can consume the linked video.
    """
    parts: list[types.Part] = [
        types.Part(text=f'Video: {video["title"]}'),
        types.Part(text=f'url: {video["url"]}'),
    ]
    dur_secs = video.get("duration_seconds")
    dur_str = video.get("duration_str")
    if dur_secs and dur_str:
        parts.append(
            types.Part(
                text=(
                    f"Ground-truth video duration (from YouTube API): "
                    f"{dur_str} ({dur_secs} seconds total). "
                    f"Use this exact value as the denominator when computing "
                    f"'Estimated screen time percentage'."
                )
            )
        )
    parts.append(
        types.Part(
            file_data=types.FileData(file_uri=video["url"], mime_type="video/*"),
        )
    )
    return parts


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
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            text=(
                                f"Per-Video Visual Placement Audit:\n"
                                f"Video slot: {slot_index + 1} of 3\n"
                                "Skipped: no video assigned to this slot "
                                "(fewer than three videos were ranked).\n"
                                "Brand visible in this video: N/A"
                            )
                        )
                    ],
                )
            )
        video = vids[slot_index]
        if not isinstance(video, dict) or not video.get("url"):
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            text=(
                                f"Per-Video Visual Placement Audit:\n"
                                f"Video slot: {slot_index + 1} of 3\n"
                                "Skipped: invalid video entry in state."
                            )
                        )
                    ],
                )
            )
        # Append a synthetic user turn with the video so this slot's LLM call is multimodal.
        parts = build_llm_parts(video)
        llm_request.contents.append(types.Content(role="user", parts=parts))
        return None  # run the model

    return vision_before_model


def _make_pro_fallback_before_model(slot_index: int):
    """Build a ``before_model_callback`` for the Pro model fallback pass.

    Reads the output of the prior Flash pass from session state. If Flash reported
    'Unclear' or low confidence (less than 5/10), it attaches the video and triggers the
    Pro model call. Otherwise, it returns the Flash result as a synthetic LlmResponse,
    effectively skipping the expensive Pro inference.

    Args:
        slot_index: Index into ``selected_videos`` for this parallel branch.

    Returns:
        A function ``pro_before_model`` suitable for ``LlmAgent.before_model_callback``.
    """

    def pro_before_model(
        callback_context: CallbackContext, llm_request: LlmRequest
    ) -> Optional[LlmResponse]:
        """Skip Pro if Flash was confident; otherwise run Pro for accuracy.

        Args:
            callback_context: Session state (contains ``placement_audit_segment_{slot_index}``).
            llm_request: Request about to be sent to the Pro multimodal model.

        Returns:
            ``None`` to run the Pro model.
            ``LlmResponse`` to skip Pro and reuse the Flash output.
        """
        vids = callback_context.state.get("selected_videos") or []
        if slot_index >= len(vids):
            # Already skipped by Flash or missing; just return a placeholder.
            return LlmResponse(
                content=types.Content(
                    role="model", parts=[types.Part(text="[Slot skipped]")]
                )
            )

        # Get results from the Flash pass
        flash_output = (
            callback_context.state.get(f"placement_audit_segment_{slot_index}") or ""
        )

        # Cascading Logic: Fallback to Pro if Flash was unsure.
        # We look for "Unclear" or low confidence ratings (1/10 to 4/10).
        needs_pro = False
        if "Brand visible in this video: Unclear" in flash_output:
            needs_pro = True
        elif any(f"Confidence: {i}/10" in flash_output for i in range(1, 5)):
            needs_pro = True

        if not needs_pro:
            # Flash was confident (Yes/No and >= 5/10). Skip Pro and lock in Flash's result.
            return LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text=flash_output)])
            )

        # If we reached here, Flash was unsure. Run the Pro model pass.
        video = vids[slot_index]
        parts = build_llm_parts(video)
        llm_request.contents.append(types.Content(role="user", parts=parts))

        # Add a subtle hint to the model that this is a verification pass
        llm_request.contents[-1].parts.append(
            types.Part(
                text=(
                    "Note: A previous high-speed scan was inconclusive. "
                    "Please analyze this video with maximum precision."
                )
            )
        )
        return None  # run the Pro model

    return pro_before_model


# ---------------------------------------------------------------------------
# Synthesizer (runs after all parallel audits complete)
# ---------------------------------------------------------------------------


def synthesizer_before_model_callback(
    callback_context: CallbackContext, llm_request: LlmRequest
) -> Optional[LlmResponse]:
    """Ensure per-slot audit keys exist before the synthesizer model runs.

    The synthesizer prompt references ``placement_audit_segment_0`` … ``_2``. Slots that
    short-circuited in ``before_model`` may never have written ``output_key``. ``setdefault``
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
    # Surface the ranked-video metadata (with view_count + duration_seconds)
    # to the synthesizer so it can compute the Sighting Density and Reach
    # components of the Brand Visibility Index instead of falling back to n/a.
    vids = callback_context.state.get("selected_videos") or []
    callback_context.state["selected_videos_json"] = json.dumps(
        vids, ensure_ascii=False, indent=2
    )
    return None


def refiner_before_model_callback(
    callback_context: CallbackContext, llm_request: LlmRequest
) -> Optional[LlmResponse]:
    """Prepare JSON and defaults for the final Markdown formatter prompt.

    Serializes ``selected_videos`` so the refiner can render Markdown links with exact URLs.
    Ensures ``cross_video_summary_raw`` exists after the synthesizer step (via ``output_key``).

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


def _make_multimodal_auditor(slot_index: int) -> SequentialAgent:
    """Construct a cascading auditor for a single ranked video.

    Runs a two-pass check:
    1. Flash Pass: A fast LlmAgent using the 'gemini-2.5-flash' model.
    2. Pro Pass: A high-precision LlmAgent using 'gemini-2.5-pro', triggered only if
       the Flash pass was inconclusive.

    Both agents write to the same output key ``placement_audit_segment_{slot_index}``.
    Includes a callback to ensure state persistence when wrapped in a SilentAgent.

    Args:
        slot_index: 0, 1, or 2 selecting ``selected_videos[slot_index]``.

    Returns:
        A ``SequentialAgent`` managing the two-pass audit for this slot.
    """
    slot_label = str(slot_index + 1)
    instruction = multimodal_agent_prompt.replace("__SLOT__", slot_label)
    output_key = f"placement_audit_segment_{slot_index}"

    def save_output_to_state(
        callback_context: CallbackContext, llm_response: LlmResponse
    ) -> Optional[LlmResponse]:
        """Ensures the multimodal report is saved to session state.
        Bypasses SilentAgent's limitation in capturing nested output_keys.
        """
        text = _llm_response_text(llm_response)
        if text.strip():
            callback_context.state[output_key] = text
        return None

    flash_auditor = LlmAgent(
        name=f"flash_audit_slot_{slot_index}",
        model=_gemini,  # Use the faster Flash model
        description=f"Fast visual scan (slot {slot_label}/3) to detect brand presence.",
        instruction=instruction,
        before_model_callback=_make_vision_before_model(slot_index),
        after_model_callback=save_output_to_state,
        output_key=output_key,
    )

    pro_auditor = LlmAgent(
        name=f"pro_audit_slot_{slot_index}",
        model=_gemini_video,  # Use the high-precision Pro model
        description=f"High-precision fallback (slot {slot_label}/3) for ambiguous cases.",
        instruction=instruction,
        before_model_callback=_make_pro_fallback_before_model(slot_index),
        after_model_callback=save_output_to_state,
        output_key=output_key,
    )

    return SequentialAgent(
        name=f"cascading_audit_slot_{slot_index}",
        sub_agents=[flash_auditor, pro_auditor],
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

# BigQuery sink: every successful run is appended as one row to
# ``{BQ_PROJECT}.{BQ_DATASET}.{BQ_TABLE}``. Failures are logged and swallowed
# so they never break the user-visible response. The same table is read
# back by the read-only BigQuery MCP server (.vscode/mcp.json) so users
# can query historical audits from any MCP-compatible client.
_BQ_PROJECT = os.getenv("BQ_PROJECT", project_id)
_BQ_DATASET = os.getenv("BQ_DATASET", "hackathon_gemini_enterprise")
_BQ_TABLE = os.getenv("BQ_TABLE", "search_results")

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
    output_key="audit_brief_split",
    after_model_callback=split_brief_after_model_callback,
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
    output_key="ranked_videos",
    before_model_callback=rank_before_model_callback,
    after_model_callback=rank_output_callback,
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
    output_key="cross_video_summary_raw",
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
    output_key="final_report_md",
)


# ---------------------------------------------------------------------------
# Custom Agents for Status Messages and Silence
# ---------------------------------------------------------------------------


class ActionMessageAgent(BaseAgent):
    """Agent that just yields a status message (rendered from session.state)."""

    template: str

    async def _run_async_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        # Handle cases where product_visual_target might not be in state yet (e.g. before splitter runs)
        state_for_formatting = ctx.session.state.copy()
        state_for_formatting.setdefault("product_visual_target", "product")
        
        try:
            message = self.template.format(**state_for_formatting)
        except Exception:
            message = self.template
            
        yield Event(
            invocation_id=ctx.invocation_id,
            author=self.name,
            branch=ctx.branch,
            # Use thought=True to signal that this is an intermediate progress message
            # and should be displayed immediately by most ADK-compatible UIs.
            content=types.Content(parts=[types.Part(text=message, thought=True)]),
        )


class SilentAgent(BaseAgent):
    """Agent that runs an inner agent but suppresses its events from the end-user.
    Internal state and history are updated so subsequent agents remain functional.
    """

    inner_agent: BaseAgent

    async def _run_async_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        async with Aclosing(self.inner_agent.run_async(ctx)) as agen:
            async for event in agen:
                # 1. Record non-partial events to session history so context is preserved.
                if event.partial is not True:
                    await ctx.session_service.append_event(
                        session=ctx.session, event=event
                    )
                # 2. Apply side-effects (state deltas) to the session state manually.
                # This is CRITICAL for SilentAgent to properly update variables like 'selected_videos'.
                if event.actions and event.actions.state_delta:
                    ctx.session.state.update(event.actions.state_delta)
                
                # 3. Special handling for output_key of LlmAgent if it has one.
                # If the inner agent is an LlmAgent and has an output_key,
                # the Runner usually handles the state update in __maybe_save_output_to_state.
                # Since we are bypassing the Runner's loop for these events, we do it here.
                if (
                    isinstance(self.inner_agent, LlmAgent) 
                    and self.inner_agent.output_key 
                    and event.is_final_response()
                    and event.content
                    and event.content.parts
                ):
                    result = "".join(
                        part.text
                        for part in event.content.parts
                        if part.text and not part.thought
                    )
                    if result.strip():
                        if self.inner_agent.output_schema:
                            try:
                                result = self.inner_agent.output_schema.model_validate_json(result).model_dump(
                                    exclude_none=True
                                )
                            except Exception:
                                pass # Fallback to raw string if validation fails
                        ctx.session.state[self.inner_agent.output_key] = result

        # Ensure this is an async generator even if it yields nothing
        if False:
            yield


# ---------------------------------------------------------------------------
# Root Agent
# ---------------------------------------------------------------------------

def root_before_agent_callback(callback_context: CallbackContext):
    """Ensure all expected prompt variables exist in state to avoid KeyErrors.
    ADK processes instructions (where injection happens) before before_model_callback.
    """
    callback_context.state.setdefault("selected_videos_json", "[]")
    callback_context.state.setdefault("product_visual_target", "product")
    callback_context.state.setdefault("event_context", "")
    callback_context.state.setdefault("cross_video_summary_raw", "")


def _extract_user_brief(callback_context: CallbackContext) -> str:
    """Best-effort extraction of the latest user message text from session events."""
    try:
        events = (
            getattr(callback_context._invocation_context.session, "events", []) or []
        )
        for ev in reversed(events):
            content = getattr(ev, "content", None)
            if not content or getattr(content, "role", None) != "user":
                continue
            parts = getattr(content, "parts", None) or []
            text = "".join(getattr(p, "text", "") or "" for p in parts).strip()
            if text:
                return text
    except Exception:
        pass
    return ""


def root_after_agent_callback(callback_context: CallbackContext):
    """Persist this session's audit summary to BigQuery (best-effort).

    Streams one row into ``{BQ_PROJECT}.{BQ_DATASET}.{BQ_TABLE}`` with the brief,
    splitter outputs, search query, ranked videos JSON, and final Markdown report.
    Any error is logged and swallowed so it never breaks the user-visible response.
    """
    import logging
    from datetime import datetime, timezone

    log = logging.getLogger(__name__)
    try:
        from google.cloud import bigquery  # type: ignore
    except Exception as e:
        log.warning("BigQuery client unavailable; skipping session log: %s", e)
        return

    state = callback_context.state
    selected_videos = state.get("selected_videos") or []
    try:
        session_id = str(callback_context._invocation_context.session.id)
    except Exception:
        session_id = "unknown"
    row = {
        "session_id": session_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "user_brief": _extract_user_brief(callback_context),
        "event_context": state.get("event_context") or "",
        "product_target": state.get("product_visual_target") or "",
        "youtube_query": state.get("user_youtube_query") or "",
        "selected_videos": json.dumps(selected_videos, ensure_ascii=False),
        "final_report_md": state.get("final_report_md") or "",
    }
    try:
        client = bigquery.Client(project=_BQ_PROJECT)
        table_ref = f"{_BQ_PROJECT}.{_BQ_DATASET}.{_BQ_TABLE}"
        errors = client.insert_rows_json(table_ref, [row])
        if errors:
            log.warning("BigQuery insert returned errors: %s", errors)
    except Exception as e:
        log.warning("Failed to write session to BigQuery: %s", e)


root_agent = SequentialAgent(
    name="youtube_highlights_root",
    description=(
        "Split event vs product; search/rank on event; multimodal + synthesizer on product; "
        "final Markdown report with video links—Vertex AI / Gemini Enterprise ready."
    ),
    before_agent_callback=root_before_agent_callback,
    after_agent_callback=root_after_agent_callback,
    sub_agents=[
        ActionMessageAgent(
            name="status_understanding",
            template="📝 Understanding your request...",
        ),
        SilentAgent(name="silent_splitter", inner_agent=split_brief_agent),
        ActionMessageAgent(
            name="status_searching",
            template="🔎 Searching YouTube for short videos about: {event_context}",
        ),
        SilentAgent(name="silent_search", inner_agent=youtube_search_agent),
        ActionMessageAgent(
            name="status_ranking",
            template="🏆 Picking the top 3 most relevant videos...",
        ),
        SilentAgent(name="silent_rank", inner_agent=rank_agent),
        ActionMessageAgent(
            name="status_analyzing",
            template=(
                "🎬 Scanning videos with Gemini Flash (cascading to Pro if unsure) "
                "to detect '{product_visual_target}'..."
            ),
        ),
        SilentAgent(name="silent_audit", inner_agent=_parallel_audits),
        ActionMessageAgent(
            name="status_synthesizing",
            template="📊 Aggregating findings across the 3 videos...",
        ),
        SilentAgent(name="silent_synth", inner_agent=synthesizer_agent),
        ActionMessageAgent(
            name="status_formatting",
            template="✨ Preparing your final report...",
        ),
        output_refiner_agent,
    ],
)

# ADK / Agent Engine entry: ``agent_engine_app`` imports ``app`` from this module.
app = App(root_agent=root_agent, name="agent05_youtube_highlights_agent")
