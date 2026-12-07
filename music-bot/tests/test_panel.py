import unittest
from unittest.mock import Mock
from musicbot.panel import Panel,revision
from musicbot.queue import Playlist
from musicbot.catalog import Track
from aiohttp.test_utils import AioHTTPTestCase

class PanelTests(unittest.TestCase):
    def test_revision_changes(self):
        q=Playlist()
        q.enqueue(Track("A","a"))
        q.enqueue(Track("B","b"))
        old=revision(q)
        q.move(1,2)
        self.assertNotEqual(old,revision(q))
    def test_reissue_revokes(self):
        p=Panel(Mock())
        old=p.issue(1)
        new=p.issue(1)
        self.assertNotIn(old,p.tokens)
        self.assertIn(new,p.tokens)

class GuardTests(AioHTTPTestCase):
    async def get_application(self):
        self.panel=Panel(Mock())
        return self.panel.app()
    async def test_invalid_host_and_unauthenticated(self):
        r=await self.client.get("/api/state",headers={"Host":"evil.example"})
        self.assertEqual(r.status,403)
        r=await self.client.get("/api/state",headers={"Host":f"127.0.0.1:{self.panel.port}"})
        self.assertEqual(r.status,401)
        r=await self.client.get("/",headers={"Host":f"127.0.0.1:{self.panel.port}","Origin":"http://evil.example"})
        self.assertEqual(r.status,403)
