"""Сам запуск тестов в CI: зелёный итог возможен, только если тесты действительно выполнились."""

from __future__ import annotations

import shutil
import subprocess
import sys
import unittest

from support import ROOT, TempDirTestCase

SAMPLE = """
import unittest

class Sample(unittest.TestCase):
    {decorator}
    def test_sample(self):
        self.assertTrue({value})
"""
SKIPPED_CLASS = """
import unittest

class Sample(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raise unittest.SkipTest("причина")
    def test_sample(self):
        pass
"""


class TestCiRunner(TempDirTestCase):
    def run_ci(self, **files):
        """Запустить настоящий tests/ci.py там, где кроме него есть только эти файлы."""
        tests = self.dir / "tests"
        shutil.rmtree(tests, ignore_errors=True)
        tests.mkdir()
        shutil.copy(ROOT / "tests" / "ci.py", tests)
        for name, text in files.items():
            (tests / f"{name}.py").write_text(text, encoding="utf-8")
        result = subprocess.run([sys.executable, "-W", "error", "-m", "tests.ci"], cwd=self.dir, timeout=60,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return result.returncode, result.stdout.decode("utf-8")

    def test_only_executed_and_passed_tests_are_a_success(self):
        passed = SAMPLE.format(decorator="", value=True)
        failed = SAMPLE.format(decorator="", value=False)
        skipped = SAMPLE.format(decorator="@unittest.skip('причина')", value=True)
        for name, files, code, text in (
                ("пройден", {"test_sample": passed}, 0, "Тестов 1, пропущено 0, ошибок 0."),
                ("пройден и пропущен", {"test_one": passed, "test_two": skipped}, 0, "пропущено 1, ошибок 0."),
                ("пропущены целые классы", {"test_one": passed, "test_two": SKIPPED_CLASS, "test_three": SKIPPED_CLASS},
                 0, "пропущено 2, ошибок 0."),
                ("нет тестов", {}, 1, "::error title=Тесты не выполнялись::"),
                ("имя файла не подходит", {"sample": passed}, 1, "::error title=Тесты не выполнялись::"),
                ("все пропущены", {"test_sample": skipped}, 1, "::error title=Тесты не выполнялись::"),
                ("не прошёл", {"test_sample": failed}, 1, "::error title=Тест не прошёл::"),
                ("не загрузился", {"test_sample": "import no_such_module"}, 1, "no_such_module")):
            with self.subTest(name):
                result, output = self.run_ci(**files)
                self.assertEqual(result, code, output)
                self.assertIn(text, output)


if __name__ == "__main__":
    unittest.main()
