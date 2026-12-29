"""Карточка 3 Этапа 2: files_changed ⊆ allowed_paths у executor-ответа (v2).

Ответ с файлом вне разрешённых путей карточки отклоняется без изменения
миссии/базы; внутри скоупа (включая glob) принимается. Legacy proposal v1
без allowed_paths обрабатывается по прежним правилам.
"""

from __future__ import annotations

import unittest

from arena_orchestrator.errors import ValidationError
from support import BASE, REPO, StoreTestCase, card, fill


def v2_card(allowed_paths):
    return {
        **card("card-1"),
        "covers": ["c1"],
        "negative_case": "Негативный случай: файл вне allowed_paths отклоняется",
        "allowed_paths": list(allowed_paths),
        "context_files": ["docs/process/PLAN.md"],
    }


class TestAllowedPaths(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")

    def start_v2(self, allowed_paths):
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        proposal = fill(
            self.store.next_prompt("proj-a"),
            cards=[v2_card(allowed_paths)],
            criteria=[{"id": "c1", "text": "Файлы только внутри allowed_paths"}],
        )
        self.store.apply_result(proposal)
        self.assertEqual(self.stage(), "awaiting_executor")

    def executor_answer(self, files_changed):
        return fill(self.store.next_prompt("proj-a"), files_changed=files_changed)

    def test_answer_inside_allowed_paths_is_accepted(self):
        self.start_v2(["arena_orchestrator/answers.py", "tests/test_*.py"])
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("Allowed paths for this card (proposal v2)", prompt)
        self.assertIn("- arena_orchestrator/answers.py", prompt)

        applied = self.store.apply_result(
            self.executor_answer(["arena_orchestrator/answers.py", "tests/test_allowed_paths.py"]))
        self.assertTrue(applied["applied"])
        self.assertEqual(self.stage(), "awaiting_auditor")

    def test_answer_outside_allowed_paths_is_refused_without_changes(self):
        self.start_v2(["arena_orchestrator/answers.py", "tests/test_*.py"])
        payload = self.executor_answer(["arena_orchestrator/answers.py", "docs/process/PLAN.md"])

        self.assert_answer_refused(payload, "docs/process/PLAN.md", ValidationError)
        self.assert_answer_refused(payload, "allowed_paths", ValidationError)
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_legacy_v1_card_without_allowed_paths_keeps_old_rules(self):
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        self.store.apply_result(fill(self.store.next_prompt("proj-a"), cards=[card()]))
        prompt = self.store.next_prompt("proj-a")
        self.assertNotIn("Allowed paths for this card", prompt)

        applied = self.store.apply_result(self.executor_answer(["widget.py"]))
        self.assertTrue(applied["applied"])


if __name__ == "__main__":
    unittest.main()
