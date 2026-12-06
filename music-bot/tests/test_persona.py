import os
import unittest
from unittest.mock import patch

from musicbot import persona


class PersonaTests(unittest.TestCase):
    def test_favourite_gets_kind_lines(self):
        with patch.dict(os.environ, {"FAVORITE_USER_ID": "42"}):
            for _ in range(30):
                self.assertIn(persona.line("playing", 42), persona.FAVOURITE["playing"])
                self.assertIn(persona.line("playing", 7), persona.LINES["playing"])

    def test_no_favourite_configured(self):
        with patch.dict(os.environ, {"FAVORITE_USER_ID": ""}):
            self.assertIn(persona.line("queued", 42), persona.LINES["queued"])

    def test_flavour_keeps_functional_text(self):
        out = persona.flavour("queued", 1, "➕ **Queued** (#2): Song")
        self.assertTrue(out.startswith("➕ **Queued** (#2): Song\n-# *"))
        self.assertEqual(persona.flavour("unknown-kind", 1, "x"), "x")
        self.assertTrue(persona.flavour("error", 1, "Queue is full.").startswith("⚠️ Queue is full."))

    def test_kind_of(self):
        self.assertEqual(persona.kind_of("▶️ **Now playing:** x\n-# ➕ 3 more queued"), "playing")
        self.assertEqual(persona.kind_of("📻 **lofi radio** is on\n➕ **Queued** (#4): x"), "queued")
        self.assertEqual(persona.kind_of("Queue is full."), "error")

    def test_every_action_has_lines(self):
        for kind in ("playing", "queued", "skip", "stop", "leave", "pause", "resume", "shuffle", "error"):
            self.assertTrue(persona.LINES[kind] and persona.FAVOURITE[kind], kind)
