import tempfile
import unittest
from pathlib import Path
from musicbot.clubhouse import Store,roll

class ClubhouseTests(unittest.TestCase):
    def test_roll(self):
        self.assertEqual(roll("2d6+3",lambda n:n-1),([6,6],15))
        for bad in ("0d6","51d6","d1","d10001","d6+10001","print(1)"):
            with self.assertRaises(ValueError):
                roll(bad)
    def test_records(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"club.sqlite3"
            s=Store(path)
            s.dice(1,2,"d20")
            self.assertEqual(Store(path).stats(1,2)[0][0],1)
            self.assertEqual(s.stats(2,2)[0][0],0)
            self.assertEqual(s.count(1,"Wins",3),3)
            self.assertEqual(s.count(1,"wins",-1),2)
            n=s.save(1,2,"prediction","test")
            self.assertFalse(s.resolve(1,3,n,"wrong"))
            self.assertTrue(s.resolve(1,2,n,"right"))
            self.assertFalse(s.resolve(1,2,n,"again"))
            self.assertEqual(s.recall(2,"prediction"),[])
            s.sound(1,2,"join","fanfare")
            self.assertEqual(Store(path).sound(1,2,"join"),"fanfare")
            s.forget(1,2)
            self.assertEqual(s.stats(1,2)[0][0],0)
            self.assertEqual(s.recall(1,"prediction"),[])
            self.assertIsNone(s.sound(1,2,"join"))
            self.assertEqual(s.counters(1),[("wins",2)])
