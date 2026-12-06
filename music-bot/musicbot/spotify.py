"""Spotify song links -> "Artist - Title" search, played from YouTube (Spotify gives bots no audio).
Reads only the public track page's metadata; no account or API key."""
import html
import re
from urllib.parse import urlsplit

import aiohttp

TRACK_ID = re.compile(r"[A-Za-z0-9]{22}")
HOSTS = {"open.spotify.com", "spotify.link", "spotify.app.link"}
META = re.compile(r'<meta (?:property|name)="(og:title|og:description)" content="([^"]*)"')


def is_spotify(text: str) -> bool:
    text = text.strip()
    if text.lower().startswith("spotify:"):
        return True
    host = (urlsplit(text).hostname or "").lower()
    return host in HOSTS


def track_id(text: str) -> str | None:
    """ID for open.spotify.com/(intl-xx/)track/<id> or spotify:track:<id>; None for short links."""
    text = text.strip()
    if text.lower().startswith("spotify:"):
        parts = text.split(":")
        if len(parts) == 3 and parts[1] == "track" and TRACK_ID.fullmatch(parts[2]):
            return parts[2]
        raise ValueError("Only Spotify **song** links work for now (not albums, playlists or artists).")
    parts = urlsplit(text)
    if (parts.hostname or "").lower() != "open.spotify.com":
        return None
    segments = [p for p in parts.path.split("/") if p]
    if segments and segments[0].startswith("intl-"):
        segments = segments[1:]
    if len(segments) >= 2 and segments[0] == "track" and TRACK_ID.fullmatch(segments[1]):
        return segments[1]
    raise ValueError("Only Spotify **song** links work for now (not albums, playlists or artists).")


async def song_query(link: str) -> tuple[str, str]:
    """Return (YouTube search query, display title) for a Spotify song link."""
    tid = track_id(link)
    url = f"https://open.spotify.com/track/{tid}" if tid else link.strip()
    if not url.lower().startswith("https://"):
        raise ValueError("That Spotify link doesn't look right.")
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)", "Accept-Language": "en"}
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
        async with session.get(url, allow_redirects=True, max_redirects=5) as resp:
            final = urlsplit(str(resp.url))
            if (final.hostname or "").lower() != "open.spotify.com" or resp.status != 200:
                raise ValueError("Couldn't read that Spotify link.")
            if tid is None:
                track_id(str(resp.url))  # short link must land on a song page
            page = (await resp.content.read(1_000_000)).decode("utf-8", errors="replace")
    meta = {k: html.unescape(v) for k, v in META.findall(page)}
    title = meta.get("og:title", "").strip()
    artist = meta.get("og:description", "").split("·")[0].strip()
    if not title:
        raise ValueError("Couldn't find the song name on that Spotify page.")
    display = f"{artist} - {title}" if artist else title
    return f"{display} official audio", display[:150]
