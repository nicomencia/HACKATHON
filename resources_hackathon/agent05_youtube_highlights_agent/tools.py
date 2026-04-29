"""YouTube Data API v3 tool used by the search sub-agent."""

import os
import re

from google.adk.tools.tool_context import ToolContext
from googleapiclient.discovery import build


_ISO8601_DURATION_RE = re.compile(
    r"^PT(?:(?P<h>\d+)H)?(?:(?P<m>\d+)M)?(?:(?P<s>\d+)S)?$"
)


def _parse_iso8601_duration(value: str) -> int:
    """Parse an ISO-8601 duration like ``PT2M34S`` into total seconds.

    Returns 0 if ``value`` is empty or unparseable. Handles the subset YouTube uses
    (hours/minutes/seconds; never days for video durations under shorts filter).
    """
    if not value:
        return 0
    match = _ISO8601_DURATION_RE.match(value)
    if not match:
        return 0
    hours = int(match.group("h") or 0)
    minutes = int(match.group("m") or 0)
    seconds = int(match.group("s") or 0)
    return hours * 3600 + minutes * 60 + seconds


def _format_duration(total_seconds: int) -> str:
    """Format ``total_seconds`` as ``M:SS`` (or ``H:MM:SS`` if >= 1 hour)."""
    if total_seconds <= 0:
        return ""
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"

YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY")
YOUTUBE_API_SERVICE_NAME = "youtube"
YOUTUBE_API_VERSION = "v3"


_SHORTS_MARKERS = ("#shorts", "#short", "/shorts/")
# YouTube Shorts are defined as videos <=60 seconds. Anything longer is, by
# YouTube's own definition, not a Short. We keep a small safety margin to
# tolerate metadata rounding (e.g. a 60.4s video reported as 60s).
_SHORTS_MAX_SECONDS = 61
# Hard upper bound on video length the ranker is allowed to see. Multimodal
# audits scale roughly linearly with video duration in tokens, so capping
# here keeps the audit pass within Vertex AI per-region quotas. 10 min is a
# safe fit for keynote highlights and event-recap content while staying
# comfortably under the per-minute multimodal token budget.
_MAX_VIDEO_SECONDS = 10 * 60
# Final candidate pool size sent to the ranker; we over-fetch then trim.
_RANKER_POOL_SIZE = 15


def _looks_like_shorts(row: dict[str, str]) -> bool:
    """Return True if title/description carries an explicit Shorts marker."""
    haystack = f"{row.get('title', '')} {row.get('description', '')}".lower()
    return any(marker in haystack for marker in _SHORTS_MARKERS)


def youtube_search(query: str, tool_context: ToolContext) -> list:
    """Search YouTube Data API v3 for embeddable videos matching ``query``.

    Over-fetches up to 25 candidates of type ``video`` with ``videoEmbeddable=true``
    and ``videoDuration=medium`` (4–20 min) which covers the bulk of brand /
    sponsorship / event-recap content (keynote highlights, booth tours, brand
    spotlights, MWC / World Cup recaps, etc.) without touching hour-long
    livestreams. Shorts are excluded by the duration band itself; we still apply
    the explicit ``#shorts`` marker check as a belt-and-braces safety net.
    Returns up to 15 horizontal-style results so the ranker has a clean pool to
    pick the top-3 from.

    After ``search().list``, calls ``videos().list`` with ``part=statistics,contentDetails``
    to attach each video's public **view count** (``view_count``) and **duration**
    (``duration_seconds``, ``duration_str``) for impact reporting and ground-truth
    screen-time percentage computation in the multimodal auditor.

    Args:
        query: Search string built by the LLM (category, brand, event, channel hints, etc.).
        tool_context: Injected by ADK; required for tool signature. Not sent to YouTube.

    Returns:
        A list of dicts (length <= ``_RANKER_POOL_SIZE``), each with ``video_id``,
        ``title``, ``description``, ``channel_title``, ``url``, and (when available)
        ``view_count``, ``duration_seconds``, ``duration_str``.

    Raises:
        RuntimeError: If ``YOUTUBE_API_KEY`` is not set in the environment.
    """
    _ = tool_context  # injected by ADK; not passed to YouTube API
    if not YOUTUBE_API_KEY:
        raise RuntimeError("YOUTUBE_API_KEY not set.")
    youtube = build(
        YOUTUBE_API_SERVICE_NAME, YOUTUBE_API_VERSION, developerKey=YOUTUBE_API_KEY
    )
    # Over-fetch (25) so post-filtering still leaves the ranker with a solid
    # pool. ``videoDuration=medium`` (4–20 min) is the sweet spot for brand
    # audits: it covers event recaps, keynotes and brand spotlights, while
    # keeping the multimodal pass bounded in cost.
    response = (
        youtube.search()
        .list(
            q=query,
            part="snippet",
            type="video",
            maxResults=25,
            videoEmbeddable="true",
            videoSyndicated="true",
            videoDuration="medium",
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
            .list(part="statistics,contentDetails", id=ids, maxResults=len(out))
            .execute()
        )
        by_id: dict[str, dict[str, str]] = {}
        for vit in stats_resp.get("items", []):
            vid = vit.get("id")
            if not vid:
                continue
            entry: dict[str, str] = {}
            st = vit.get("statistics") or {}
            vc = st.get("viewCount")
            if vc is not None:
                entry["view_count"] = str(vc)
            cd = vit.get("contentDetails") or {}
            iso = cd.get("duration") or ""
            secs = _parse_iso8601_duration(iso)
            if secs > 0:
                entry["duration_seconds"] = str(secs)
                entry["duration_str"] = _format_duration(secs)
            if entry:
                by_id[str(vid)] = entry
        for row in out:
            extra = by_id.get(row["video_id"])
            if extra:
                row.update(extra)

    # Filter out true YouTube Shorts: <=60s OR explicit Shorts markers.
    # Also drop anything longer than ``_MAX_VIDEO_SECONDS`` so the multimodal
    # auditor can't be handed a video that will exhaust the per-region token
    # quota for Gemini 2.5 Pro vision calls.
    # Videos with no duration metadata are kept (we only drop on positive
    # evidence of being a Short) so we never empty the pool by mistake.
    filtered: list[dict[str, str]] = []
    for row in out:
        dur_raw = row.get("duration_seconds")
        try:
            dur = int(dur_raw) if dur_raw else 0
        except (TypeError, ValueError):
            dur = 0
        if dur and dur <= _SHORTS_MAX_SECONDS:
            continue
        if dur and dur > _MAX_VIDEO_SECONDS:
            continue
        if _looks_like_shorts(row):
            continue
        filtered.append(row)

    # Sort by view_count descending so the ranker consistently sees the
    # highest-reach candidates first. YouTube's own search.list orders by
    # its relevance algorithm (not views), which on broad queries can bury
    # the most-watched clips below tighter title matches. Rows missing a
    # view_count (rare) sort to the bottom.
    def _views_key(row: dict[str, str]) -> int:
        try:
            return int(row.get("view_count") or 0)
        except (TypeError, ValueError):
            return 0

    filtered.sort(key=_views_key, reverse=True)

    final = filtered[:_RANKER_POOL_SIZE]
    print(
        f"[youtube_search] query={query!r} raw={len(out)} "
        f"filtered={len(filtered)} returned={len(final)}",
        flush=True,
    )
    for r in final:
        views = r.get("view_count", "—")
        dur = r.get("duration_str", "—")
        title = (r.get("title") or "")[:80]
        print(f"  - {views:>12}  {dur:>6}  {title}", flush=True)
    return final
