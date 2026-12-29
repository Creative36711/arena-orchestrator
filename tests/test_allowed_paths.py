"""Карточка 3 Этапа 2: files_changed ⊆ allowed_paths у executor-ответа (v2).

Ответ с файлом вне разрешённых путей карточки отклоняется без изменения
миссии/базы; внутри скоупа (включая glob) принимается. Legacy proposal v1
без allowed_paths обрабатывается по прежним правилам.
"""

from __future__ import annotations

import unittest

from arena_orchestrator.answers import _path_allowed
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

    def test_parent_segment_escape_against_directory_entry_is_refused(self):
        self.start_v2(["docs"])
        payload = self.executor_answer(["docs/../secret.py"])

        self.assert_answer_refused(payload, "docs/../secret.py", ValidationError)
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_parent_segment_escape_against_glob_is_refused(self):
        self.start_v2(["docs/**"])

        forward = self.executor_answer(["docs/../secret.py"])
        self.assert_answer_refused(forward, "docs/../secret.py", ValidationError)

        backslash = self.executor_answer(["docs\\..\\secret.py"])
        self.assert_answer_refused(backslash, "docs\\..\\secret.py", ValidationError)
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_leading_parent_segment_is_refused_even_against_wildcard(self):
        self.start_v2(["**"])
        payload = self.executor_answer(["docs/../../secret.py"])

        self.assert_answer_refused(payload, "docs/../../secret.py", ValidationError)
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_dot_segments_resolving_inside_scope_are_accepted(self):
        self.start_v2(["docs/**"])

        applied = self.store.apply_result(
            self.executor_answer(["docs/sub/../file.py", "docs/./other.py"]))
        self.assertTrue(applied["applied"])
        self.assertEqual(self.stage(), "awaiting_auditor")

    def test_legacy_v1_card_without_allowed_paths_keeps_old_rules(self):
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        self.store.apply_result(fill(self.store.next_prompt("proj-a"), cards=[card()]))
        prompt = self.store.next_prompt("proj-a")
        self.assertNotIn("Allowed paths for this card", prompt)

        applied = self.store.apply_result(self.executor_answer(["widget.py"]))
        self.assertTrue(applied["applied"])


class TestPathAllowedDotSegments(unittest.TestCase):
    """Прямой пробник сопоставления: резолв `.`/`..` в файлах и в паттернах."""

    def test_parent_segment_escape_is_outside_directory_and_glob(self):
        self.assertFalse(_path_allowed("docs/../secret.py", ["docs"]))
        self.assertFalse(_path_allowed("docs/../secret.py", ["docs/**"]))
        self.assertFalse(_path_allowed("docs\\..\\secret.py", ["docs/**"]))

    def test_dot_segments_resolving_inside_scope_stay_allowed(self):
        self.assertTrue(_path_allowed("docs/sub/../file.py", ["docs/**"]))
        self.assertTrue(_path_allowed("docs/./file.py", ["docs"]))

    def test_pattern_dot_segments_are_resolved_before_matching(self):
        self.assertTrue(_path_allowed("docs/file.py", ["docs/./**"]))
        self.assertTrue(_path_allowed("docs/process/PLAN.md", ["docs/sub/../process"]))
        self.assertFalse(_path_allowed("outside/file.py", ["../outside/**"]))


if __name__ == "__main__":
    unittest.main()
