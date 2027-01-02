"""Карточка 3 Этапа 2: files_changed ⊆ allowed_paths у executor-ответа (v2).

Ответ с файлом вне разрешённых путей карточки отклоняется без изменения
миссии/базы; внутри скоупа (включая glob) принимается. Legacy proposal v1
без allowed_paths обрабатывается по прежним правилам.
"""

from __future__ import annotations

import unittest

from arena_orchestrator.answers import _path_allowed
from arena_orchestrator.errors import ValidationError
from arena_orchestrator.store import _add_event
from support import BASE, REPO, StoreTestCase, card, dump, fill


def v2_card(allowed_paths):
    # Этап 4: роль обязательна, когда роли проекта переданы в проверку;
    # executor засевается в каждый новый проект с ["**"], поэтому предмет
    # этого файла (allowed_paths самой карточки) не меняется.
    return {
        **card("card-1"),
        "role_id": "executor",
        "covers": ["c1"],
        "negative_case": "Негативный случай: файл вне allowed_paths отклоняется",
        "allowed_paths": list(allowed_paths),
        "context_files": ["docs/process/PLAN.md"],
        "commands": ["python3 -m unittest tests.test_allowed_paths"],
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
        # B0 слой 2 (гейт ядра): чистая репетиция открывает старт миссии.
        with self.store._write() as conn:
            _add_event(conn, "proj-a", "mission-a", "rehearsal_result",
                       "awaiting_executor", "awaiting_executor",
                       {"base_sha": BASE,
                        "results": [{"card_id": "card-1", "status": "ready-now", "ran": True,
                                     "detail": "oracle зелён на base_sha и после пробной правки"}],
                        "blocked": []})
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

    def test_absolute_path_is_refused_even_when_it_looks_in_scope(self):
        # Замечание приёмки: нормализация молча снимала ведущий разделитель, и
        # /docs/secret.py считался файлом внутри разрешённого docs.
        self.start_v2(["docs"])
        payload = self.executor_answer(["/docs/secret.py"])

        self.assert_answer_refused(payload, "/docs/secret.py", ValidationError)
        self.assert_answer_refused(payload, "начинается с разделителя", ValidationError)
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_leading_separator_variants_are_refused_before_matching(self):
        self.start_v2(["docs"])
        for path in ("/docs/secret.py", "\\docs\\secret.py", "//docs/secret.py",
                     "\\\\server\\share\\secret.py"):
            with self.subTest(path=path):
                self.assert_answer_refused(self.executor_answer([path]), "начинается с разделителя",
                                           ValidationError)
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_drive_letter_path_is_refused_against_wildcard(self):
        self.start_v2(["**"])
        for path in ("C:/outside/secret.py", "C:\\outside\\secret.py", "c:/outside/secret.py", "D:"):
            with self.subTest(path=path):
                self.assert_answer_refused(self.executor_answer([path]), "буквой диска", ValidationError)
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_unc_path_is_refused_against_wildcard(self):
        self.start_v2(["**"])
        for path in ("//server/share/secret.py", "\\\\server\\share\\secret.py"):
            with self.subTest(path=path):
                self.assert_answer_refused(self.executor_answer([path]), "начинается с разделителя",
                                           ValidationError)
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_escaping_the_repository_root_is_refused_against_wildcard(self):
        self.start_v2(["**"])
        for path in ("../secret.py", "docs/../../secret.py", "..\\secret.py"):
            with self.subTest(path=path):
                self.assert_answer_refused(self.executor_answer([path]), "выходит за корень репозитория",
                                           ValidationError)
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_leading_whitespace_does_not_hide_separator_paths(self):
        # Замечание аудитора (попытка 1): нормализация снимала пробелы по краям, а
        # проверка смотрела на строку до них — и « /docs/secret.py» применялся.
        # Пробел и табуляция не способ обойти проверку: форма у обеих проверок одна.
        self.start_v2(["docs"])
        for path in (" /docs/secret.py", "\t/docs/secret.py", "  /docs/secret.py",
                     " \\docs\\secret.py", " //server/share/secret.py"):
            with self.subTest(path=path):
                self.assert_answer_refused(self.executor_answer([path]), "начинается с разделителя",
                                           ValidationError)
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_leading_whitespace_does_not_hide_drive_paths(self):
        self.start_v2(["**"])
        for path in (" C:/outside/secret.py", "\tC:/outside/secret.py", " C:\\outside\\secret.py"):
            with self.subTest(path=path):
                self.assert_answer_refused(self.executor_answer([path]), "буквой диска", ValidationError)
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_drive_relative_paths_are_refused(self):
        # Замечание аудитора (попытка 1): C:secret.py — путь относительно текущего
        # каталога диска C:, то есть файл вне репозитория, а не имя файла карточки.
        self.start_v2(["**"])
        for path in ("C:secret.py", "C:outside/secret.py", "c:secret.py", "C:"):
            with self.subTest(path=path):
                self.assert_answer_refused(self.executor_answer([path]), "буквой диска", ValidationError)
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_every_refused_path_leaves_the_database_and_position_untouched(self):
        # Критерий приёмки: отказ ничего не меняет — ни миссию, ни шаг, ни карточку.
        # Здесь же проверяется validate: он тоже отказывает и тоже не пишет в базу.
        self.start_v2(["docs", "**/keep.py"])
        before_status = self.store.status("proj-a")
        for path in ("/docs/secret.py", "//server/share/secret.py", "C:/outside/secret.py",
                     "docs/../../secret.py", " /docs/secret.py", "\t//server/share/secret.py",
                     " C:/outside/secret.py", "C:secret.py", "C:outside/secret.py", "c:secret.py"):
            with self.subTest(path=path):
                payload = self.executor_answer([path])
                before = dump(self.db)
                with self.assertRaises(ValidationError):
                    self.store.apply_result(payload)
                self.assertEqual(dump(self.db), before)
                with self.assertRaises(ValidationError):
                    self.store.validate_result(payload)
                self.assertEqual(dump(self.db), before)
                self.assertEqual(self.store.status("proj-a"), before_status)

    def test_relative_in_scope_paths_are_still_accepted(self):
        self.start_v2(["docs"])
        applied = self.store.apply_result(
            self.executor_answer(["docs/secret.py", "docs/sub/../file.py"]))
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

    def test_leading_whitespace_and_drive_relative_paths_are_never_allowed(self):
        # Тот же пробник для замечаний аудитора: пробелы по краям и drive-relative
        # формы не совпадают ни с одним разрешённым путём.
        self.assertFalse(_path_allowed(" /docs/secret.py", ["docs"]))
        self.assertFalse(_path_allowed("\t/docs/secret.py", ["docs"]))
        self.assertFalse(_path_allowed(" //server/share/secret.py", ["**"]))
        self.assertFalse(_path_allowed(" C:/outside/secret.py", ["**"]))
        self.assertFalse(_path_allowed("C:secret.py", ["**"]))
        self.assertFalse(_path_allowed("C:outside/secret.py", ["**"]))
        self.assertFalse(_path_allowed("c:secret.py", ["**"]))

    def test_filesystem_paths_are_never_allowed(self):
        # Ни абсолютный, ни drive-letter, ни UNC путь не совпадает ни с одним
        # разрешённым путём — даже с шаблоном «**».
        self.assertFalse(_path_allowed("/docs/secret.py", ["docs"]))
        self.assertFalse(_path_allowed("/docs/secret.py", ["**"]))
        self.assertFalse(_path_allowed("\\docs\\secret.py", ["docs"]))
        self.assertFalse(_path_allowed("//server/share/secret.py", ["**"]))
        self.assertFalse(_path_allowed("\\\\server\\share\\secret.py", ["**"]))
        self.assertFalse(_path_allowed("C:/outside/secret.py", ["**"]))
        self.assertFalse(_path_allowed("C:\\outside\\secret.py", ["**"]))
        self.assertFalse(_path_allowed("C:", ["**"]))


if __name__ == "__main__":
    unittest.main()
