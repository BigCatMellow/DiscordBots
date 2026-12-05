"""Lyrics lookup via lrclib.net (free, no account). Only the song title is sent."""
import re

import aiohttp

API = "https://lrclib.net/api/search"
NOISE = re.compile(
    r"[\(\[][^\)\]]*(official|video|audio|lyric|visuali[sz]er|remaster|hd|4k|mv|live)[^\)\]]*[\)\]]",
    re.IGNORECASE,
)


def clean_title(title: str) -> str:
    title = NOISE.sub("", title)
    title = re.sub(r"\s+", " ", title.replace("|", " ")).strip(" -")
    return title[:150]


async def find(title: str, session: aiohttp.ClientSession | None = None) -> tuple[str, str] | None:
    """Return (display name, lyrics) or None."""
    query = clean_title(title)
    if not query:
        return None
    own = session is None
    session = session or aiohttp.ClientSession(headers={"User-Agent": "self-hosted-discord-music-bot"})
    try:
        async with session.get(API, params={"q": query}, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            if resp.status != 200:
                return None
            results = await resp.json(content_type=None)
    finally:
        if own:
            await session.close()
    for item in results if isinstance(results, list) else []:
        text = (item or {}).get("plainLyrics")
        if text:
            return f"{item.get('artistName', '?')} - {item.get('trackName', '?')}", text
    return None
