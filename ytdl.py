"""All yt-dlp access lives here, so YouTube breakage is fixed in one place."""
import asyncio
import re
from dataclasses import dataclass
from urllib.parse import urlparse

import yt_dlp

# --- Limits -----------------------------------------------------------------
MAX_DURATION_SECONDS = 60 * 60  # reject tracks longer than 1 hour

YOUTUBE_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com",
    "music.youtube.com", "youtu.be",
}

YDL_OPTS = {
    "format": "bestaudio/best",
    "noplaylist": True,  # a video URL inside a playlist -> just that video
    "quiet": True,
    "no_warnings": True,
    "skip_download": True,
}


class YtdlError(Exception):
    """Base class; str(e) is safe to show to users."""


class InvalidURLError(YtdlError):
    pass


class NoResultsError(YtdlError):
    pass


class LiveStreamError(YtdlError):
    pass


class TooLongError(YtdlError):
    pass


class LookupFailedError(YtdlError):
    pass


@dataclass
class Track:
    title: str
    webpage_url: str
    uploader: str
    duration: int
    thumbnail: str | None
    requested_by: str = ""
    announced: bool = False  # True if /play already showed this track
    skipped: bool = False  # skipped before playback started


def _extract(target: str) -> dict:
    with yt_dlp.YoutubeDL(YDL_OPTS) as ydl:
        return ydl.extract_info(target, download=False)


async def _extract_async(target: str) -> dict:
    try:
        return await asyncio.to_thread(_extract, target)
    except yt_dlp.utils.DownloadError as e:
        raise LookupFailedError(
            "YouTube lookup failed (the video may be private, age-restricted, "
            "or yt-dlp may need updating)."
        ) from e


async def resolve(query: str) -> Track:
    """Turn a YouTube URL or search text into a Track (top search result)."""
    query = query.strip()
    if re.match(r"https?://", query, re.IGNORECASE):
        if (urlparse(query).hostname or "").lower() not in YOUTUBE_HOSTS:
            raise InvalidURLError("Only YouTube links are supported.")
        target = query
    else:
        target = f"ytsearch1:{query}"

    info = await _extract_async(target)
    if "entries" in info:  # search results (or a playlist page)
        entries = [e for e in info["entries"] if e]
        if not entries:
            raise NoResultsError("No results found.")
        info = entries[0]

    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise LiveStreamError("Livestreams aren't supported.")
    duration = int(info.get("duration") or 0)
    if duration <= 0:
        raise LiveStreamError("Couldn't determine that video's length.")
    if duration > MAX_DURATION_SECONDS:
        raise TooLongError(
            f"That track is too long (max {MAX_DURATION_SECONDS // 60} minutes)."
        )

    return Track(
        title=info.get("title") or "Unknown title",
        webpage_url=info.get("webpage_url")
        or f"https://www.youtube.com/watch?v={info['id']}",
        uploader=info.get("uploader") or info.get("channel") or "Unknown",
        duration=duration,
        thumbnail=info.get("thumbnail"),
    )


async def get_stream_url(webpage_url: str) -> str:
    """Fetch a fresh stream URL (they expire, so call right before playing)."""
    info = await _extract_async(webpage_url)
    if "entries" in info:
        info = next((e for e in info["entries"] if e), info)
    url = info.get("url")
    if not url:
        raise LookupFailedError("Couldn't find an audio stream for that video.")
    return url
