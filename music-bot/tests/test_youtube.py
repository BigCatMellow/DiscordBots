import os
import subprocess
import sys
import unittest
import unittest.mock
from unittest.mock import MagicMock, patch

from musicbot import youtube
from musicbot.bot import PipedAudio, Player
from musicbot.catalog import Track

VID = "dQw4w9WgXcQ"


class LinkTests(unittest.TestCase):
    def test_accepted_links(self):
        for url in (
            f"https://www.youtube.com/watch?v={VID}",
            f"https://youtube.com/watch?v={VID}&list=PL123&t=10",
            f"http://m.youtube.com/watch?v={VID}",
            f"https://music.youtube.com/watch?v={VID}",
            f"https://youtu.be/{VID}?si=abc",
            f"https://www.youtube.com/shorts/{VID}",
        ):
            self.assertEqual(youtube.video_id_from_url(url), VID, url)

    def test_plain_text_is_search(self):
        self.assertIsNone(youtube.video_id_from_url("never gonna give you up"))

    def test_rejected_links(self):
        for url in (
            "https://example.com/watch?v=" + VID,
            "https://youtube.com.evil.example/watch?v=" + VID,
            "https://user:pw@www.youtube.com/watch?v=" + VID,
            "https://www.youtube.com:8443/watch?v=" + VID,
            "https://www.youtube.com/playlist?list=PL123",
            "https://www.youtube.com/watch?v=short",
            "https://www.youtube.com/watch?v=" + VID + "x",
            "file:///etc/passwd",
        ):
            if url.startswith("file"):
                self.assertIsNone(youtube.video_id_from_url(url))
                continue
            with self.assertRaises(ValueError, msg=url):
                youtube.video_id_from_url(url)

    def test_watch_url_rejects_injection(self):
        with self.assertRaises(ValueError):
            youtube.watch_url("--exec=rm -rf")


class ResolveTests(unittest.TestCase):
    def fake(self, info):
        ydl = MagicMock()
        ydl.__enter__.return_value.extract_info.return_value = info
        return patch("yt_dlp.YoutubeDL", return_value=ydl), ydl

    def test_search_takes_first_entry(self):
        p, ydl = self.fake({"entries": [{"id": VID, "title": "Song", "duration": 200}]})
        with p:
            track = youtube.resolve("some song")
        self.assertEqual(track, Track("Song", youtube.watch_url(VID), True, True))
        self.assertEqual(ydl.__enter__.return_value.extract_info.call_args[0][0], "ytsearch1:some song")

    def test_link_uses_canonical_url(self):
        p, ydl = self.fake({"id": VID, "title": "Song"})
        with p:
            youtube.resolve(f"https://youtu.be/{VID}?si=x")
        self.assertEqual(ydl.__enter__.return_value.extract_info.call_args[0][0], youtube.watch_url(VID))

    def test_rejects_live_long_and_empty(self):
        for info in ({"id": VID, "is_live": True}, {"id": VID, "duration": 4 * 3600}, {"entries": []}, {"id": "bad"}):
            p, _ = self.fake(info)
            with p, self.assertRaises(ValueError):
                youtube.resolve("x")


class PlaybackTests(unittest.IsolatedAsyncioTestCase):
    async def test_helper_killed_when_start_fails(self):
        helper = MagicMock()
        helper.poll.return_value = None
        player = Player(MagicMock())
        player.queue.enqueue(Track("Y", youtube.watch_url(VID), True, True))
        vc = MagicMock()
        with patch("musicbot.bot.youtube.open_stream", return_value=helper), \
             patch("musicbot.bot.PipedAudio", side_effect=RuntimeError("ffmpeg missing")):
            async with player.lock:
                player.start_next(vc)
        helper.kill.assert_called()
        self.assertIsNone(player.queue.current)

    def test_piped_audio_decodes_and_stops_helper(self):
        # Local stand-in for yt-dlp: ffmpeg generating 2s of tone to stdout.
        helper = subprocess.Popen(
            ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=2", "-f", "ogg", "-"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
        audio = PipedAudio(helper, before_options="-protocol_whitelist pipe,fd", options="-vn -sn -dn")
        try:
            self.assertEqual(len(audio.read()), 3840)
        finally:
            audio.cleanup()
        self.assertIsNotNone(helper.poll())


@unittest.skipUnless(os.environ.get("YOUTUBE_LIVE_TEST"), "set YOUTUBE_LIVE_TEST=1 to hit YouTube")
class LiveTests(unittest.TestCase):
    def test_real_search_and_stream(self):
        track = youtube.resolve("rick astley never gonna give you up")
        audio = PipedAudio(youtube.open_stream(track), before_options="-protocol_whitelist pipe,fd", options="-vn -sn -dn")
        try:
            self.assertEqual(len(audio.read()), 3840)
        finally:
            audio.cleanup()


if __name__ == "__main__":
    unittest.main()


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_play_routes_links_to_youtube(self):
        from pathlib import Path
        from musicbot.bot import MusicBot, MusicCommands
        group = MusicCommands(MusicBot(123, Path("music"), Path("streams.json"), 180))
        interaction = MagicMock()
        interaction.response.defer = unittest.mock.AsyncMock()
        with patch.object(MusicCommands, "play_youtube", new=unittest.mock.AsyncMock()) as yt:
            await group.play.callback(group, interaction, f"https://youtu.be/{VID}?si=x")
        yt.assert_awaited_once()


class BareIdTests(unittest.TestCase):
    def test_bare_id_forms(self):
        from musicbot.youtube import bare_id
        self.assertEqual(bare_id("3sUGkclhvV8"), "3sUGkclhvV8")
        self.assertEqual(bare_id(" 3sUGkclhvV8.webm "), "3sUGkclhvV8")
        self.assertEqual(bare_id("everlasting.m4a"), "everlasting")
        self.assertIsNone(bare_id("everlasting"))  # plain word, no digit: stays a search
        self.assertIsNone(bare_id("3sUGkclhvV8.exe"))
        self.assertIsNone(bare_id("never gonna give"))
