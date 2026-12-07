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
