import shutil
import tempfile
from pathlib import Path
import wave
import unittest
import discord

from musicbot.bot import MusicBot, MusicCommands

class AudioTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg missing")
    def test_ffmpeg_pcm(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tone.wav"
            with wave.open(str(path), "wb") as w:
                w.setnchannels(2)
                w.setsampwidth(2)
                w.setframerate(48000)
                w.writeframes(b"\x00" * 38400)
            source = discord.FFmpegPCMAudio(str(path), before_options="-nostdin -protocol_whitelist file,pipe", options="-vn -sn -dn")
            try:
                self.assertEqual(len(source.read()), 3840)
            finally:
                source.cleanup()

    def test_command_registration(self):
        bot = MusicBot(123, Path("music"), Path("streams.json"), 180)
        group = MusicCommands(bot)
        self.assertEqual({c.name for c in group.commands}, {"search", "play", "queue", "pause", "resume", "skip", "stop", "leave", "shuffle", "volume", "repeat", "rescan", "youtube",
            "remove", "move", "jump", "autoplay", "save", "load", "playlists", "delete-playlist", "lyrics", "setup", "radio"})
        self.assertLessEqual(len(group.commands), 25)
