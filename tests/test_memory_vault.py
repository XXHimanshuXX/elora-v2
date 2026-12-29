"""Tests for Memory Vault note CRUD and BM25 search."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from elora.memory import delete_note, list_notes, save_note, search_vault


class MemoryVaultTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.mem = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_save_list_search_delete_note(self) -> None:
        saved = save_note(self.mem, "pc-audio", "Bluetooth headset Noise Buds X2 is the working microphone.")
        self.assertEqual(saved["slug"], "pc-audio")
        notes = list_notes(self.mem)
        self.assertEqual(len(notes), 1)
        self.assertIn("Noise Buds X2", notes[0]["content"])

        save_note(self.mem, "routing", "apinex deepseek flash is primary for coding lane.")
        hits = search_vault(self.mem, "bluetooth microphone")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["id"], "pc-audio")
        self.assertGreater(hits[0]["score"], 0)

        self.assertTrue(delete_note(self.mem, "pc-audio"))
        self.assertFalse(delete_note(self.mem, "pc-audio"))
        self.assertEqual(len(list_notes(self.mem)), 1)

    def test_search_includes_lessons(self) -> None:
        (self.mem / "lessons.json").write_text(
            json.dumps({
                "version": 1,
                "lessons": {
                    "path-policy": {
                        "common_error": "outside allowed roots",
                        "fix": "use allowed workspace paths",
                        "updated_ts": 100,
                    }
                },
            }),
            encoding="utf-8",
        )
        hits = search_vault(self.mem, "allowed roots")
        self.assertTrue(any(h["kind"] == "lesson" and h["id"] == "path-policy" for h in hits))

    def test_rejects_empty_or_invalid_note(self) -> None:
        with self.assertRaises(ValueError):
            save_note(self.mem, "ok", "   ")
        with self.assertRaises(ValueError):
            save_note(self.mem, "///", "hello")


if __name__ == "__main__":
    unittest.main()
