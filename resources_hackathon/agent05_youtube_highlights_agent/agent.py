import json
import os
from typing import Any, Dict, Optional

import google.auth
from dotenv import load_dotenv
from google.adk.agents import LlmAgent, SequentialAgent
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
    youtube_search_agent_prompt,
)
from .tools import youtube_search


class RankedVideo(BaseModel):
    """Single YouTube video selected for a visual product-placement / sponsorship audit."""

    video_id: str = Field(
        ...,
        description="YouTube video id from the search results (11 characters).",
    )
    title: str = Field(
        ...,
        description="Exact title string from the chosen search result.",
    )
    url: str = Field(
        ...,
        description="Full watch URL from the search results, e.g. https://www.youtube.com/watch?v=VIDEO_ID",
    )
    rationale: str = Field(
        ...,
        description="One sentence: why this video is the best candidate to measure on-screen brand/product visibility (ROI audit).",
    )


def _tool_result_payload(tool_response: Any) -> Any:
    """Normalize ADK / tool wrapper shapes to the raw youtube_search return value."""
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
    callback_context.state.setdefault("user_youtube_query", "")
    callback_context.state.setdefault("youtube_search_results_json", "[]")
    return None


def rank_output_callback(
    callback_context: CallbackContext, llm_response: LlmResponse
) -> Optional[LlmResponse]:
    video: Optional[RankedVideo] = None
    text = _llm_response_text(llm_response)
    if text:
        try:
            video = RankedVideo.model_validate_json(text)
        except Exception:
            try:
                video = RankedVideo.model_validate(json.loads(text))
            except Exception:
                video = None
    if video is None:
        ranked = callback_context.state.get("ranked_video")
        if isinstance(ranked, RankedVideo):
            video = ranked
        elif isinstance(ranked, dict):
            try:
                video = RankedVideo.model_validate(ranked)
            except Exception:
                video = None
    if video:
        callback_context.state["selected_video"] = {
            "video_id": video.video_id,
            "title": video.title,
            "url": video.url,
        }
    return None


def build_llm_parts(video: dict[str, str]) -> list[types.Part]:
    return [
        types.Part(text=f'Video: {video["title"]}'),
        types.Part(text=f'url: {video["url"]}'),
        types.Part(
            file_data=types.FileData(file_uri=video["url"], mime_type="video/*"),
        ),
    ]


def vision_callback_builds_video_parts(
    callback_context: CallbackContext, llm_request: LlmRequest
) -> Optional[LlmResponse]:
    callback_context.state.setdefault("user_youtube_query", "")
    video = callback_context.state.get("selected_video")
    if not video or not isinstance(video, dict) or not video.get("url"):
        return LlmResponse(
            content=types.Content(
                role="model",
                parts=[
                    types.Part(
                        text=(
                            "Visual Placement Audit Report:\n"
                            "Could not run multimodal analysis because no video was selected. "
                            "Ensure the ranking step returns a valid video from the search results."
                        )
                    )
                ],
            )
        )
    parts = build_llm_parts(video)
    llm_request.contents.append(types.Content(role="user", parts=parts))
    return None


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
        "Finds YouTube candidate videos for a visual product-placement audit (brand/object on screen)."
    ),
    instruction=youtube_search_agent_prompt,
    tools=[youtube_search],
    after_tool_callback=search_tool_output_callback,
)

rank_agent = LlmAgent(
    name="rank_agent",
    model=_gemini,
    description=(
        "Picks one YouTube video from search results to audit for on-screen product placement and sponsorship visibility."
    ),
    instruction=rank_agent_prompt,
    output_schema=RankedVideo,
    output_key="ranked_video",
    before_model_callback=rank_before_model_callback,
    after_model_callback=rank_output_callback,
    disallow_transfer_to_peers=True,
)

multimodal_agent = LlmAgent(
    name="multimodal_agent",
    model=_gemini_video,
    description=(
        "Visually audits the chosen YouTube video (frame-oriented) to locate brand/product placement "
        "and output timestamped evidence for ROI reporting."
    ),
    instruction=multimodal_agent_prompt,
    before_model_callback=vision_callback_builds_video_parts,
)

root_agent = SequentialAgent(
    name="youtube_highlights_root",
    description=(
        "Visual Product Placement Audit: finds a YouTube video, selects the best match for the brief, "
        "then performs multimodal on-screen detection of the brand or object—timestamped output for "
        "agency ROI reporting (Vertex AI / Gemini Enterprise ready)."
    ),
    sub_agents=[youtube_search_agent, rank_agent, multimodal_agent],
)

from google.adk.apps import App

app = App(root_agent=root_agent, name="agent05_youtube_highlights_agent")
