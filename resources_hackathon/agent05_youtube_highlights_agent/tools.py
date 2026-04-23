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
    and ``videoDuration=short`` (<4 min) so the multimodal step stays fast and cheap.

    After ``search().list``, calls ``videos().list`` with ``part=statistics`` to attach each
    video's public **view count** (``view_count``) for impact / reach reporting.

    Args:
        query: Search string built by the LLM (category, brand, event, channel hints, etc.).
        tool_context: Injected by ADK; required for tool signature. Not sent to YouTube.

    Returns:
        A list of dicts, each with ``video_id``, ``title``, ``url`` (watch URL), and
        ``view_count`` (string digits from the API) when statistics are available.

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
    # ``videoDuration=short`` (<4 min) keeps multimodal cost low and biases toward
    # highlight reels, ceremonies, and brand spots rather than full matches/livestreams.
    response = (
        youtube.search()
        .list(
            q=query,
            part="snippet",
            type="video",
            maxResults=15,
            videoEmbeddable="true",
            videoDuration="short",
        )
        .execute()
    )
    out: list[dict[str, str]] = []
    for item in response.get("items", []):
        vid = item["id"]["videoId"]
        snippet = item.get("snippet") or {}
        row: dict[str, str] = {
            "video_id": vid,
            "title": snippet.get("title", ""),
            "description": snippet.get("description", ""),
            "channel_title": snippet.get("channelTitle", ""),
            "url": f"https://www.youtube.com/watch?v={vid}",
        }
        out.append(row)

    if out:
        ids = ",".join(r["video_id"] for r in out)
        stats_resp = (
            youtube.videos()
            .list(part="statistics", id=ids, maxResults=len(out))
            .execute()
        )
        by_id: dict[str, str] = {}
        for vit in stats_resp.get("items", []):
            vid = vit.get("id")
            st = vit.get("statistics") or {}
            vc = st.get("viewCount")
            if vid and vc is not None:
                by_id[str(vid)] = str(vc)
        for row in out:
            vc = by_id.get(row["video_id"])
            if vc is not None:
                row["view_count"] = vc

    return out
