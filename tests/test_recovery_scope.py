"""Карточка scope-ui-revert (stage2-recovery): замороженный интерфейс и границы diff.

Итоговая приёмка отклонила правки интерфейса в наборе Этапа 2 как вышедшие за
scope. Восстановление возвращает ``arena_orchestrator/ui.py`` и ``tests/test_ui.py``
к версиям согласованного базового коммита, а этот тест проверяет сам diff
восстановления, а не намерения:

1. ни в согласованных путях Этапа 2, ни в diff восстановления нет UI-путей, а оба
   файла совпадают с базой по SHA-256 — пока владелец явно не запишет ревизию
   scope (``tests/data/ui-scope-revision.json``);
2. интегрированный список изменённых файлов сравнивается с согласованными путями
   Этапа 2 и собственными файлами этой карточки;
3. файлов вне этих двух списков diff не добавляет: ни одной фичи Этапа 3 или 4.

Списки — это данные теста, а не вывод git: полный набор тестов идёт в CI, где
история репозитория может быть неполной. Поэтому списки лежат в
``tests/data`` и обновляются осознанно, вместе с согласованием новой миссии;
тогда же обновляются закреплённые SHA-256. Если git и базовый коммит всё-таки
доступны, тест дополнительно сверяет закреплённый список с настоящим
``git diff`` — расхождение закреплённых данных с репозиторием не пройдёт молча.
Сверка пинит исторический диапазон восстановления (согласованный базовый
коммит Этапа 2 … итоговый коммит восстановления), а не текущий HEAD:
после интеграции восстановления HEAD принадлежит следующим миссиям, и их
файлы к границам восстановления отношения не имеют.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from support import ROOT

# Согласованный базовый коммит Этапа 2: к его версиям возвращается интерфейс.
BASE_SHA = "6964136ec382ea4f2eedc00b8e76eae6d3c5c959"
# Итоговый коммит миссии восстановления (result stage2-recovery, влит в main):
# исторические границы сверяются именно по диапазону BASE..RECOVERY_RESULT.
RECOVERY_RESULT_SHA = "4f3c9dc216cf86612feb96308123307ecfb3d59c"
UI_PATHS = ("arena_orchestrator/ui.py", "tests/test_ui.py")

DATA = ROOT / "tests" / "data"
APPROVED_LIST = DATA / "stage2-approved-paths.txt"
RECOVERY_LIST = DATA / "stage2-recovery-diff.txt"
FROZEN_UI = DATA / "frozen-ui-sha256.json"
SCOPE_REVISION = DATA / "ui-scope-revision.json"

# Файлы, которые добавляет сама карточка восстановления: списки и этот тест.
CARD_PATHS = (
    "tests/test_recovery_scope.py",
    "tests/data/stage2-approved-paths.txt",
    "tests/data/stage2-recovery-diff.txt",
    "tests/data/frozen-ui-sha256.json",
)

STAGE_3_OR_4 = re.compile(r"stage[\s_-]?[34]", re.IGNORECASE)


def read_paths(path: Path) -> list[str]:
    """Список путей из файла: по одному в строке, пустые строки и ``#`` — пояснения."""
    items = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            items.append(line)
    return items


def sha256(path: Path) -> str:
    """SHA-256 содержимого без зависимости от конца строк.

    git на Windows может выдать файл с CRLF (``core.autocrlf``), и тогда байтовый
    хеш отличается от закреплённого при том же содержимом. Закрепляем нормаль-
    ное представление: CRLF приводится к LF, поэтому проверка одна и та же на
    Linux и Windows.
    """
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


class TestApprovedPaths(unittest.TestCase):
    def setUp(self):
        self.approved = read_paths(APPROVED_LIST)
        self.recovery = read_paths(RECOVERY_LIST)

    def test_approved_and_recovery_lists_do_not_name_ui_files(self):
        # Критерий 1 и 2: UI-путь не появляется ни как точный путь, ни как шаблон.
        for where, items in (("согласованные пути Этапа 2", self.approved),
                             ("diff восстановления", self.recovery)):
            for ui_path in UI_PATHS:
                self.assertNotIn(ui_path, items, f"{where}: UI-файл в списке изменённых")
                matched = [item for item in items if fnmatch.fnmatchcase(ui_path, item)]
                self.assertEqual(matched, [], f"{where}: шаблон покрывает UI-файл {ui_path}")

    def test_recovery_diff_is_approved_paths_plus_this_card(self):
        # Критерий 2 и 3: интегрированный diff — ровно согласованные пути Этапа 2
        # и файлы самой карточки. Всё остальное, включая фичи Этапа 3/4, — провал.
        expected = set(self.approved) | set(CARD_PATHS)
        self.assertEqual(sorted(set(self.recovery) - expected), [], "diff вышел за scope")
        self.assertEqual(sorted(expected - set(self.recovery)), [], "в списке diff не хватает файлов")
        self.assertEqual(len(self.recovery), len(set(self.recovery)), "в списке diff есть повторы")

    def test_card_paths_are_not_declared_as_approved_stage2_work(self):
        # Файлы восстановления — не «согласованный Этап 2»: иначе список перестал бы
        # быть границей и следующая карточка могла бы ссылаться на себя же.
        self.assertEqual([path for path in CARD_PATHS if path in self.approved], [])

    def test_no_stage3_or_stage4_paths(self):
        # Критерий 3: ни файла, ни каталога с признаком Этапа 3/4 в восстановлении нет.
        self.assertEqual([path for path in self.recovery if STAGE_3_OR_4.search(path)], [])

    def test_lists_name_existing_files(self):
        missing = [path for path in self.approved + self.recovery if not (ROOT / path).is_file()]
        self.assertEqual(missing, [], "список ссылается на несуществующие файлы")


class TestFrozenUi(unittest.TestCase):
    def setUp(self):
        self.frozen = json.loads(FROZEN_UI.read_text(encoding="utf-8"))

    def test_pins_are_taken_from_the_approved_base(self):
        self.assertEqual(self.frozen["base_sha"], BASE_SHA)
        self.assertEqual(sorted(self.frozen["paths"]), sorted(UI_PATHS))

    def test_ui_files_match_base_unless_scope_revision_is_recorded(self):
        # Критерий 1: файлы интерфейса совпадают с базой; изменить их можно только
        # явно записанной ревизией scope владельца — тогда сверка идёт по ней.
        expected = self.frozen["paths"]
        if SCOPE_REVISION.exists():
            revision = json.loads(SCOPE_REVISION.read_text(encoding="utf-8"))
            for field in ("recorded_by", "recorded_at", "step_id", "reason", "paths"):
                self.assertIn(field, revision, f"ревизия scope без поля {field}")
            self.assertTrue(str(revision["reason"]).strip(), "ревизия scope без причины")
            expected = revision["paths"]
        for path in UI_PATHS:
            self.assertIn(path, expected, f"нет закреплённого SHA-256 для {path}")
            self.assertEqual(sha256(ROOT / path), expected[path],
                             f"{path} изменён: интерфейс заморожен до конца миссии восстановления")


class TestAgainstGitHistory(unittest.TestCase):
    """Сверка закреплённого списка с настоящим diff, когда история доступна."""

    def setUp(self):
        self.git = shutil.which("git")
        if self.git is None or not (ROOT / ".git").exists():
            self.skipTest("git или история репозитория недоступны")
        for sha in (BASE_SHA, RECOVERY_RESULT_SHA):
            check = subprocess.run([self.git, "cat-file", "-e", f"{sha}^{{commit}}"], cwd=ROOT,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if check.returncode != 0:
                self.skipTest(f"коммита {sha} нет в этой истории")

    def changed_files(self) -> list[str]:
        result = subprocess.run([self.git, "diff", "--name-only", BASE_SHA, RECOVERY_RESULT_SHA], cwd=ROOT,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        return sorted(line for line in result.stdout.decode("utf-8").splitlines() if line)

    def test_git_diff_matches_recovery_list(self):
        # Закреплённый список — не вера на слово: исторический диапазон
        # восстановления (а не текущий HEAD) обязан совпасть с ним в точности.
        self.assertEqual(sorted(read_paths(RECOVERY_LIST)), self.changed_files())
        for ui_path in UI_PATHS:
            self.assertNotIn(ui_path, self.changed_files(), "UI-файл попал в diff восстановления")


if __name__ == "__main__":
    unittest.main()
