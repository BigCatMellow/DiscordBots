import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from musicbot import youtube
from musicbot.bot import Player
from musicbot.catalog import Track
from musicbot.prefetch import Prefetcher


def yt(n):
    vid = f"vid{n:08d}"
    return Track(f"T{n}", youtube.watch_url(vid), True, True)


class FakeProc:
    def __init__(self, path, rc=0):
        self.path, self.returncode = path, None
        self._rc = rc

    async def communicate(self):
        if self._rc == 0:
            self.path.write_bytes(b"audio")
        self.returncode = self._rc
        return (str(self.path) + "\n").encode(), b""

    def kill(self):
        self.returncode = -9

    async def wait(self):
        return self.returncode


class PrefetchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    def fake_exec(self, rc=0):
        async def run(*args, **kwargs):
            out = args[args.index("-o") + 1].replace("%(ext)s", "webm")
            return FakeProc(Path(out), rc)
        return patch("musicbot.prefetch.asyncio.create_subprocess_exec", side_effect=run)

    def files(self):
        return sorted(p.stem for p in self.dir.iterdir())

    async def run_sync(self, cache, current, pending):
        with self.fake_exec():
            cache.sync(current, pending)
            await asyncio.gather(*cache.tasks.values())

    async def test_window_includes_current_skips_non_youtube(self):
        cache = Prefetcher(self.dir, window=3)
        cache.start()
        t = [yt(i) for i in range(6)]
        with self.fake_exec():
            cache.sync(t[0], t[1:] + [Track("local", "/x.mp3")])
            # current (streaming) is downloaded in the background, plus the next 3
            self.assertEqual(sorted(cache.tasks), [f"vid0000000{i}" for i in (0, 1, 2, 3)])
            await asyncio.gather(*cache.tasks.values())
        self.assertEqual(self.files(), [f"vid0000000{i}" for i in (0, 1, 2, 3)])

    async def test_keeps_last_three_played(self):
        cache = Prefetcher(self.dir, window=10, keep_recent=3)
        cache.start()
        t = [yt(i) for i in range(6)]
        await self.run_sync(cache, None, t)
        self.assertEqual(len(self.files()), 6)
        for i in range(6):  # play through the whole queue
            await self.run_sync(cache, t[i], t[i + 1:])
        await self.run_sync(cache, None, [])
        self.assertEqual(self.files(), [f"vid0000000{i}" for i in (3, 4, 5)])
        # replaying a recent track uses its file without downloading again
        with self.fake_exec() as ex:
            cache.sync(None, [t[4]])
            ex.assert_not_called()
        self.assertIsNotNone(cache.path_for(t[4]))

    async def test_streamed_track_is_kept_after_playing(self):
        cache = Prefetcher(self.dir)
        cache.start()
        with self.fake_exec():
            cache.sync(yt(1), [])  # played on an empty queue: streams, downloads in background
            await asyncio.gather(*cache.tasks.values())
            cache.sync(None, [])  # finished
        self.assertEqual(self.files(), ["vid00000001"])
        self.assertEqual(cache.recent, ["vid00000001"])

    async def test_download_continues_when_track_starts(self):
        cache = Prefetcher(self.dir)
        cache.start()
        with self.fake_exec():
            cache.sync(None, [yt(1)])
            task = cache.tasks["vid00000001"]
            cache.sync(yt(1), [])  # became current before finishing
            self.assertFalse(task.cancelled())
            await asyncio.gather(task)
        self.assertIsNotNone(cache.path_for(yt(1)))

    async def test_failed_download_falls_back(self):
        cache = Prefetcher(self.dir)
        cache.start()
        with self.fake_exec(rc=1):
            cache.sync(None, [yt(1)])
            await asyncio.gather(*cache.tasks.values())
        self.assertIsNone(cache.path_for(yt(1)))
        self.assertEqual(cache.tasks, {})

    async def test_start_keeps_newest_three_downloads(self):
        import os
        for i in range(5):
            path = self.dir / f"vid0000000{i}.webm"
            path.write_bytes(b"x")
            os.utime(path, (1000 + i, 1000 + i))
        for junk in ("vid00000009.webm.part", "old.webm", "vid00000008.f251.webm"):
            (self.dir / junk).write_bytes(b"x")
        cache = Prefetcher(self.dir)
        cache.start()
        self.assertEqual(self.files(), ["vid00000002", "vid00000003", "vid00000004"])
        self.assertEqual(cache.recent, ["vid00000002", "vid00000003", "vid00000004"])
        self.assertIsNotNone(cache.path_for(yt(4)))

    async def test_player_uses_cached_file(self):
        cache = Prefetcher(self.dir)
        cache.start()
        track = yt(7)
        with self.fake_exec():
            cache.sync(None, [track])
            await asyncio.gather(*cache.tasks.values())
        player = Player(Path("/nonexistent"), cache)
        player.queue.enqueue(track)
        vc = MagicMock()
        with patch("musicbot.bot.discord.FFmpegPCMAudio") as ff, patch("musicbot.bot.discord.PCMVolumeTransformer"), \
             patch("musicbot.bot.youtube.open_stream") as stream:
            async with player.lock:
                player.start_next(vc)
        self.assertEqual(ff.call_args[0][0], str(cache.path_for(track)))
        stream.assert_not_called()


@unittest.skipUnless(os.environ.get("YOUTUBE_LIVE_TEST"), "set YOUTUBE_LIVE_TEST=1 to hit YouTube")
class LivePrefetchTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_prefetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Prefetcher(Path(tmp))
            cache.start()
            track = Track("x", youtube.watch_url("dQw4w9WgXcQ"), True, True)
            cache.sync(None, [track])
            await asyncio.wait_for(asyncio.gather(*cache.tasks.values()), 120)
            path = cache.path_for(track)
            self.assertIsNotNone(path)
            self.assertGreater(path.stat().st_size, 100_000)


if __name__ == "__main__":
    unittest.main()
