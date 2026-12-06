"""Download upcoming YouTube tracks ahead of playback so they play from local files."""
import asyncio
import logging
import subprocess
import sys
from pathlib import Path

from . import youtube
from .catalog import Track

log = logging.getLogger("musicbot.prefetch")


class Prefetcher:
    def __init__(self, directory: Path, window: int = 10, concurrency: int = 2, timeout: float = 300,
                 keep_recent: int = 3):
        self.dir = directory.expanduser().resolve()
        self.window = window
        self.timeout = timeout
        self.sem = asyncio.Semaphore(concurrency)
        self.tasks: dict[str, asyncio.Task] = {}
        self.ready: dict[str, Path] = {}
        self.keep_recent = keep_recent
        self.recent: list[str] = []  # oldest first

    def start(self):
        """Create the cache directory; keep the newest `keep_recent` finished downloads
        from the previous run (as recently played) and delete everything else."""
        self.dir.mkdir(parents=True, exist_ok=True)
        finished = []
        for path in self.dir.iterdir():
            if not path.is_file():
                continue
            vid, _, ext = path.name.partition(".")
            if youtube.VIDEO_ID.fullmatch(vid) and ext and "." not in ext and ext not in ("part", "ytdl", "tmp"):
                finished.append(path)
            else:
                path.unlink(missing_ok=True)
        finished.sort(key=lambda p: p.stat().st_mtime)
        keep = finished[-self.keep_recent:] if self.keep_recent else []
        for path in finished:
            if path not in keep:
                path.unlink(missing_ok=True)
        for path in keep:
            vid = path.name.partition(".")[0]
            self.ready[vid] = path.resolve()
            self.recent.append(vid)

    def path_for(self, track: Track) -> Path | None:
        path = self.ready.get(youtube.video_id_of(track)) if track.youtube else None
        return path if path and path.is_file() else None

    def sync(self, current, pending):
        """Download the current track and the next `window` queued YouTube tracks.

        The current track keeps streaming if it wasn't ready when it started; it is
        downloaded in the background so it joins the recently played files. Files of
        the last `keep_recent` played tracks are kept so replays start instantly.
        """
        ids = []
        for track in pending:
            if track is None or not track.youtube:
                continue
            vid = youtube.video_id_of(track)
            if vid not in ids:
                ids.append(vid)
            if len(ids) >= self.window:
                break
        want = set(ids)
        cur = youtube.video_id_of(current) if current is not None and current.youtube else None
        fetch = ([cur] if cur else []) + [v for v in ids if v != cur]
        for vid, task in list(self.tasks.items()):
            if vid not in want and vid != cur:
                task.cancel()
                del self.tasks[vid]
        for vid in list(self.ready):
            if vid not in want and vid != cur and vid not in self.recent:
                self.recent.append(vid)
        self.recent = [v for v in self.recent if v not in want and v != cur]
        while len(self.recent) > self.keep_recent:
            self.recent.pop(0)
        keep = want | {cur} | set(self.recent)
        for vid, path in list(self.ready.items()):
            if vid not in keep:
                path.unlink(missing_ok=True)
                del self.ready[vid]
        for vid in fetch:
            if vid not in self.ready and vid not in self.tasks:
                self.tasks[vid] = asyncio.create_task(self._download(vid))

    def _remove_partials(self, vid):
        for path in self.dir.glob(vid + ".*"):
            if path != self.ready.get(vid):
                path.unlink(missing_ok=True)

    async def _download(self, vid: str):
        me = asyncio.current_task()
        try:
            async with self.sem:
                proc = await asyncio.create_subprocess_exec(
                    sys.executable, "-m", "yt_dlp", "-q", "--no-warnings", "--no-playlist",
                    "-f", "bestaudio/best", "--no-simulate", "--print", "after_move:filepath",
                    "-o", str(self.dir / (vid + ".%(ext)s")), "--", youtube.watch_url(vid),
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                )
                try:
                    out, _ = await asyncio.wait_for(proc.communicate(), timeout=self.timeout)
                except BaseException:
                    if proc.returncode is None:
                        proc.kill()
                        await proc.wait()
                    self._remove_partials(vid)
                    raise
            lines = out.decode(errors="replace").strip().splitlines()
            path = Path(lines[-1]).resolve() if proc.returncode == 0 and lines else None
            if path and path.is_file() and path.parent == self.dir:
                self.ready[vid] = path
                log.info("Prefetched track")
            else:
                self._remove_partials(vid)
                log.warning("Prefetch failed (exit %s); will stream instead", proc.returncode)
        except asyncio.TimeoutError:
            log.warning("Prefetch timed out; will stream instead")
        except asyncio.CancelledError:
            pass
        finally:
            if self.tasks.get(vid) is me:
                del self.tasks[vid]
