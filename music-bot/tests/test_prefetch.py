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

    async def test_window_downloads_and_prunes(self):
        cache = Prefetcher(self.dir, window=3)
        cache.start()
        tracks = [yt(i) for i in range(5)] + [Track("local", "/x.mp3")]
        with self.fake_exec():
            cache.sync(tracks)
            self.assertEqual(len(cache.tasks), 3)
            await asyncio.gather(*cache.tasks.values())
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), [f"vid0000000{i}.webm" for i in range(3)])
        self.assertIsNotNone(cache.path_for(tracks[0]))
        self.assertIsNone(cache.path_for(tracks[4]))
        with self.fake_exec():
            cache.sync(tracks[2:])  # first two played
            await asyncio.gather(*cache.tasks.values())
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), [f"vid0000000{i}.webm" for i in range(2, 5)])
        cache.sync([])
        self.assertEqual(list(self.dir.iterdir()), [])

    async def test_failed_download_falls_back(self):
        cache = Prefetcher(self.dir)
        cache.start()
        with self.fake_exec(rc=1):
            cache.sync([yt(1)])
            await asyncio.gather(*cache.tasks.values())
        self.assertIsNone(cache.path_for(yt(1)))
        self.assertEqual(cache.tasks, {})

    async def test_start_clears_leftovers(self):
        (self.dir / "old.webm").write_bytes(b"x")
        Prefetcher(self.dir).start()
        self.assertEqual(list(self.dir.iterdir()), [])

    async def test_player_uses_cached_file(self):
        cache = Prefetcher(self.dir)
        cache.start()
        track = yt(7)
        with self.fake_exec():
            cache.sync([track])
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
            cache.sync([track])
            await asyncio.wait_for(asyncio.gather(*cache.tasks.values()), 120)
            path = cache.path_for(track)
            self.assertIsNotNone(path)
            self.assertGreater(path.stat().st_size, 100_000)


if __name__ == "__main__":
    unittest.main()
