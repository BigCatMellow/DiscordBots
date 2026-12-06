"""Play counts per requester and per song, for /music stats."""
from pathlib import Path

from . import youtube
from .catalog import Track
from .state import read_json, write_json

MAX_SONGS = 500


class Stats:
    def __init__(self, path: Path):
        self.path = path
        data = read_json(path, {})
        data = data if isinstance(data, dict) else {}
        self.total = int(data.get("total", 0)) if isinstance(data.get("total"), int) else 0
        self.radio = int(data.get("radio", 0)) if isinstance(data.get("radio"), int) else 0
        self.users = data.get("users") if isinstance(data.get("users"), dict) else {}
        self.songs = data.get("songs") if isinstance(data.get("songs"), dict) else {}

    @staticmethod
    def key(track: Track) -> str:
        return "yt:" + youtube.video_id_of(track) if track.youtube else track.source

    def record(self, track: Track):
        self.total += 1
        if track.requester_id is None:
            self.radio += 1
        else:
            user = self.users.setdefault(str(track.requester_id), {"name": track.requester_name or "?", "plays": 0})
            user["plays"] = int(user.get("plays", 0)) + 1
            user["name"] = track.requester_name or user.get("name") or "?"
        song = self.songs.setdefault(self.key(track), {"title": track.title[:120], "plays": 0})
        song["plays"] = int(song.get("plays", 0)) + 1
        if len(self.songs) > MAX_SONGS:
            least = min(self.songs, key=lambda k: self.songs[k].get("plays", 0))
            del self.songs[least]
        try:
            write_json(self.path, {"total": self.total, "radio": self.radio, "users": self.users, "songs": self.songs})
        except OSError:
            pass

    def top_users(self, n=5):
        rows = sorted(self.users.items(), key=lambda kv: kv[1].get("plays", 0), reverse=True)[:n]
        return [(int(uid), info.get("name", "?"), info.get("plays", 0)) for uid, info in rows]

    def top_songs(self, n=5):
        rows = sorted(self.songs.values(), key=lambda s: s.get("plays", 0), reverse=True)[:n]
        return [(s.get("title", "?"), s.get("plays", 0)) for s in rows]
