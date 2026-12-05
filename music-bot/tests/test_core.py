import json
from pathlib import Path
import tempfile
import unittest

from musicbot.catalog import Track, load_catalog, local_path, search
from musicbot.queue import Playlist

class CatalogTests(unittest.TestCase):
    def test_catalog_and_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "music"
            root.mkdir()
            (root / "First song.mp3").touch()
            (root / "ignore.txt").touch()
            outside = base / "outside.mp3"
            outside.touch()
            (root / "escape.mp3").symlink_to(outside)
            streams = base / "streams.json"
            streams.write_text(json.dumps({"Radio": "https://example.org/audio"}))
            tracks = load_catalog(root, streams)
            self.assertEqual(len(tracks), 2)
            self.assertEqual(search(tracks, "FIRST song")[0].title, "First song")
            self.assertTrue(search(tracks, "radio")[0].remote)
            self.assertEqual(search(tracks, " "), [])
            with self.assertRaises(ValueError):
                local_path(root, str(outside))
            streams.write_text(json.dumps({"Bad": "file:///etc/passwd"}))
            with self.assertRaises(ValueError):
                load_catalog(root, streams)

    def test_exact_preferred(self):
        a, b = Track("Song", "a"), Track("Song live", "b")
        self.assertEqual(search([a, b], "song"), [a])
        self.assertEqual(search([a, b], "live song"), [b])

class QueueTests(unittest.TestCase):
    def setUp(self):
        self.a, self.b = Track("A", "a"), Track("B", "b")
        self.q = Playlist(2)

    def test_order_and_limit(self):
        self.q.enqueue(self.a)
        self.q.enqueue(self.b)
        with self.assertRaises(ValueError):
            self.q.enqueue(self.a)
        self.assertEqual(self.q.advance(), self.a)
        self.assertEqual(self.q.advance(True), self.b)
        self.assertIsNone(self.q.advance(True))

    def test_repeat_and_skip(self):
        self.q.enqueue(self.a)
        self.q.enqueue(self.b)
        self.q.repeat = "track"
        self.assertEqual(self.q.advance(), self.a)
        self.assertEqual(self.q.advance(True), self.a)
        self.assertEqual(self.q.advance(False), self.b)
        self.q.repeat = "queue"
        self.assertEqual(self.q.advance(True), self.b)
        self.q.clear()
        self.assertIsNone(self.q.advance())
        self.assertEqual(self.q.repeat, "off")

    def test_shuffle_preserves_tracks(self):
        self.q.enqueue(self.a)
        self.q.enqueue(self.b)
        self.q.shuffle()
        self.assertCountEqual(self.q.pending, [self.a, self.b])

    def test_repeat_full_queue_preserves_current(self):
        self.q.enqueue(self.a)
        self.q.advance()
        self.q.enqueue(self.b)
        self.q.enqueue(self.b)
        self.q.repeat = "queue"
        self.assertEqual(self.q.advance(True), self.b)
        self.assertEqual(list(self.q.pending), [self.b, self.a])
