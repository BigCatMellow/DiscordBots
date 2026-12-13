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

    def test_backup_restores_records_and_preserves_first_snapshot(self):
        import os
        import shutil
        import time
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            store=Store(root/'data'/'clubhouse.sqlite3')
            number=store.save(1,2,'note','Remember this')
            store.sound(1,2,'join','fanfare')
            store.backup(root/'backups')
            snapshot=root/'backups'/time.strftime('%Y-%m-%d')/'clubhouse.sqlite3'
            self.assertEqual(os.stat(store.path).st_mode & 0o777,0o600)
            self.assertEqual(os.stat(snapshot).st_mode & 0o777,0o600)
            store.remove(1,2,number)
            store.backup(root/'backups')
            shutil.copy2(snapshot,store.path)
            restored=Store(store.path)
            self.assertEqual(restored.recall(1,'note'),[(number,'Remember this',None)])
            self.assertEqual(restored.sound(1,2,'join'),'fanfare')

    def test_record_deletion_owner_and_guild_boundaries(self):
        with tempfile.TemporaryDirectory() as d:
            store=Store(Path(d)/'club.sqlite3')
            number=store.save(1,2,'quote','Deliberately saved')
            self.assertFalse(store.remove(1,3,number))
            self.assertFalse(store.remove(2,2,number))
            self.assertTrue(store.remove(1,2,number))
            self.assertEqual(store.recall(1,'quote'),[])
