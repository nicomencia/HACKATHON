"""YouTube Data API v3 tool used by the search sub-agent."""

import os

from google.adk.tools.tool_context import ToolContext
from googleapiclient.discovery import build

YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY")
YOUTUBE_API_SERVICE_NAME = "youtube"
YOUTUBE_API_VERSION = "v3"


def youtube_search(query: str, tool_context: ToolContext) -> list:
    """Search YouTube Data API v3 for embeddable videos matching ``query``.

    Returns up to 15 results (``maxResults=15``) of type ``video`` with ``videoEmbeddable=true``
    so downstream ranking can pick a strong top-3 for multimodal audits.

    Args:
        query: Search string built by the LLM (category, brand, event, channel hints, etc.).
        tool_context: Injected by ADK; required for tool signature. Not sent to YouTube.

    Returns:
        A list of dicts, each with ``video_id``, ``title``, and ``url`` (watch URL).

    Raises:
        RuntimeError: If ``YOUTUBE_API_KEY`` is not set in the environment.
    """
    _ = tool_context  # injected by ADK; not passed to YouTube API
    if not YOUTUBE_API_KEY:
        raise RuntimeError("YOUTUBE_API_KEY not set.")
    youtube = build(
        YOUTUBE_API_SERVICE_NAME, YOUTUBE_API_VERSION, developerKey=YOUTUBE_API_KEY
    )
    # ``maxResults=15`` gives the ranker enough candidates to pick a strong top-3.
    response = (
        youtube.search()
        .list(
            q=query, part="snippet", type="video", maxResults=15, videoEmbeddable="true"
        )
        .execute()
    )
    return [
        {
            "video_id": item["id"]["videoId"],
            "title": item["snippet"]["title"],
            "url": f'https://www.youtube.com/watch?v={item["id"]["videoId"]}',
        }
        for item in response.get("items", [])
    ]
