"""Путь inbox выводится из пути файла промпта без настройки проекта."""

from __future__ import annotations

import unittest
from pathlib import Path

from support import BASE, REPO, TempDirTestCase, run_cli


class TestHandoffInbox(TempDirTestCase):
    def ok(self, *args):
        result = run_cli(self.db, *args)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        return result.stdout

    def prepare(self):
        self.ok("init")
        self.ok("project-create", "--name", "Проект", "--repo", REPO, "--id", "proj-a")
        self.ok("new-mission", "--project", "proj-a", "--goal", "Приветствие", "--base-sha", BASE,
                "--id", "mission-a")

    def assert_inbox_derived_from_prompt(self, card):
        prefix = "Полный технический промпт: "
        prompt = Path(next(line[len(prefix):] for line in card.splitlines() if line.startswith(prefix)))
        inbox = prompt.parent.with_name("inbox")
        self.assertTrue(prompt.is_file())
        self.assertEqual(inbox, self.db.absolute().parent / "inbox")
        self.assertIn(f"Inbox для JSON-ответов: {inbox}", card)
        self.assertLess(card.index(f"{prefix}{prompt}"), card.index(f"Inbox для JSON-ответов: {inbox}"))

    def test_default_handoff_needs_no_project_setting(self):
        self.db = self.dir / "nested" / "base.db"
        self.prepare()
        self.assert_inbox_derived_from_prompt(self.ok("handoff", "--project", "proj-a"))

    def test_bridge_handoff_prints_inbox_next_to_outbox(self):
        self.db = self.dir / "nested" / "base.db"
        self.prepare()
        self.ok("project-set", "--project", "proj-a", "--access-mode", "through the bridge",
                "--host-name", "DESKTOP-TEST1")
        card = self.ok("handoff", "--project", "proj-a")
        self.assert_inbox_derived_from_prompt(card)
        self.assertIn("https://github.com/Creative36711/supabase-local-bridge", card)
        self.assertIn("DESKTOP-TEST1", card)


if __name__ == "__main__":
    unittest.main()
