import unittest
from musicbot.catalog import Track
from musicbot.queue import Playlist


def q(*names):
    p = Playlist()
    for n in names:
        p.enqueue(Track(n, n))
    return p


def titles(p):
    return [t.title for t in p.pending]


class QueueEditTests(unittest.TestCase):
    def test_remove(self):
        p = q("a", "b", "c")
        self.assertEqual(p.remove(2).title, "b")
        self.assertEqual(titles(p), ["a", "c"])

    def test_move(self):
        p = q("a", "b", "c", "d")
        p.move(4, 1)
        self.assertEqual(titles(p), ["d", "a", "b", "c"])
        p.move(1, 3)
        self.assertEqual(titles(p), ["a", "b", "d", "c"])

    def test_drop_before(self):
        p = q("a", "b", "c")
        self.assertEqual(p.drop_before(3).title, "c")
        self.assertEqual(titles(p), ["c"])

    def test_bad_positions(self):
        p = q("a")
        for bad in (0, 2, -1):
            with self.assertRaises(ValueError):
                p.remove(bad)
        with self.assertRaises(ValueError):
            Playlist().move(1, 1)
