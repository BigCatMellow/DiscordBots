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


def req(name, who):
    return Track(name, name, requester_id=who)


class FairQueueTests(unittest.TestCase):
    def test_round_robin(self):
        p = Playlist()
        for n in ("a1", "a2", "a3"):
            p.enqueue_fair(req(n, 1))
        self.assertEqual(p.enqueue_fair(req("b1", 2)), 2)
        p.enqueue_fair(req("b2", 2))
        p.enqueue_fair(req("c1", 3))
        self.assertEqual(titles(p), ["a1", "b1", "c1", "a2", "b2", "a3"])

    def test_requests_go_before_radio_filler(self):
        p = Playlist()
        for n in ("r1", "r2", "r3"):
            p.enqueue_fair(Track(n, n))  # radio/autoplay: no requester
        p.enqueue_fair(req("a1", 1))
        p.enqueue_fair(req("a2", 1))
        p.enqueue_fair(req("b1", 2))
        p.enqueue_fair(Track("r4", "r4"))
        self.assertEqual(titles(p), ["a1", "b1", "a2", "r1", "r2", "r3", "r4"])

    def test_full(self):
        p = Playlist(capacity=1)
        p.enqueue_fair(req("a", 1))
        with self.assertRaises(ValueError):
            p.enqueue_fair(req("b", 2))
