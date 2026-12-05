"""On-disk queue state and saved playlists. Loaded tracks are re-validated so only
operator-controlled sources (library files, configured streams, YouTube video IDs) can play."""
import json
import logging
import os
import re
from pathlib import Path

from . import youtube
from .catalog import Track, local_path

log = logging.getLogger("musicbot.state")
NAME = re.compile(r"[\w .\-]{1,40}")
MAX_PLAYLISTS = 50
MAX_TRACKS = 100


def dump_track(track: Track) -> dict:
    return {"title": track.title, "source": track.source, "remote": track.remote, "youtube": track.youtube}


def load_track(data, root: Path, stream_urls: set[str]) -> Track | None:
    try:
        track = Track(str(data["title"])[:200], str(data["source"]), bool(data.get("remote")), bool(data.get("youtube")))
        if track.youtube:
            return Track(track.title, youtube.watch_url(youtube.video_id_of(track)), True, True)
        if track.remote:
            return track if track.source in stream_urls else None
        return Track(track.title, str(local_path(root, track.source)))
    except (KeyError, TypeError, ValueError, OSError):
        return None


def load_tracks(items, root, stream_urls) -> list[Track]:
    tracks = [load_track(item, root, stream_urls) for item in (items or [])[:MAX_TRACKS]]
    return [t for t in tracks if t is not None]


def write_json(path: Path, data):
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        log.exception("Ignoring unreadable %s", path.name)
        return default


class Playlists:
    def __init__(self, path: Path):
        self.path = path

    def _all(self) -> dict:
        data = read_json(self.path, {})
        return data if isinstance(data, dict) else {}

    @staticmethod
    def check_name(name: str) -> str:
        name = name.strip()
        if not NAME.fullmatch(name):
            raise ValueError("Playlist names are 1-40 letters, numbers, spaces, dots or dashes.")
        return name

    def names(self) -> list[str]:
        return sorted(self._all(), key=str.casefold)

    def save(self, name: str, tracks: list[Track]) -> int:
        name = self.check_name(name)
        if not tracks:
            raise ValueError("Nothing to save: the queue is empty.")
        data = self._all()
        key = next((k for k in data if k.casefold() == name.casefold()), name)
        if key not in data and len(data) >= MAX_PLAYLISTS:
            raise ValueError(f"Limit of {MAX_PLAYLISTS} playlists reached; delete one first.")
        data[key] = [dump_track(t) for t in tracks[:MAX_TRACKS]]
        write_json(self.path, data)
        return len(data[key])

    def load(self, name: str, root, stream_urls) -> list[Track]:
        name = self.check_name(name)
        data = self._all()
        key = next((k for k in data if k.casefold() == name.casefold()), None)
        if key is None:
            raise ValueError("No playlist with that name. See /music playlists.")
        return load_tracks(data[key], root, stream_urls)

    def delete(self, name: str):
        name = self.check_name(name)
        data = self._all()
        key = next((k for k in data if k.casefold() == name.casefold()), None)
        if key is None:
            raise ValueError("No playlist with that name.")
        del data[key]
        write_json(self.path, data)
