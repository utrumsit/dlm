"""Run with python -m unittest discover -s tests."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dlm.obsidian import (
    NotesError,
    export_highlights,
    export_legacy_markdown,
    note_filename,
    notes_dir,
    require_vault,
)
from dlm.readers.base import Highlight
from dlm import doctor, sync_state


def highlight(uuid, text, note=None, page=None):
    return Highlight(uuid=uuid, text=text, note=note, page=page)


class ObsidianNotesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.vault = Path(self.temp.name) / "vault"
        (self.vault / ".obsidian").mkdir(parents=True)
        self.state = Path(self.temp.name) / "notes_sync.json"
        self.entry = {
            "id": "500506",
            "title": "The Palindrome",
            "author": "Tivadar Danka",
            "ddc": "510",
            "subjects": ["Science", "Mathematics"],
            "file_path": "500_Science/510_Mathematics/Danka-The-Palindrome.pdf",
        }
        self.patcher = patch.object(sync_state, "SYNC_STATE_PATH", self.state)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def export(self, highlights):
        return export_highlights(
            self.entry, highlights, vault=self.vault, subdir="Highlights"
        )

    def note_path(self):
        return self.vault / "Highlights" / "The Palindrome - Tivadar Danka.md"

    def test_filename_strips_path_characters(self):
        self.assertEqual(
            note_filename('A/B: "C"', "Danka"),
            "A B C - Danka.md",
        )

    def test_first_export_writes_frontmatter_and_quote(self):
        result = self.export([highlight("a", "A quote.", note="mine", page=12)])
        self.assertEqual(result.written, 1)
        text = self.note_path().read_text()
        self.assertIn('dlm_id: "500506"', text)
        self.assertIn("> A quote.", text)
        self.assertIn("**Note:** mine", text)
        self.assertIn("(page 12)", text)
        self.assertIn("**DDC:** 510", text)

    def test_second_export_does_not_repeat_a_highlight(self):
        self.export([highlight("a", "A quote.")])
        before = self.note_path().read_text()
        result = self.export([highlight("a", "A quote.")])
        self.assertEqual(result.written, 0)
        self.assertEqual(self.note_path().read_text(), before)

    def test_hand_edit_survives_and_new_highlight_is_appended(self):
        self.export([highlight("a", "First.")])
        path = self.note_path()
        path.write_text(path.read_text() + "\nA sentence I typed.\n")
        result = self.export([highlight("a", "First."), highlight("b", "Second.")])
        text = path.read_text()
        self.assertEqual(result.written, 1)
        self.assertEqual(text.count("> First."), 1)
        self.assertIn("A sentence I typed.", text)
        self.assertIn("> Second.", text)
        self.assertGreater(text.index("A sentence I typed."), text.index("> First."))
        self.assertGreater(text.index("> Second."), text.index("A sentence I typed."))

    def test_existing_joplin_note_is_not_overwritten(self):
        folder = self.vault / "Highlights"
        folder.mkdir()
        occupied = folder / "The Palindrome - Tivadar Danka.md"
        occupied.write_text("---\njoplin_id: abc\n---\n\n# Imported\n")
        result = self.export([highlight("a", "Fresh.")])
        self.assertEqual(occupied.read_text(), "---\njoplin_id: abc\n---\n\n# Imported\n")
        self.assertTrue(result.path.name.endswith("(2).md"))
        self.assertIn('dlm_id: "500506"', result.path.read_text())

    def test_subdir_cannot_escape_the_vault(self):
        with self.assertRaises(NotesError):
            notes_dir(self.vault.resolve(), "../outside")

    def test_directory_without_obsidian_marker_is_rejected(self):
        plain = Path(self.temp.name) / "plain"
        plain.mkdir()
        with self.assertRaises(NotesError):
            require_vault(plain)

    def test_legacy_blob_is_written_once(self):
        first = export_legacy_markdown(
            self.entry, "# Notes\n\n> Old highlight\n", vault=self.vault, subdir="Highlights"
        )
        self.assertEqual(first.written, 1)
        first.path.write_text(first.path.read_text() + "Hand edit.\n")
        second = export_legacy_markdown(
            self.entry, "# Notes\n\n> Old highlight\n", vault=self.vault, subdir="Highlights"
        )
        self.assertEqual(second.written, 0)
        self.assertIn("Hand edit.", second.path.read_text())
        self.assertEqual(second.path.read_text().count("> Old highlight"), 1)

    def test_legacy_joplin_ids_do_not_count_as_obsidian(self):
        self.state.write_text(json.dumps({"500506": ["a"]}))
        result = self.export([highlight("a", "Already in Joplin.")])
        self.assertEqual(result.written, 1)
        saved = json.loads(self.state.read_text())
        self.assertEqual(saved["500506"]["joplin"], ["a"])
        self.assertEqual(saved["500506"]["obsidian"], ["a"])


class ObsidianDoctorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def report(self):
        with patch.object(doctor, "check") as recorded:
            doctor._check_notes()
        return recorded.call_args_list

    def test_missing_vault_fails_when_obsidian_is_selected(self):
        with patch.object(doctor, "NOTES_DESTINATION", "obsidian"), \
             patch.object(doctor, "NOTES_VAULT", ""), \
             patch.object(doctor, "NOTES_SUBDIR", "Highlights"):
            calls = self.report()
        self.assertEqual(calls[0].args[1], "fail")
        self.assertIn("notes.vault", calls[0].args[2])

    def test_real_vault_passes(self):
        vault = Path(self.temp.name) / "vault"
        (vault / ".obsidian").mkdir(parents=True)
        (vault / "Highlights").mkdir()
        with patch.object(doctor, "NOTES_DESTINATION", "obsidian"), \
             patch.object(doctor, "NOTES_VAULT", str(vault)), \
             patch.object(doctor, "NOTES_SUBDIR", "Highlights"):
            calls = self.report()
        self.assertEqual(calls[0].args[0], "Obsidian")
        self.assertEqual(calls[0].args[1], "ok")
        names = [call.args[0] for call in calls]
        self.assertNotIn("Joplin", names)
