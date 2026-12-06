import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from musicbot import spotify, youtube
from musicbot.bot import MusicBot, Player, fmt_time, progress_bar, requested_by
from musicbot.catalog import Track
from musicbot.state import backup, dump_track, load_tracks
from musicbot.stats import Stats


def yt(vid, title="Song", **kw):
    return Track(title, youtube.watch_url(vid), True, True, **kw)


class ProgressTests(unittest.TestCase):
    def test_format(self):
        self.assertEqual(fmt_time(65), "1:05")
        self.assertEqual(fmt_time(3725), "1:02:05")
        self.assertEqual(progress_bar(0, 100, 10), "`0:00` ●───────── `1:40`")
        self.assertEqual(progress_bar(50, 100, 10), "`0:50` ━━━━━●──── `1:40`")
        self.assertEqual(progress_bar(500, 100, 10), "`1:40` ━━━━━━━━━● `1:40`")
        self.assertEqual(progress_bar(12, None), "⏱️ `0:12`")

    def test_requested_by(self):
        self.assertIn("Pat", requested_by(Track("x", "x", requester_id=1, requester_name="Pat"), None))
        self.assertIn("Radio", requested_by(Track("x", "x"), "lofi"))
        self.assertIn("Autoplay", requested_by(Track("x", "x"), None))

    def test_pause_excluded_from_elapsed(self):
        p = Player(Path("/x"))
        p.started_at = time.monotonic() - 30
        p.mark_paused()
        p.paused_at -= 10  # paused 10s ago
        self.assertAlmostEqual(p.elapsed(), 20, delta=0.5)
        p.mark_resumed()
        self.assertAlmostEqual(p.elapsed(), 20, delta=0.5)


class TrackExtrasTests(unittest.TestCase):
    def test_extras_round_trip_and_identity(self):
        t = yt("dQw4w9WgXcQ", duration=213, requester_id=5, requester_name="Pat")
        self.assertEqual(t, yt("dQw4w9WgXcQ"))  # extras don't change identity
        back = load_tracks([dump_track(t)], Path("/x"), set())[0]
        self.assertEqual((back.duration, back.requester_id, back.requester_name), (213, 5, "Pat"))
        bad = dump_track(t) | {"duration": "long", "requester_id": "x"}
        back = load_tracks([bad], Path("/x"), set())[0]
        self.assertEqual((back.duration, back.requester_id), (None, None))


class HistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_previous_goes_back_and_requeues_current(self):
        p = Player(Path("/x"))
        a, b, c = yt("aaaaaaaaaaa", "A"), yt("bbbbbbbbbbb", "B"), yt("ccccccccccc", "C")
        vc = MagicMock()
        vc.is_playing.return_value = False
        vc.is_paused.return_value = False
        for t in (a, b, c):
            p.queue.enqueue(t)
        with patch("musicbot.bot.youtube.open_stream"), patch("musicbot.bot.PipedAudio"), \
             patch("musicbot.bot.discord.PCMVolumeTransformer"):
            async with p.lock:
                p.start_next(vc)          # A
                p.start_next(vc)          # B
                self.assertEqual([t.title for t in p.played], ["A"])
                self.assertEqual(p.previous(vc).title, "A")
                self.assertEqual(p.queue.current.title, "A")
                self.assertEqual([t.title for t in p.queue.pending], ["B", "C"])
                self.assertEqual(list(p.played), [])  # going back doesn't record B twice
                with self.assertRaises(ValueError):
                    p.previous(vc)

    def test_park_keeps_queue(self):
        p = Player(Path("/x"))
        p.queue.current = yt("aaaaaaaaaaa", "A")
        p.queue.enqueue(yt("bbbbbbbbbbb", "B"))
        p.radio, p.autoplay = "jazz", True
        p.park()
        self.assertIsNone(p.queue.current)
        self.assertEqual([t.title for t in p.queue.pending], ["A", "B"])
        self.assertEqual((p.radio, p.autoplay), ("jazz", True))


def member(uid, name="Pat", bot=False):
    m = MagicMock()
    m.id, m.display_name, m.bot = uid, name, bot
    m.guild.id = 1
    return m


class VoiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.bot = MusicBot(1, t, t / "s.json", 180, cache_dir=t / "c", state_file=t / "state.json")
        self.bot._connection.user = MagicMock(id=999)
        self.bot.react = MagicMock()
        self.channel = MagicMock(spec=discord.VoiceChannel)
        self.channel.id = 77
        self.vc = MagicMock(spec=discord.VoiceClient)
        self.vc.is_connected.return_value = True
        self.vc.channel = self.channel

    async def asyncTearDown(self):
        await self.bot.close()
        self.tmp.cleanup()

    async def test_pause_when_empty_and_resume_on_return(self):
        pat = member(5)
        pat.guild.voice_client = self.vc
        self.channel.members = []
        self.vc.is_playing.return_value = True
        before, after = MagicMock(channel=self.channel), MagicMock(channel=None)
        await self.bot.on_voice_state_update(pat, before, after)
        self.vc.pause.assert_called_once()
        self.assertTrue(self.bot.paused_for_empty)
        self.assertIsNotNone(self.bot.empty_since)
        self.channel.members = [pat]
        self.vc.is_paused.return_value = True
        await self.bot.on_voice_state_update(pat, MagicMock(channel=None), MagicMock(channel=self.channel))
        self.vc.resume.assert_called_once()
        self.assertIsNone(self.bot.empty_since)
        self.bot.react.assert_called_with("join", pat)

    async def test_rejoins_for_returning_listener(self):
        pat = member(5)
        pat.guild.voice_client = None
        self.bot.voice_channel_id = 77
        self.bot.player.queue.enqueue(yt("aaaaaaaaaaa"))
        self.channel.connect = AsyncMock(return_value=self.vc)
        with patch.object(Player, "start_next") as start:
            await self.bot.on_voice_state_update(pat, MagicMock(channel=None), MagicMock(channel=self.channel))
        self.channel.connect.assert_awaited_once()
        start.assert_called_once()

    async def test_bot_disconnect_keeps_queue(self):
        me = member(999, bot=True)
        me.guild.voice_client = None
        self.bot.player.queue.current = yt("aaaaaaaaaaa", "A")
        self.bot.announce = MagicMock()
        await self.bot.on_voice_state_update(me, MagicMock(channel=self.channel), MagicMock(channel=None))
        self.assertEqual([t.title for t in self.bot.player.queue.pending], ["A"])


class ReactTests(unittest.IsolatedAsyncioTestCase):
    async def test_rate_limited(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            bot = MusicBot(1, t, t / "s.json", 180, cache_dir=t / "c", state_file=t / "state.json")
            bot.request_channel_id = 50
            ch = MagicMock(spec=discord.TextChannel)
            ch.send = AsyncMock()
            bot.get_channel = MagicMock(return_value=ch)
            bot.react("join", member(5))
            bot.react("join", member(6))  # within 60s of the last one: skipped
            await asyncio.sleep(0)
            self.assertEqual(ch.send.await_count, 1)
            self.assertTrue(ch.send.await_args.kwargs["silent"])
            await bot.close()


class StatsTests(unittest.TestCase):
    def test_counts_and_persist(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stats.json"
            st = Stats(path)
            st.record(yt("aaaaaaaaaaa", "A", requester_id=1, requester_name="Pat"))
            st.record(yt("aaaaaaaaaaa", "A", requester_id=1, requester_name="Pat"))
            st.record(yt("bbbbbbbbbbb", "B", requester_id=2, requester_name="Sam"))
            st.record(yt("ccccccccccc", "C"))  # radio
            st2 = Stats(path)
            self.assertEqual((st2.total, st2.radio), (4, 1))
            self.assertEqual(st2.top_users()[0], (1, "Pat", 2))
            self.assertEqual(st2.top_songs()[0], ("A", 2))


class SpotifyTests(unittest.TestCase):
    def test_links(self):
        tid = "4PTG3Z6ehGkBFwjybzWkR8"
        self.assertTrue(spotify.is_spotify(f"https://open.spotify.com/track/{tid}?si=x"))
        self.assertTrue(spotify.is_spotify(f"spotify:track:{tid}"))
        self.assertTrue(spotify.is_spotify("https://spotify.link/abc"))
        self.assertFalse(spotify.is_spotify("https://evil.example/track/" + tid))
        self.assertEqual(spotify.track_id(f"https://open.spotify.com/intl-de/track/{tid}"), tid)
        self.assertEqual(spotify.track_id(f"spotify:track:{tid}"), tid)
        self.assertIsNone(spotify.track_id("https://spotify.link/abc"))
        for bad in (f"https://open.spotify.com/album/{tid}", f"https://open.spotify.com/playlist/{tid}",
                    f"spotify:album:{tid}", "https://open.spotify.com/track/short"):
            with self.assertRaises(ValueError, msg=bad):
                spotify.track_id(bad)


class BackupTests(unittest.TestCase):
    def test_backup_and_rotation(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "playlists.json").write_text("{}")
            for d in range(20):
                (t / "backups" / f"2026-01-{d + 1:02d}").mkdir(parents=True)
            backup([t / "playlists.json", t / "missing.json"], t / "backups", keep_days=14)
            days = sorted(p.name for p in (t / "backups").iterdir())
            self.assertEqual(len(days), 14)
            self.assertTrue(any((t / "backups" / d / "playlists.json").exists() for d in days))


if __name__ == "__main__":
    unittest.main()
