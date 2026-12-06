import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from musicbot import bot as botmod
from musicbot.bot import INSTRUCTIONS, MusicBot, MusicCommands
from musicbot.catalog import Track


def make_bot(tmp):
    tmp = Path(tmp)
    return MusicBot(1, tmp, tmp / "s.json", 180, cache_dir=tmp / "c", state_file=tmp / "state.json")


def message(channel_id=50, guild_id=1, content="some song", is_bot=False):
    m = MagicMock()
    m.channel.id = channel_id
    m.channel.send = AsyncMock()
    m.guild.id = guild_id
    m.author.bot = is_bot
    m.author.display_name = "Pat"
    m.content = content
    m.delete = AsyncMock()
    return m


class RequestChannelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bot = make_bot(self.tmp.name)
        self.bot.request_channel_id = 50

    async def asyncTearDown(self):
        await self.bot.close()
        self.tmp.cleanup()

    async def test_message_becomes_request_and_is_deleted(self):
        m = message()
        with patch.object(MusicCommands, "request", new=AsyncMock(return_value="Queued: X")) as req:
            await self.bot.on_message(m)
        req.assert_awaited_once()
        self.assertEqual(req.await_args[0][2], "some song")
        m.delete.assert_awaited_once()
        self.assertIn("Queued: X", m.channel.send.await_args[0][0])

    async def test_ignored_messages(self):
        for m in (message(channel_id=99), message(is_bot=True), message(guild_id=2)):
            with patch.object(MusicCommands, "request", new=AsyncMock()) as req:
                await self.bot.on_message(m)
            req.assert_not_awaited()
            m.delete.assert_not_awaited()

    async def test_errors_are_reported(self):
        m = message()
        with patch.object(MusicCommands, "request", new=AsyncMock(side_effect=ValueError("Join a regular voice channel first."))):
            await self.bot.on_message(m)
        self.assertIn("Join a regular voice channel", m.channel.send.await_args[0][0])

    async def test_request_routing(self):
        cmds = self.bot.music_commands
        local = Track("My Song", "/x.mp3")
        self.bot.catalog = [local]
        yt = [Track("YT", "https://www.youtube.com/watch?v=dQw4w9WgXcQ", True, True)]
        with patch.object(MusicCommands, "voice_of"), \
             patch.object(MusicCommands, "add_tracks", new=AsyncMock(return_value="ok")) as add, \
             patch.object(MusicCommands, "lookup_youtube", new=AsyncMock(return_value=yt)) as look:
            await cmds.request(None, None, "my song")
            self.assertEqual(add.await_args[0][3], [local])
            look.assert_not_awaited()
            await cmds.request(None, None, "something else")
            self.assertEqual(add.await_args[0][3], yt)
            await cmds.request(None, None, "https://youtu.be/dQw4w9WgXcQ")
            self.assertEqual(look.await_count, 2)

    async def test_request_channel_persists(self):
        self.bot.player.changed()
        bot2 = make_bot(self.tmp.name)
        bot2.restore_state()
        self.assertEqual(bot2.request_channel_id, 50)
        await bot2.close()

    def test_instructions_fit_in_message(self):
        self.assertLess(len(INSTRUCTIONS), 2000)

    async def test_intents(self):
        self.assertTrue(self.bot.intents.message_content)
        other = MusicBot(1, Path("m"), Path("s"), 180, message_content=False)
        self.assertFalse(other.intents.message_content)
        await other.close()


if __name__ == "__main__":
    unittest.main()


class AnnounceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bot = make_bot(self.tmp.name)
        self.bot.request_channel_id = 50
        self.channel = MagicMock(spec=discord.TextChannel)
        self.channel.id = 50
        self.sent = MagicMock()
        self.sent.id = 900
        self.sent.channel.id = 50
        self.sent.edit = AsyncMock(return_value=self.sent)
        self.sent.delete = AsyncMock()
        self.channel.send = AsyncMock(return_value=self.sent)
        self.bot.get_channel = MagicMock(return_value=self.channel)

    async def asyncTearDown(self):
        await self.bot.close()
        self.tmp.cleanup()

    async def test_silent_then_edit_in_place(self):
        await self.bot._announce(Track("A", "/a"))
        self.assertTrue(self.channel.send.await_args.kwargs["silent"])
        self.channel.last_message_id = 900  # still newest
        await self.bot._announce(Track("B", "/b"))
        self.assertEqual(self.channel.send.await_count, 1)
        self.assertIn("B", self.sent.edit.await_args.kwargs["content"])

    async def test_reposts_when_buried(self):
        await self.bot._announce(Track("A", "/a"))
        self.channel.last_message_id = 901  # someone posted after it
        await self.bot._announce(Track("B", "/b"))
        self.sent.delete.assert_awaited_once()
        self.assertEqual(self.channel.send.await_count, 2)


class RadioRequestTests(unittest.IsolatedAsyncioTestCase):
    async def test_radio_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            bot = make_bot(tmp)
            with patch.object(MusicCommands, "voice_of"), \
                 patch.object(MusicCommands, "start_radio", new=AsyncMock(return_value="ok")) as radio:
                await bot.music_commands.request(None, None, "Radio: 90s hip hop")
            self.assertEqual(radio.await_args[0][3], " 90s hip hop")
            await bot.close()


class TidyTests(unittest.IsolatedAsyncioTestCase):
    async def test_tidy_keeps_pins_now_playing_and_newest(self):
        with tempfile.TemporaryDirectory() as tmp:
            bot = make_bot(tmp)
            bot.request_channel_id = 50
            channel = MagicMock(spec=discord.TextChannel)
            channel.last_message_id = 3
            channel.purge = AsyncMock(return_value=[object(), object()])
            bot.get_channel = MagicMock(return_value=channel)
            bot.now_message = MagicMock(id=2)
            self.assertEqual(await bot.tidy_request_channel(), 2)
            check = channel.purge.await_args.kwargs["check"]
            msg = lambda i, pinned=False: MagicMock(id=i, pinned=pinned)
            self.assertTrue(check(msg(1)))             # old bot/radio message
            self.assertFalse(check(msg(2)))            # current now-playing
            self.assertFalse(check(msg(3)))            # newest message
            self.assertFalse(check(msg(4, pinned=True)))  # pinned instructions
            before = channel.purge.await_args.kwargs["before"]
            import datetime
            self.assertAlmostEqual((discord.utils.utcnow() - before).total_seconds(), 1800, delta=5)
            bot.request_channel_id = None
            self.assertEqual(await bot.tidy_request_channel(), 0)
            await bot.close()
