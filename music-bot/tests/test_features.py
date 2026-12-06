import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from musicbot import lyrics, youtube
from musicbot.bot import Controls, MusicBot, Player
from musicbot.catalog import Track
from musicbot.state import Playlists, load_tracks

VID = "dQw4w9WgXcQ"


def yt(vid=VID, title="Song"):
    return Track(title, youtube.watch_url(vid), True, True)


class StateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.root = self.dir / "music"
        self.root.mkdir()
        (self.root / "a.mp3").touch()

    def tearDown(self):
        self.tmp.cleanup()

    def test_load_tracks_revalidates(self):
        items = [
            {"title": "local", "source": str(self.root / "a.mp3")},
            {"title": "outside", "source": "/etc/passwd"},
            {"title": "yt", "source": youtube.watch_url(VID) + "&x=1", "remote": True, "youtube": True},
            {"title": "bad yt", "source": "https://evil.example/watch?v=" + VID, "remote": True, "youtube": True},
            {"title": "stream", "source": "https://radio.example/s", "remote": True},
            {"title": "unknown stream", "source": "https://other.example/s", "remote": True},
            {"nonsense": 1},
        ]
        tracks = load_tracks(items, self.root, {"https://radio.example/s"})
        self.assertEqual([t.title for t in tracks], ["local", "yt", "bad yt", "stream"])
        # YouTube sources are rebuilt from the validated ID, whatever host was stored
        self.assertTrue(all(t.source == youtube.watch_url(VID) for t in tracks if t.youtube))

    def test_playlists(self):
        pl = Playlists(self.dir / "playlists.json")
        self.assertEqual(pl.save("Chill Mix", [yt()]), 1)
        self.assertEqual(pl.names(), ["Chill Mix"])
        self.assertEqual(pl.load("chill mix", self.root, set()), [yt()])
        pl.save("CHILL MIX", [yt(), yt("aaaaaaaaaaa")])  # case-insensitive overwrite
        self.assertEqual(pl.names(), ["Chill Mix"])
        self.assertEqual(len(pl.load("Chill Mix", self.root, set())), 2)
        for bad in ("", "../x", "a" * 41, "na/me"):
            with self.assertRaises(ValueError):
                pl.save(bad, [yt()])
        with self.assertRaises(ValueError):
            pl.save("empty", [])
        pl.delete("chill mix")
        self.assertEqual(pl.names(), [])
        with self.assertRaises(ValueError):
            pl.load("chill mix", self.root, set())


class PersistTests(unittest.IsolatedAsyncioTestCase):
    async def test_queue_survives_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            kw = dict(cache_dir=tmp / "cache", state_file=tmp / "state.json", playlists_file=tmp / "pl.json")
            bot = MusicBot(1, tmp, tmp / "streams.json", 180, **kw)
            bot.voice_channel_id, bot.text_channel_id = 11, 22
            p = bot.player
            p.queue.current = yt(title="now")
            p.queue.enqueue(yt("bbbbbbbbbbb", "next"))
            p.queue.repeat, p.volume, p.autoplay = "queue", 0.3, True
            p.changed()
            # shutdown must not wipe the saved queue
            bot.closing = True
            p.on_start = None
            p.reset()
            saved = json.loads((tmp / "state.json").read_text())
            self.assertEqual([t["title"] for t in saved["queue"]], ["now", "next"])
            bot2 = MusicBot(1, tmp, tmp / "streams.json", 180, **kw)
            bot2.restore_state()
            q = bot2.player.queue
            self.assertEqual([t.title for t in q.pending], ["now", "next"])
            self.assertEqual((q.repeat, bot2.player.volume, bot2.player.autoplay), ("queue", 0.3, True))
            self.assertEqual((bot2.voice_channel_id, bot2.text_channel_id), (11, 22))
            await bot.close()
            await bot2.close()

    async def test_stop_clears_saved_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            bot = MusicBot(1, tmp, tmp / "s.json", 180, cache_dir=tmp / "c", state_file=tmp / "state.json")
            bot.player.on_start = None
            bot.player.queue.enqueue(yt())
            bot.player.changed()
            bot.player.reset()  # /music stop
            self.assertEqual(json.loads((tmp / "state.json").read_text())["queue"], [])
            await bot.close()


class AutoplayTests(unittest.IsolatedAsyncioTestCase):
    async def test_autoplay_queues_related_when_idle(self):
        player = Player(Path("/x"))
        player.autoplay = True
        player.last_track = yt()
        player.history.append(VID)
        vc = MagicMock()
        rel = yt("ccccccccccc", "related")
        with patch("musicbot.bot.youtube.related", return_value=rel) as related, \
             patch.object(Player, "start_next") as start:
            await player.autoplay_next(vc, player.generation, player.last_track)
        self.assertIn(VID, related.call_args[0][1])  # history excluded
        self.assertEqual(list(player.queue.pending), [rel])
        start.assert_called_once()

    async def test_autoplay_discarded_if_user_acted(self):
        player = Player(Path("/x"))
        player.autoplay = True
        vc = MagicMock()
        gen = player.generation
        player.reset()  # e.g. /music stop during lookup
        with patch("musicbot.bot.youtube.related", return_value=yt("ccccccccccc")), \
             patch.object(Player, "start_next") as start:
            await player.autoplay_next(vc, gen, yt())
        start.assert_not_called()
        self.assertEqual(len(player.queue.pending), 0)

    async def test_empty_queue_triggers_autoplay(self):
        player = Player(Path("/x"))
        player.autoplay = True
        player.last_track = yt()
        with patch.object(Player, "autoplay_next", new=MagicMock(return_value=asyncio.sleep(0))) as ap:
            async with player.lock:
                player.start_next(MagicMock())
            await asyncio.sleep(0)
        ap.assert_called_once()


class PlaylistLinkTests(unittest.TestCase):
    def test_playlist_links(self):
        self.assertEqual(youtube.playlist_id_from_url("https://www.youtube.com/playlist?list=PLabcdefghij"), "PLabcdefghij")
        self.assertIsNone(youtube.playlist_id_from_url(f"https://www.youtube.com/watch?v={VID}&list=PLabcdefghij"))
        self.assertIsNone(youtube.playlist_id_from_url("https://evil.example/playlist?list=PLabcdefghij"))
        with self.assertRaises(ValueError):
            youtube.playlist_id_from_url("https://www.youtube.com/playlist?list=bad")

    def test_resolve_many_filters_and_limits(self):
        entries = [{"id": VID, "title": "ok"}, {"id": "bad"}, {"id": "aaaaaaaaaaa", "duration": 99999},
                   {"id": "bbbbbbbbbbb", "live_status": "is_live"}, None, {"id": "ccccccccccc", "title": "ok2"},
                   {"id": "ddddddddddd"}]
        ydl = MagicMock()
        ydl.__enter__.return_value.extract_info.return_value = {"entries": entries}
        with patch("yt_dlp.YoutubeDL", return_value=ydl):
            tracks = youtube.resolve_many("https://www.youtube.com/playlist?list=PLabcdefghij", limit=2)
        self.assertEqual([t.title for t in tracks], ["ok", "ok2"])


class MiscTests(unittest.IsolatedAsyncioTestCase):
    def test_clean_title(self):
        self.assertEqual(lyrics.clean_title("Artist - Song (Official Music Video) [HD]"), "Artist - Song")
        self.assertEqual(lyrics.clean_title("Artist - Song (feat. X)"), "Artist - Song (feat. X)")

    async def test_controls_are_persistent(self):
        bot = MusicBot(1, Path("music"), Path("s.json"), 180)
        view = Controls(bot.music_commands)
        self.assertTrue(view.is_persistent())
        self.assertEqual({c.custom_id for c in view.children},
                         {"music:previous", "music:toggle", "music:skip", "music:stop", "music:shuffle", "music:queue"})
        await bot.close()

    def test_playlist_autocomplete_registered(self):
        bot = MusicBot(1, Path("music"), Path("s.json"), 180)
        group = next(c for c in bot.music_commands.commands if c.name == "playlist")
        cmds = {c.name: c for c in group.commands}
        for name in ("load", "delete"):
            self.assertIsNotNone(cmds[name]._params["name"].autocomplete, name)


if __name__ == "__main__":
    unittest.main()


class RadioTests(unittest.IsolatedAsyncioTestCase):
    def test_genre_tracks_filters_and_excludes(self):
        entries = [{"id": f"a{i:010d}", "title": f"s{i}", "duration": 200} for i in range(8)]
        entries += [{"id": "longmix0000", "duration": 3600}, {"id": "short000000", "duration": 30},
                    {"id": "live0000000", "duration": 200, "live_status": "is_live"}]
        ydl = MagicMock()
        ydl.__enter__.return_value.extract_info.return_value = {"entries": entries}
        with patch("yt_dlp.YoutubeDL", return_value=ydl):
            tracks = youtube.genre_tracks("  lo   fi ", {"a0000000000"}, 5)
        ids = {youtube.video_id_of(t) for t in tracks}
        self.assertEqual(len(tracks), 5)
        self.assertTrue(ids <= {f"a{i:010d}" for i in range(1, 8)})
        self.assertIn("ytsearch30:lo fi", ydl.__enter__.return_value.extract_info.call_args_list[0][0][0])
        with self.assertRaises(ValueError):
            youtube.genre_tracks("   ", set(), 5)

    async def test_radio_tops_up_when_low(self):
        player = Player(Path("/x"))
        player.autoplay, player.radio = True, "lofi"
        player.queue.current = yt("aaaaaaaaaaa")
        player.queue.enqueue(yt("bbbbbbbbbbb"))
        vc = MagicMock()
        more = [yt("ccccccccccc"), yt("ddddddddddd")]
        with patch("musicbot.bot.youtube.genre_tracks", return_value=more) as gt, \
             patch.object(Player, "start_next") as start:
            async with player.lock:
                player.maybe_top_up(vc)
                player.maybe_top_up(vc)  # no duplicate refill while one is running
            await asyncio.sleep(0.05)
        gt.assert_called_once()
        self.assertEqual(gt.call_args[0][0], "lofi")
        self.assertTrue({"aaaaaaaaaaa", "bbbbbbbbbbb"} <= gt.call_args[0][1])  # no duplicates of queued songs
        self.assertEqual([t.title for t in player.queue.pending], ["Song"] * 3)
        self.assertFalse(player.refilling)
        start.assert_not_called()  # something is still playing

    async def test_no_top_up_when_enough_queued_or_radio_off(self):
        player = Player(Path("/x"))
        player.autoplay, player.radio = True, "lofi"
        for i in range(3):
            player.queue.enqueue(yt(f"x{i:010d}"))
        with patch.object(asyncio, "get_running_loop") as loop:
            player.maybe_top_up(MagicMock())
            player.radio = None
            player.queue.pending.clear()
            player.maybe_top_up(MagicMock())
        loop.assert_not_called()

    async def test_empty_queue_with_radio_starts_next_after_refill(self):
        player = Player(Path("/x"))
        player.autoplay, player.radio = True, "jazz"
        vc = MagicMock()
        with patch("musicbot.bot.youtube.genre_tracks", return_value=[yt("ccccccccccc")]), \
             patch.object(Player, "start_next", autospec=True, side_effect=lambda self, vc, completed=False: None) as start:
            await player.radio_top_up(vc, "jazz")
        start.assert_called_once()

    async def test_stale_refill_ignored_after_stop(self):
        player = Player(Path("/x"))
        player.autoplay, player.radio = True, "jazz"
        player.reset()  # /music stop while refill in flight
        with patch("musicbot.bot.youtube.genre_tracks", return_value=[yt("ccccccccccc")]):
            await player.radio_top_up(MagicMock(), "jazz")
        self.assertEqual(len(player.queue.pending), 0)

    def test_stop_ends_radio(self):
        player = Player(Path("/x"))
        player.radio = "jazz"
        player.reset()
        self.assertIsNone(player.radio)
