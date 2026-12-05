import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from musicbot.bot import Player
from musicbot.catalog import Track

class PlayerTests(unittest.IsolatedAsyncioTestCase):
    async def test_completion_and_stale_callback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "first.mp3"
            second = root / "second.mp3"
            first.touch()
            second.touch()
            player = Player(root)
            a = Track("A", str(first))
            b = Track("B", str(second))
            vc = MagicMock()
            vc.is_connected.return_value = True
            player.queue.enqueue(a)
            player.queue.enqueue(b)
            with patch("musicbot.bot.discord.FFmpegPCMAudio"), patch("musicbot.bot.discord.PCMVolumeTransformer"):
                async with player.lock:
                    player.start_next(vc)
                token = player.generation
                self.assertEqual(player.queue.current, a)
                await player.on_finished(vc, token, None)
                self.assertEqual(player.queue.current, b)
                await player.on_finished(vc, token, None)
                self.assertEqual(player.queue.current, b)
                token = player.generation
                async with player.lock:
                    player.reset()
                await player.on_finished(vc, token, None)
                self.assertIsNone(player.queue.current)
                self.assertEqual(vc.play.call_count, 2)

    async def test_skip_does_not_repeat(self):
        player = Player(Path("."))
        a = Track("A", "https://example.org/a", True)
        b = Track("B", "https://example.org/b", True)
        vc = MagicMock()
        vc.is_connected.return_value = True
        player.queue.enqueue(a)
        player.queue.enqueue(b)
        player.queue.repeat = "track"
        with patch("musicbot.bot.discord.FFmpegPCMAudio"), patch("musicbot.bot.discord.PCMVolumeTransformer"):
            async with player.lock:
                player.start_next(vc)
                player.skipping = True
            await player.on_finished(vc, player.generation, None)
            self.assertEqual(player.queue.current, b)
