import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, MagicMock

import discord
from aiohttp.test_utils import AioHTTPTestCase
from musicbot.bot import MusicBot
from musicbot.panel import Panel, revision
from musicbot.queue import Playlist
from musicbot.catalog import Track


class PanelTests(unittest.TestCase):
    def test_revision_tracks_duplicate_entries_and_aba_changes(self):
        q = Playlist()
        song = Track("A", "a")
        q.enqueue(song)
        q.enqueue(song)
        old = revision(q)
        q.move(1, 2)
        self.assertNotEqual(old, revision(q))
        old = revision(q)
        q.remove(1)
        q.enqueue(song)
        self.assertNotEqual(old, revision(q))

    def test_reissue_revokes(self):
        p = Panel(Mock())
        old = p.issue(1)
        new = p.issue(1)
        self.assertNotIn(old, p.tokens)
        self.assertIn(new, p.tokens)


class GuardTests(AioHTTPTestCase):
    async def get_application(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.bot = MusicBot(1, root, root / 'streams.json', 180,
                            cache_dir=root / 'cache', state_file=root / 'state.json')
        self.panel = self.bot.panel
        self.channel = MagicMock(spec=discord.VoiceChannel)
        self.vc = MagicMock(spec=discord.VoiceClient)
        self.vc.channel = self.channel
        self.vc.is_connected.return_value = True
        self.vc.is_paused.return_value = False
        self.member = Mock(id=7, bot=False, display_name='Pat')
        self.member.voice.channel = self.channel
        self.guild = Mock(voice_client=self.vc)
        self.guild.get_member.side_effect = lambda uid: self.member if uid == 7 else None
        self.bot.get_guild = Mock(return_value=self.guild)
        self.token = self.panel.issue(7)
        self.headers = {'Host': f'127.0.0.1:{self.panel.port}',
                        'Authorization': f'Bearer {self.token}'}
        return self.panel.app()

    async def tearDownAsync(self):
        await super().tearDownAsync()
        await self.bot.close()
        self.tmp.cleanup()

    async def state(self):
        response = await self.client.get('/api/state', headers=self.headers)
        self.assertEqual(response.status, 200)
        return await response.json()

    async def action(self, **data):
        return await self.client.post('/api/action', headers=self.headers, json=data)

    async def test_invalid_host_origin_and_unauthenticated(self):
        r = await self.client.get('/api/state', headers={'Host': 'evil.example'})
        self.assertEqual(r.status, 403)
        r = await self.client.get('/api/state', headers={'Host': self.headers['Host']})
        self.assertEqual(r.status, 401)
        self.assertEqual(r.headers['Cache-Control'], 'no-store')
        for path in ('/', '/api/state'):
            r = await self.client.get(path, headers=self.headers | {'Origin': 'http://evil.example'})
            self.assertEqual(r.status, 403)

    async def test_expired_removed_and_moved_member_denied(self):
        self.member.voice.channel = MagicMock(spec=discord.VoiceChannel)
        r = await self.action(action='stop')
        self.assertEqual(r.status, 403)
        self.member.voice.channel = self.channel
        self.guild.get_member.side_effect = lambda uid: None
        r = await self.action(action='stop')
        self.assertEqual(r.status, 403)
        self.panel.tokens[self.token] = (7, time.monotonic() - 1)
        r = await self.action(action='stop')
        self.assertEqual(r.status, 401)
        self.vc.stop.assert_not_called()

    async def test_two_clients_sync_stale_edits_and_reconnect(self):
        q = self.bot.player.queue
        q.enqueue(Track('A', 'a'))
        q.enqueue(Track('B', 'b'))
        first = await self.state()
        second = await self.state()
        r = await self.action(action='move', position=1, target=2, revision=first['revision'])
        self.assertEqual(r.status, 200)
        r = await self.action(action='remove', position=1, revision=second['revision'])
        self.assertEqual(r.status, 400)
        recovered = await self.state()
        self.assertEqual([t['title'] for t in recovered['queue']], ['B', 'A'])
        self.assertNotEqual(recovered['revision'], first['revision'])
        r = await self.action(action='remove', position=1, revision=recovered['revision'])
        self.assertEqual(r.status, 200)
        self.assertEqual([t.title for t in q.pending], ['A'])

    async def test_logout_revokes_even_after_leaving_voice(self):
        self.member.voice = None
        r = await self.client.post('/api/logout', headers=self.headers, json={})
        self.assertEqual(r.status, 200)
        r = await self.client.get('/api/state', headers=self.headers)
        self.assertEqual(r.status, 401)

    async def test_bad_controls_and_body_leave_state_intact(self):
        for value in (True, -1, 101, 'loud', None):
            r = await self.action(action='volume', value=value)
            self.assertEqual(r.status, 400)
        r = await self.action(action='repeat', value='forever')
        self.assertEqual(r.status, 400)
        r = await self.client.post('/api/action', headers=self.headers, json=[])
        self.assertEqual(r.status, 400)
        r = await self.client.post('/api/action', headers=self.headers, data='bad')
        self.assertEqual(r.status, 415)
        self.assertEqual(self.bot.player.volume, .6)
        self.assertEqual(self.bot.player.queue.repeat, 'off')

    async def test_rate_limit_and_busy(self):
        self.panel.busy.add(7)
        r = await self.action(action='stop')
        self.assertEqual(r.status, 429)
        self.panel.busy.clear()
        for _ in range(119):
            await self.state()
        r = await self.client.get('/api/state', headers=self.headers)
        self.assertEqual(r.status, 429)

    async def test_permission_rechecked_after_waiting_for_lock(self):
        await self.bot.player.lock.acquire()
        operation = asyncio.create_task(self.panel.execute({'action': 'stop'}, self.member, self.guild))
        await asyncio.sleep(0)
        self.member.voice = None
        self.bot.player.lock.release()
        with self.assertRaises(ValueError):
            await operation
        self.vc.stop.assert_not_called()
