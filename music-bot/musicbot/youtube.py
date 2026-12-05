"""YouTube source: user input is reduced to a validated video ID before reaching yt-dlp/FFmpeg."""
import re
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

from .catalog import Track

VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
MAX_SECONDS = 3 * 60 * 60


def watch_url(video_id: str) -> str:
    if not VIDEO_ID.fullmatch(video_id):
        raise ValueError("Invalid YouTube video ID")
    return "https://www.youtube.com/watch?v=" + video_id


def video_id_from_url(text: str) -> str | None:
    """Return the video ID for a single-video YouTube link, None if text is not a URL, else raise."""
    text = text.strip()
    if not re.match(r"(?i)^https?://", text):
        return None
    parts = urlsplit(text)
    host = (parts.hostname or "").lower()
    if parts.username or parts.password or parts.port:
        raise ValueError("Only plain YouTube links are accepted.")
    if host == "youtu.be":
        candidate = parts.path.lstrip("/").split("/")[0]
    elif host in HOSTS:
        path = parts.path.rstrip("/")
        if path == "/watch":
            candidate = (parse_qs(parts.query).get("v") or [""])[0]
        elif path.startswith(("/shorts/", "/live/", "/embed/")):
            candidate = path.split("/")[2]
        else:
            raise ValueError("Only single YouTube video links are accepted.")
    else:
        raise ValueError("Only YouTube links are accepted.")
    if not VIDEO_ID.fullmatch(candidate):
        raise ValueError("That YouTube link has no valid video ID.")
    return candidate


def resolve(query: str) -> Track:
    """Blocking: look up one video by link or search text. Run in a thread."""
    import yt_dlp

    video_id = video_id_from_url(query)
    target = watch_url(video_id) if video_id else "ytsearch1:" + query.strip()
    if not video_id and not query.strip():
        raise ValueError("Enter a search or a YouTube link.")
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(target, download=False)
    if info and info.get("entries") is not None:
        entries = [e for e in info["entries"] if e]
        info = entries[0] if entries else None
    if not info or not VIDEO_ID.fullmatch(str(info.get("id", ""))):
        raise ValueError("No YouTube results.")
    if info.get("is_live"):
        raise ValueError("Live streams are not supported.")
    if (info.get("duration") or 0) > MAX_SECONDS:
        raise ValueError("Videos longer than 3 hours are not supported.")
    return Track(str(info.get("title") or info["id"]), watch_url(info["id"]), remote=True, youtube=True)


def video_id_of(track: Track) -> str:
    vid = (parse_qs(urlsplit(track.source).query).get("v") or [""])[0]
    watch_url(vid)  # validates
    return vid


def open_stream(track: Track) -> subprocess.Popen:
    """Start yt-dlp writing the track's audio to stdout. Caller must terminate it."""
    url = watch_url(video_id_of(track))
    return subprocess.Popen(
        [sys.executable, "-m", "yt_dlp", "-q", "--no-warnings", "--no-playlist",
         "-f", "bestaudio/best", "-o", "-", "--", url],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
