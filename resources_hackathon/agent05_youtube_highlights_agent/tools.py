import os

from google.adk.tools.tool_context import ToolContext
from googleapiclient.discovery import build

YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY")
YOUTUBE_API_SERVICE_NAME = "youtube"
YOUTUBE_API_VERSION = "v3"


def youtube_search(query: str, tool_context: ToolContext) -> list:
    """Search YouTube for up to fifteen embeddable videos matching the query.

    Use this tool whenever you need fresh candidate videos from YouTube Data API v3.

    Args:
        query: Natural-language search string (topic, product, channel, etc.).
        tool_context: ADK tool context (injected by the runtime).

    Returns:
        A list of dicts with keys video_id, title, and url for each result.
    """
    _ = tool_context
    if not YOUTUBE_API_KEY:
        raise RuntimeError("YOUTUBE_API_KEY not set.")
    youtube = build(
        YOUTUBE_API_SERVICE_NAME, YOUTUBE_API_VERSION, developerKey=YOUTUBE_API_KEY
    )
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
