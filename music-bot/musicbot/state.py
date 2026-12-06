"""On-disk queue state and saved playlists. Loaded tracks are re-validated so only
operator-controlled sources (library files, configured streams, YouTube video IDs) can play."""
import json
import logging
import os
import re
import shutil
import time
from pathlib import Path

from . import youtube
from .catalog import Track, local_path

log = logging.getLogger("musicbot.state")
NAME = re.compile(r"[\w .\-]{1,40}")
MAX_PLAYLISTS = 50
MAX_TRACKS = 100


def dump_track(track: Track) -> dict:
    return {"title": track.title, "source": track.source, "remote": track.remote, "youtube": track.youtube,
            "duration": track.duration, "requester_id": track.requester_id, "requester_name": track.requester_name}


def _extras(data) -> dict:
    duration, rid, rname = data.get("duration"), data.get("requester_id"), data.get("requester_name")
    return {
        "duration": duration if isinstance(duration, int) and 0 < duration < 100_000 else None,
        "requester_id": rid if isinstance(rid, int) else None,
        "requester_name": str(rname)[:64] if isinstance(rname, str) else None,
    }


def load_track(data, root: Path, stream_urls: set[str]) -> Track | None:
    try:
        track = Track(str(data["title"])[:200], str(data["source"]), bool(data.get("remote")), bool(data.get("youtube")))
        extra = _extras(data)
        if track.youtube:
            return Track(track.title, youtube.watch_url(youtube.video_id_of(track)), True, True, **extra)
        if track.remote:
            return Track(track.title, track.source, True, **extra) if track.source in stream_urls else None
        return Track(track.title, str(local_path(root, track.source)), **extra)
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


def backup(files: list[Path], directory: Path, keep_days: int = 14):
    """Copy files into directory/YYYY-MM-DD/ (once per day) and drop backups older than keep_days."""
    today = directory / time.strftime("%Y-%m-%d")
    today.mkdir(parents=True, exist_ok=True, mode=0o700)
    for f in files:
        if f.is_file() and not (today / f.name).exists():
            shutil.copy2(f, today / f.name)
    days = sorted(p for p in directory.iterdir() if p.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.name))
    for old in days[:-keep_days]:
        shutil.rmtree(old, ignore_errors=True)
