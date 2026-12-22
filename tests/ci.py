"""Набор тестов для GitHub Actions: ``python -m tests.ci`` из корня репозитория.

Версии, пропуски и падения попадают не только в журнал, но и в примечания на
странице запуска: там их видно без входа в GitHub.
"""

import platform
import sqlite3
import sys
import unittest


def annotate(level, title, text):
    for char, code in (("%", "%25"), ("\r", "%0D"), ("\n", "%0A")):
        text = text.replace(char, code)
    print(f"::{level} title={title}::{text}")


if __name__ == "__main__":
    # В Windows журнал по умолчанию пишется в кодировке ANSI, а в ней нет кириллицы.
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    result = unittest.TextTestRunner(sys.stdout, verbosity=2).run(unittest.defaultTestLoader.discover("tests"))
    failed = result.failures + result.errors
    annotate("notice", "Итог",
             f"{platform.platform()}, Python {platform.python_version()}, SQLite {sqlite3.sqlite_version}. "
             f"Тестов {result.testsRun}, пропущено {len(result.skipped)}, ошибок {len(failed)}.")
    for test, reason in result.skipped:
        annotate("notice", "Тест пропущен", f"{test.id()}: {reason}")
    for test, trace in failed:
        annotate("error", "Тест не прошёл", f"{test.id()}\n{trace}")
    sys.exit(not result.wasSuccessful())
