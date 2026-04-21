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
    rank_agent_prompt,
    synthesizer_agent_prompt,
    youtube_search_agent_prompt,
)
from .tools import youtube_search


class VideoPick(BaseModel):
    """One YouTube video chosen for the top-3 audit batch."""

    video_id: str = Field(..., description="videoId from search results.")
    title: str = Field(..., description="Exact title from search results.")
    url: str = Field(..., description="Exact watch URL from search results.")
    rationale: str = Field(
        ...,
        description="Why this video belongs in the top 3 for on-screen brand visibility.",
    )


class RankedVideos(BaseModel):
    """Up to three most important videos for a cross-video placement audit."""

    videos: List[VideoPick] = Field(
        ...,
        min_length=1,
        max_length=3,
        description="Ordered list, most important first; at most 3 entries.",
    )


def _tool_result_payload(tool_response: Any) -> Any:
    if isinstance(tool_response, dict):
        for key in ("result", "output", "response", "data"):
            if key in tool_response:
                return tool_response[key]
    return tool_response


def _llm_response_text(llm_response: LlmResponse) -> str:
    if not llm_response.content or not llm_response.content.parts:
        return ""
    chunks: list[str] = []
    for part in llm_response.content.parts:
        if part.text:
            chunks.append(part.text)
    return "\n".join(chunks).strip()


def search_before_model_callback(
    callback_context: CallbackContext, llm_request: LlmRequest
) -> Optional[LlmResponse]:
    """Persist the user's original message as the audit brief for downstream agents."""
    for content in reversed(llm_request.contents or []):
        if getattr(content, "role", None) == "user" and content.parts:
            texts: list[str] = []
            for p in content.parts:
                if getattr(p, "text", None):
                    texts.append(p.text)
            if texts:
                callback_context.state["user_audit_brief"] = "\n".join(texts).strip()
                break
    return None


def search_tool_output_callback(
    tool: BaseTool,
    args: Dict[str, Any],
    tool_context: ToolContext,
    tool_response: Any,
) -> Optional[Dict]:
    query = (args or {}).get("query") or ""
    tool_context.state["user_youtube_query"] = query
    payload = _tool_result_payload(tool_response)
    if not isinstance(payload, list):
        payload = []
    tool_context.state["youtube_search_results_json"] = json.dumps(
        payload, ensure_ascii=False
    )
    return None


def rank_before_model_callback(
    callback_context: CallbackContext, llm_request: LlmRequest
) -> Optional[LlmResponse]:
    callback_context.state.setdefault("user_audit_brief", "")
    callback_context.state.setdefault("user_youtube_query", "")
    callback_context.state.setdefault("youtube_search_results_json", "[]")
    return None


def rank_output_callback(
    callback_context: CallbackContext, llm_response: LlmResponse
) -> Optional[LlmResponse]:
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
        callback_context.state["selected_videos"] = [
            {
                "video_id": v.video_id,
                "title": v.title,
                "url": v.url,
            }
            for v in ranked.videos[:3]
        ]
    else:
        callback_context.state["selected_videos"] = []
    return None


def build_llm_parts(video: dict[str, str]) -> list[types.Part]:
    return [
        types.Part(text=f'Video: {video["title"]}'),
        types.Part(text=f'url: {video["url"]}'),
        types.Part(
            file_data=types.FileData(file_uri=video["url"], mime_type="video/*"),
        ),
    ]


def _make_vision_before_model(slot_index: int):
    """Slot 0..2: attach the corresponding video from ``selected_videos`` to the request."""

    def vision_before_model(
        callback_context: CallbackContext, llm_request: LlmRequest
    ) -> Optional[LlmResponse]:
        callback_context.state.setdefault("user_audit_brief", "")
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
        parts = build_llm_parts(video)
        llm_request.contents.append(types.Content(role="user", parts=parts))
        return None

    return vision_before_model


def synthesizer_before_model_callback(
    callback_context: CallbackContext, llm_request: LlmRequest
) -> Optional[LlmResponse]:
    for i in range(3):
        callback_context.state.setdefault(
            f"placement_audit_segment_{i}",
            "[No audit output for this slot.]",
        )
    return None


def _make_multimodal_auditor(slot_index: int) -> LlmAgent:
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
        output_key=f"placement_audit_segment_{slot_index}",
    )


load_dotenv()

_, project_id = google.auth.default()
os.environ.setdefault("GOOGLE_CLOUD_PROJECT", project_id)
os.environ.setdefault("GOOGLE_CLOUD_LOCATION", "us-central1")
os.environ.setdefault("GOOGLE_GENAI_USE_VERTEXAI", "True")

_gemini = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
_gemini_video = os.getenv("GEMINI_MULTIMODAL_MODEL", "gemini-2.5-pro")

youtube_search_agent = LlmAgent(
    name="youtube_search_agent",
    model=_gemini,
    description=(
        "Builds a YouTube search from **content category + brand**, calls youtube_search, "
        "and returns candidate videos for a cross-video placement audit."
    ),
    instruction=youtube_search_agent_prompt,
    tools=[youtube_search],
    before_model_callback=search_before_model_callback,
    after_tool_callback=search_tool_output_callback,
)

rank_agent = LlmAgent(
    name="rank_agent",
    model=_gemini,
    description=(
        "Selects the **top 3** most important YouTube videos from search results for parallel "
        "on-screen brand / logo audits."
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
        "Aggregates the three per-video placement reports into counts of videos with brand presence "
        "and approximate total visible frames (model estimates)."
    ),
    instruction=synthesizer_agent_prompt,
    before_model_callback=synthesizer_before_model_callback,
)

root_agent = SequentialAgent(
    name="youtube_highlights_root",
    description=(
        "Cross-video visual product-placement audit: YouTube search by category + brand, "
        "rank top 3 videos, parallel multimodal logo detection, then a summary with video counts "
        "and approximate frame exposure (Vertex AI / Gemini Enterprise)."
    ),
    sub_agents=[
        youtube_search_agent,
        rank_agent,
        _parallel_audits,
        synthesizer_agent,
    ],
)

app = App(root_agent=root_agent, name="agent05_youtube_highlights_agent")
