"""Необязательное примечание оператора проекта и его попадание в промпты."""

from __future__ import annotations

import json
import unittest

from arena_orchestrator.errors import ValidationError
from support import REPO, StoreTestCase, TempDirTestCase, run_cli

LONG_NOTE = "Первая строка: привет, Żółw и ёж\nВторая строка: " + "длинный текст " * 80


class TestOperatorNoteCli(TempDirTestCase):
    def ok(self, *args):
        result = run_cli(self.db, *args)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        return result.stdout

    def ok_json(self, *args):
        return json.loads(self.ok(*args))

    def test_create_set_show_clear_and_multiline_utf8(self):
        self.ok("init")
        created = self.ok_json("project-create", "--name", "Проект", "--repo", REPO, "--id", "proj-a",
                               "--host-name", "DESKTOP-TEST1", "--operator-note", LONG_NOTE)
        self.assertEqual(created["operator_note"], LONG_NOTE)
        self.assertEqual(self.ok_json("project-show", "proj-a")["operator_note"], LONG_NOTE)

        replacement = "Новое примечание\nвторая строка"
        updated = self.ok_json("project-set", "--project", "proj-a", "--operator-note", replacement)
        self.assertEqual(updated["operator_note"], replacement)
        self.assertEqual(updated["host_name"], "DESKTOP-TEST1")
        self.assertEqual(self.ok_json("project-show", "proj-a")["operator_note"], replacement)

        cleared = self.ok_json("project-set", "--project", "proj-a", "--operator-note", "")
        self.assertIsNone(cleared["operator_note"])
        self.assertIsNone(self.ok_json("project-show", "proj-a")["operator_note"])


class TestOperatorNotePromptAndHandoff(StoreTestCase):
    def test_note_appears_in_prompt_and_handoff_and_clear_restores_prompt(self):
        self.start()
        before = self.store.next_prompt("proj-a")
        note = "Заметка оператора: привет, Żółw\nВторая строка"
        self.store.set_project_pc_context("proj-a", {"operator_note": note})

        prompt = self.store.next_prompt("proj-a")
        self.assertIn(f"- Operator note: {note}", prompt)
        result = run_cli(self.db, "handoff", "--project", "proj-a")
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        self.assertIn(f"Примечание оператора: {note}", result.stdout)
        self.assertLess(result.stdout.index("Стартовая фраза для чата:"),
                        result.stdout.index("Примечание оператора:"))

        self.store.set_project_pc_context("proj-a", {"operator_note": ""})
        self.assertEqual(self.store.next_prompt("proj-a"), before)

    def test_note_does_not_accept_secrets(self):
        self.start()
        with self.assertRaisesRegex(ValidationError, "секрет"):
            self.store.set_project_pc_context("proj-a", {"operator_note": "token=abc"})


if __name__ == "__main__":
    unittest.main()
