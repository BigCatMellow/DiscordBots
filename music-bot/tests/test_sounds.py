import unittest
from unittest.mock import Mock
from musicbot.sounds import Mixer,Library,FRAME
from pathlib import Path
import tempfile

class SoundTests(unittest.TestCase):
    def test_mix_and_restore(self):
        music=Mock()
        raw=b"\x10\x00"*(FRAME//2)
        music.read.side_effect=[raw,raw,raw,b""]
        mix=Mixer(music)
        self.assertTrue(mix.add(raw))
        self.assertFalse(mix.add(raw))
        self.assertEqual(len(mix.read()),FRAME)
        self.assertEqual(mix.read(),raw)
        self.assertEqual(mix.read(),raw)
        self.assertEqual(mix.read(),b"")
        mix.cleanup()
        music.cleanup.assert_called_once()
        self.assertFalse(mix.add(raw))
    def test_builtin_and_traversal(self):
        with tempfile.TemporaryDirectory() as d:
            lib=Library(Path(d))
            self.assertIn("fanfare",lib.names())
            self.assertGreater(len(lib.load("fanfare")),FRAME)
            with self.assertRaises(ValueError):
                lib.load("../secret")

    def test_eof_rejects_effect_and_clipping_is_bounded(self):
        import audioop
        music=Mock()
        raw=b'\xff\x7f'*(FRAME//2)
        music.read.side_effect=[raw,b'']
        mix=Mixer(music)
        self.assertTrue(mix.add(raw))
        mixed=mix.read()
        self.assertLess(audioop.max(mixed,2),32767)
        self.assertEqual(mix.read(),b'')
        self.assertFalse(mix.add(raw))

    def test_wav_validation(self):
        import wave
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            for name,rate,channels,frames in [('valid',48000,2,960),('rate',44100,2,960),('mono',48000,1,960),('long',48000,2,48000*9)]:
                with wave.open(str(root/(name+'.wav')),'wb') as wav:
                    wav.setnchannels(channels)
                    wav.setsampwidth(2)
                    wav.setframerate(rate)
                    wav.writeframes(b'\x00'*(frames*channels*2))
            (root/'link.wav').symlink_to(root/'valid.wav')
            lib=Library(root)
            self.assertEqual(len(lib.load('valid')),3840)
            for name in ('rate','mono','long','link'):
                with self.assertRaises(ValueError):
                    lib.load(name)


class SoundIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import discord
        from unittest.mock import MagicMock
        from musicbot.bot import MusicBot
        self.tmp=tempfile.TemporaryDirectory()
        root=Path(self.tmp.name)
        self.bot=MusicBot(1,root,root/'streams.json',180,cache_dir=root/'cache',state_file=root/'state.json')
        self.channel=MagicMock(spec=discord.VoiceChannel)
        self.vc=MagicMock(spec=discord.VoiceClient)
        self.vc.channel=self.channel
        self.vc.is_connected.return_value=True
        self.vc.is_playing.return_value=False
        self.vc.is_paused.return_value=False
        self.member=Mock(id=2,bot=False)
        self.member.guild=Mock(id=1,voice_client=self.vc)
        self.member.voice.channel=self.channel
        self.channel.members=[self.member]

    async def asyncTearDown(self):
        await self.bot.close()
        self.tmp.cleanup()

    async def test_overlay_preserves_track_and_volume_then_restores(self):
        import audioop
        from musicbot.catalog import Track
        raw=b'\x10\x00'*(FRAME//2)
        music=Mock()
        music.read.side_effect=[raw,raw]
        self.vc.source=Mixer(music)
        self.vc.is_playing.return_value=True
        song=Track('Song','song')
        self.bot.player.queue.current=song
        await self.bot.sound_commands.trigger(self.member,self.member.guild,'fanfare')
        self.assertIs(self.bot.player.queue.current,song)
        self.vc.play.assert_not_called()
        await self.bot.music_commands.apply_control(self.member,self.member.guild,'volume',30)
        self.assertEqual(music.volume,.3)
        self.vc.source.effect.data=raw
        self.assertEqual(self.vc.source.read(),audioop.add(audioop.mul(raw,2,.45),raw,2))
        self.assertEqual(self.vc.source.read(),raw)

    async def test_paused_and_overlapping_effects_refused(self):
        self.vc.is_paused.return_value=True
        with self.assertRaises(ValueError):
            await self.bot.sound_commands.trigger(self.member,self.member.guild,'fanfare')
        self.vc.play.assert_not_called()
        self.vc.is_paused.return_value=False
        self.vc.is_playing.return_value=True
        self.vc.source=Mixer(Mock())
        self.vc.source.add(b'\0'*FRAME)
        with self.assertRaises(ValueError):
            await self.bot.sound_commands.trigger(self.member,self.member.guild,'fanfare')

    async def test_events_opt_in_cooldown_empty_and_channel_change(self):
        commands=self.bot.sound_commands
        await commands.event(self.member,self.vc,'join',self.channel)
        self.vc.play.assert_not_called()
        self.bot.social.sound(1,2,'join','fanfare')
        self.member.voice.channel=None
        await commands.event(self.member,self.vc,'join',self.channel)
        self.vc.play.assert_not_called()
        self.member.voice.channel=self.channel
        self.channel.members=[]
        await commands.event(self.member,self.vc,'join',self.channel)
        self.vc.play.assert_not_called()
        self.channel.members=[self.member]
        await commands.event(self.member,self.vc,'join',self.channel)
        await commands.event(self.member,self.vc,'join',self.channel)
        self.vc.play.assert_called_once()
        self.channel.connect.assert_not_called()

    async def test_previous_during_standalone_effect_starts_music(self):
        from unittest.mock import patch
        from musicbot.catalog import Track
        from musicbot.sounds import Clip
        p=self.bot.player
        song=Track('Previous','previous')
        p.played.append(song)
        self.vc.source=Clip(b'\0'*FRAME)
        self.vc.is_playing.return_value=True
        with patch.object(p,'start_next') as start:
            p.previous(self.vc)
        start.assert_called_once_with(self.vc)
        self.assertEqual(list(p.queue.pending),[song])

    async def test_manual_connect_rechecks_listener_before_playing(self):
        from unittest.mock import AsyncMock
        self.member.guild.voice_client=None
        async def connect(**kwargs):
            self.member.voice=None
            return self.vc
        self.channel.connect=AsyncMock(side_effect=connect)
        with self.assertRaises(ValueError):
            await self.bot.sound_commands.trigger(self.member,self.member.guild,'fanfare')
        self.vc.play.assert_not_called()
