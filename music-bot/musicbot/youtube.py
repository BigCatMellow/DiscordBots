"""YouTube source: user input is reduced to a validated video ID before reaching yt-dlp/FFmpeg."""
import random
import re
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

from .catalog import Track

VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
PLAYLIST_ID = re.compile(r"[A-Za-z0-9_-]{10,64}")
MAX_PLAYLIST = 50
HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
MAX_SECONDS = 3 * 60 * 60


def watch_url(video_id: str) -> str:
    if not VIDEO_ID.fullmatch(video_id):
        raise ValueError("Invalid YouTube video ID")
    return "https://www.youtube.com/watch?v=" + video_id


def playlist_id_from_url(text: str) -> str | None:
    """Return the list ID for a youtube.com/playlist link, else None."""
    parts = urlsplit(text.strip())
    if parts.scheme not in ("http", "https") or (parts.hostname or "").lower() not in HOSTS:
        return None
    if parts.username or parts.password or parts.port or parts.path.rstrip("/") != "/playlist":
        return None
    candidate = (parse_qs(parts.query).get("list") or [""])[0]
    if not PLAYLIST_ID.fullmatch(candidate):
        raise ValueError("That YouTube playlist link has no valid playlist ID.")
    return candidate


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


BARE_ID = re.compile(r"([A-Za-z0-9_-]{11})(?:\.(?:webm|m4a|opus|mp3|mp4|ogg))?")


def bare_id(text: str) -> str | None:
    """A typed video ID like 3sUGkclhvV8 (or a cache filename like 3sUGkclhvV8.webm), else None.
    Without an extension the text must contain a digit, so ordinary 11-letter words stay searches."""
    m = BARE_ID.fullmatch(text.strip())
    if not m or (m.group(0) == m.group(1) and not re.search(r"\d", m.group(1))):
        return None
    return m.group(1)


def resolve(query: str) -> Track:
    """Blocking: look up one video by link, bare video ID or search text. Run in a thread."""
    video_id = video_id_from_url(query) or bare_id(query)
    if video_id and not video_id_from_url(query):
        try:
            return _resolve(query, video_id)
        except ValueError:
            raise
        except Exception:  # yt-dlp found no such video: treat the text as a search instead
            return _resolve(query, None)
    return _resolve(query, video_id)


def _resolve(query: str, video_id: str | None) -> Track:
    import yt_dlp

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
    duration = info.get("duration")
    return Track(str(info.get("title") or info["id"]), watch_url(info["id"]), remote=True, youtube=True,
                 duration=int(duration) if duration else None)


def _flat_tracks(url: str, limit: int, min_seconds: int = 0, max_seconds: int = MAX_SECONDS) -> list[Track]:
    import yt_dlp

    opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist",
            "playlistend": limit, "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    tracks = []
    for entry in (info or {}).get("entries") or []:
        vid = str((entry or {}).get("id", ""))
        if not VIDEO_ID.fullmatch(vid) or entry.get("live_status") == "is_live":
            continue
        duration = entry.get("duration") or 0
        if duration > max_seconds or (min_seconds and duration < min_seconds):
            continue
        tracks.append(Track(str(entry.get("title") or vid), watch_url(vid), remote=True, youtube=True,
                            duration=int(duration) if duration else None))
        if len(tracks) >= limit:
            break
    return tracks


def resolve_many(query: str, limit: int = MAX_PLAYLIST) -> list[Track]:
    """Blocking: a playlist link yields up to `limit` tracks; anything else one track."""
    list_id = playlist_id_from_url(query)
    if list_id:
        tracks = _flat_tracks("https://www.youtube.com/playlist?list=" + list_id, limit)
        if not tracks:
            raise ValueError("That playlist has no playable videos.")
        return tracks
    return [resolve(query)]


# "official audio/music video" searches return individual songs far more often than "songs"/"music",
# which mostly return hour-long mixes.
RADIO_QUERIES = ("{} official audio", "{} official music video", "{} song")


def genre_tracks(genre: str, exclude: set[str], count: int) -> list[Track]:
    """Blocking: `count` song-length YouTube videos for a genre, skipping `exclude` IDs.
    Long mixes, shorts and live streams are skipped so the radio plays individual songs."""
    genre = " ".join(genre.split())[:60]
    if not genre:
        raise ValueError("Name a genre, like lofi or 90s hip hop.")
    seen, found = set(exclude), []
    for template in RADIO_QUERIES:
        for track in _flat_tracks("ytsearch30:" + template.format(genre), 30, min_seconds=90, max_seconds=600):
            vid = video_id_of(track)
            if vid not in seen:
                seen.add(vid)
                found.append(track)
        if len(found) >= count * 2:
            break
    if not found:
        raise ValueError("Couldn't find songs for that genre.")
    return random.sample(found, min(count, len(found)))


def related(track: Track, exclude: set[str], limit: int = 25) -> Track | None:
    """Blocking: first video from YouTube's mix for this track not in `exclude`."""
    vid = video_id_of(track)
    url = f"https://www.youtube.com/watch?v={vid}&list=RD{vid}"
    for candidate in _flat_tracks(url, limit):
        if video_id_of(candidate) not in exclude and video_id_of(candidate) != vid:
            return candidate
    return None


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
