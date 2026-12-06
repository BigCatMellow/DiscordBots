"""Only operator-controlled sources enter FFmpeg."""
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit
import json

EXTENSIONS = {".mp3", ".flac", ".wav", ".ogg", ".opus", ".m4a", ".aac"}

@dataclass(frozen=True)
class Track:
    title: str
    source: str
    remote: bool = False
    youtube: bool = False
    # Extra info; not part of track identity.
    duration: int | None = field(default=None, compare=False)
    requester_id: int | None = field(default=None, compare=False)   # None = added by radio/autoplay
    requester_name: str | None = field(default=None, compare=False)

def local_path(root: Path, source: str) -> Path:
    root = root.resolve()
    path = Path(source).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file() or path.suffix.lower() not in EXTENSIONS:
        raise ValueError("Track is outside the music library or unsupported")
    return path

def load_catalog(root: Path, streams: Path) -> list[Track]:
    root = root.resolve()
    tracks = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or path.suffix.lower() not in EXTENSIONS:
            continue
        try:
            safe = local_path(root, str(path))
        except (OSError, ValueError):
            continue
        tracks.append(Track(str(path.relative_to(root).with_suffix("")), str(safe)))
    if streams.is_file():
        data = json.loads(streams.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("streams.json must map names to trusted audio URLs")
        for name, url in data.items():
            if not isinstance(url, str) or not name.strip():
                raise ValueError("Invalid stream entry")
            parsed = urlsplit(url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError("Streams require HTTP(S) URLs without credentials")
            tracks.append(Track(name, url, True))
    return tracks

def search(tracks: list[Track], query: str) -> list[Track]:
    q = query.strip().casefold()
    if not q:
        return []
    exact = [t for t in tracks if t.title.casefold() == q]
    if exact:
        return exact
    words = q.split()
    return [t for t in tracks if all(w in t.title.casefold() for w in words)]
