"""Файл базы: чужие и повреждённые файлы, миграция, откат и занятость."""

from __future__ import annotations

import errno
import io
import os
import shutil
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing, redirect_stderr
from pathlib import Path
from unittest import mock

from arena_orchestrator import database
from arena_orchestrator.cli import main
from arena_orchestrator.errors import (ConcurrencyError, DatabaseFileError, StateError, UnconfirmedWriteError,
                                       ValidationError)
from arena_orchestrator.store import Store
from support import (BASE, EXPLAINED_SQL, LEGACY_SQL, PREVIOUS_SQL, REPO, ROOT, SAME_SCHEMA_SQL, StoreTestCase,
                     TempDirTestCase, card, dump, files_in, fill)

try:
    import resource
except ImportError:  # Windows
    resource = None

# Программа, которую убили, когда SQLite успела скопировать только часть страниц.
KILLED_WHILE_COPYING = """
import os, sqlite3, sys
from arena_orchestrator import cli

class Dying(sqlite3.Connection):
    def backup(self, target):
        super().backup(target, pages=5, progress=lambda *left: os._exit(9))

connect = sqlite3.connect
sqlite3.connect = lambda *args, **options: connect(*args, factory=Dying, **options)
cli.main(sys.argv[1:])
"""

EVERY_OPERATION = {
    "project-create": lambda store: store.create_project("Проект", REPO, "proj-a"),
    "project-list": lambda store: store.list_projects(),
    "project-select": lambda store: store.select_project("proj-a"),
    "project-show": lambda store: store.get_project("proj-a"),
    "new-mission": lambda store: store.new_mission("proj-a", "Цель", BASE),
    "prompt": lambda store: store.next_prompt("proj-a"),
    "apply": lambda store: store.apply_result(
        {"type": "mission_proposal", "project_id": "proj-a", "mission_id": "m", "step_id": "step-1"}),
    "pause": lambda store: store.pause("proj-a"),
    "stop": lambda store: store.stop_mission("proj-a", "Причина"),
    "status": lambda store: store.status("proj-a"),
    "history": lambda store: store.history("proj-a"),
    "history --step": lambda store: store.step_history("proj-a", "step-1"),
    "history --issue": lambda store: store.issue_history("proj-a", "sec-1"),
    "issue-type": lambda store: store.set_issue_type("proj-a", "sec-1", "code", "Причина"),
    "issue-type both": lambda store: store.set_issue_type("proj-a", "sec-1", "both", "Причина"),
    "issue-type --confirm": lambda store: store.set_issue_type("proj-a", "sec-1", "code", "Причина", confirm=True),
    "issue-explain": lambda store: store.explain_issue("proj-a", "sec-1", "Пояснение"),
    "label-set": lambda store: store.set_session_label("proj-a", "reviewer", label="ORC-REV-01"),
    "label-set --clear": lambda store: store.set_session_label("proj-a", "reviewer", clear=True),
    "label-set --step": lambda store: store.set_session_label("proj-a", "reviewer", label="ORC-REV-01",
                                                              step_id="step-1"),
    "label-show": lambda store: store.session_labels("proj-a"),
    "label-show --step": lambda store: store.session_labels("proj-a", step_id="step-1"),
    "label-show --label": lambda store: store.session_labels("proj-a", label="ORC-REV-01"),
    "migrate": lambda store: database.migrate(store.path),
}


class TestOwnership(TempDirTestCase):
    def assert_untouched(self, operations=EVERY_OPERATION, text=""):
        """Каждая операция отказывает, а каталог остаётся байт в байт прежним."""
        before = files_in(self.dir)
        for name, operation in operations.items():
            with self.subTest(operation=name):
                with self.assertRaises(DatabaseFileError) as caught:
                    operation(Store(self.db))
                self.assertIn(text, str(caught.exception))
                self.assertEqual(files_in(self.dir), before)

    def with_init(self):
        return {**EVERY_OPERATION, "init": lambda store: database.initialize(store.path)}

    def make_foreign(self, *statements):
        with closing(sqlite3.connect(self.db, isolation_level=None)) as conn:
            for statement in statements:
                conn.execute(statement)

    def test_default_path_is_outside_the_repository(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("ORCHESTRATOR_DB", None)
            path = database.default_db_path()
        self.assertTrue(path.is_absolute())
        self.assertNotIn(ROOT, path.parents)

    def test_missing_database_is_not_created(self):
        self.db = self.dir / "нет" / "orch.db"
        self.assert_untouched(text="не найдена")
        self.assertFalse(self.db.parent.exists())

    def test_foreign_databases_stay_byte_for_byte(self):
        similar = "CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT, repo_url TEXT, created_at TEXT)"
        for name, statements in {
            "обычная": ["CREATE TABLE users (id INTEGER)", "INSERT INTO users VALUES (1)"],
            "WAL": ["PRAGMA journal_mode = WAL", "CREATE TABLE users (id INTEGER)"],
            "похожая таблица": [similar],
            "со своей меткой": ["PRAGMA application_id = 77", "CREATE TABLE users (id INTEGER)"],
            "со своей версией": ["PRAGMA user_version = 2", similar],
            "без таблиц": ["PRAGMA user_version = 0", "VACUUM"],
        }.items():
            with self.subTest(database=name):
                self.db = self.dir / f"{name}.db"
                self.make_foreign(*statements)
                self.assert_untouched(self.with_init(), "нет базы этой программы")

    def test_foreign_database_in_use_keeps_its_journal(self):
        with closing(sqlite3.connect(self.db, isolation_level=None)) as owner:
            owner.execute("PRAGMA journal_mode = WAL")
            owner.execute("CREATE TABLE users (id INTEGER)")
            self.assertIn("orch.db-wal", files_in(self.dir))
            self.assert_untouched(self.with_init(), "нет базы этой программы")

    def test_other_files_are_refused(self):
        self.db.write_bytes("Это не база, а чужие заметки.\n".encode() * 50)
        self.assert_untouched(self.with_init(), "не читается как база SQLite")
        self.db = self.dir
        self.assert_untouched(self.with_init(), "не файл базы")

    def test_newer_database_is_refused(self):
        database.initialize(self.db)
        self.make_foreign(f"PRAGMA user_version = {database.SCHEMA_VERSION + 1}")
        self.assert_untouched(self.with_init(), "другой версией программы")

    def test_init_creates_once_and_keeps_data(self):
        self.db = self.dir / ("данные #1 100%" + ("" if os.name == "nt" else "?")) / "база.db"
        self.assertTrue(database.initialize(self.db))
        store = Store(self.db)
        store.create_project("Проект", REPO, "proj-a")
        before = dump(self.db)
        self.assertFalse(database.initialize(self.db))
        self.assertEqual(dump(self.db), before)
        self.assertEqual([path.name for path in self.db.parent.iterdir()], ["база.db"])

    def test_mark_is_readable_while_another_process_extends_the_file(self):
        database.initialize(self.db)
        with open(self.db, "r+b") as file:  # в заголовке страниц уже больше, чем в файле
            file.truncate(4096)
        self.assertEqual(database.inspect(self.db), database.CURRENT)

    def test_empty_file_needs_explicit_init(self):
        self.db.touch()
        self.assert_untouched(text="пуста")
        self.assertTrue(database.initialize(self.db))


class AnyMigration:
    """Обновление базы любой прежней версии: ``SQL`` — её дамп, ``STATE`` — как её узнаёт программа."""

    def setUp(self):
        super().setUp()
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript(self.SQL)
            conn.execute(f"PRAGMA journal_mode = {self.JOURNAL}")
        self.original = dump(self.db)

    def rows(self, path, table):
        with closing(sqlite3.connect(path)) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]

    def test_old_database_is_used_only_after_migrate(self):
        before = files_in(self.dir)
        operations = {name: action for name, action in EVERY_OPERATION.items() if name != "migrate"}
        for name, operation in {**operations, "init": lambda store: database.initialize(store.path)}.items():
            with self.subTest(operation=name), self.assertRaisesRegex(DatabaseFileError, "migrate"):
                operation(Store(self.db))
        self.assertEqual(files_in(self.dir), before)

    def test_migration_killed_while_writing_is_not_reported_as_done(self):
        mark, journal = database._mark, self.dir / "journal"

        def mark_and_keep_journal(conn):
            mark(conn)
            shutil.copy(f"{self.db}-journal", journal)

        with mock.patch.object(database, "_mark", mark_and_keep_journal):
            database.migrate(self.db)
        # Так файлы выглядят, если процесс убит во время COMMIT: страницы уже новые, но журнал
        # отката ещё на месте. Метку журнала и число страниц SQLite вписывает тоже при COMMIT.
        written, undo = self.db.read_bytes(), bytearray(journal.read_bytes())
        undo[:12] = bytes.fromhex("d9d505f920a163d7") + b"\xff" * 4
        for operation in (database.migrate, database.initialize):
            with self.subTest(operation=operation.__name__):
                self.db.write_bytes(written)
                self.db.with_name("orch.db-journal").write_bytes(undo)
                self.assertEqual(database.inspect(self.db), database.CURRENT)
                with self.assertRaisesRegex(DatabaseFileError, "Повторите команду"):
                    operation(self.db)
                self.assertEqual(database.inspect(self.db), self.STATE)
                self.assertEqual(dump(self.db), self.original)
        self.assertTrue(database.migrate(self.db)["migrated"])

    def test_interrupted_migration_leaves_data_as_it_was(self):
        with mock.patch.object(database, "_mark", side_effect=sqlite3.OperationalError("сбой")), \
                self.assertRaisesRegex(DatabaseFileError, "сбой") as caught:
            database.migrate(self.db)
        backup, = self.copies("backup")  # копия к этому времени уже готова
        self.assertIn(f"Готовая резервная копия: {backup}.", str(caught.exception))
        self.assertEqual((dump(self.db), dump(backup)), (self.original, self.original))
        self.assertEqual(database.inspect(self.db), self.STATE)
        self.assertTrue(database.migrate(self.db)["migrated"])

    # Копия под именем .backup- всегда целая. Всё, что не дописано или не проверено, лежит под именем .partial-.

    def copies(self, kind):
        return sorted(self.dir.glob(f"orch.db.{kind}-*"))

    def assert_no_ready_copy(self, message):
        """База прежняя, готовой копии нет, а временные файлы названы и не выданы за копию."""
        self.assertEqual((dump(self.db), database.inspect(self.db)), (self.original, self.STATE))
        self.assertEqual(self.copies("backup"), [])
        self.assertNotIn("Готовая резервная копия", message)
        self.assertTrue(self.copies("partial"))
        for path in self.copies("partial"):
            self.assertIn(path.name, message)
        self.assertIn("Это не резервные копии", message)

    def assert_repeat_succeeds(self):
        """Повтор делает новую целую копию, а прежние временные файлы только называет."""
        left = {path: path.read_bytes() for path in self.copies("partial")}
        report = database.migrate(self.db)
        self.assertTrue(report["migrated"])
        self.assertEqual([str(path) for path in self.copies("backup")], [report["backup"]])
        self.assertEqual(dump(report["backup"]), self.original)
        self.assertEqual({path: path.read_bytes() for path in self.copies("partial")}, left)
        for later in (report, database.migrate(self.db)):
            for path in left:
                self.assertIn(path.name, later["warning"])

    def test_copy_that_did_not_fit_on_the_disk_is_not_a_backup(self):
        connect = database._connect

        def small_disk(path, mode, timeout):
            conn = connect(path, mode, timeout)
            if ".partial-" in path.name and mode == "rw":
                conn.execute("PRAGMA max_page_count = 5")  # дальше настоящая ошибка SQLite: диск полон
            return conn

        with mock.patch.object(database, "_connect", small_disk), \
                self.assertRaisesRegex(DatabaseFileError, "full.*команду можно повторить") as caught:
            database.migrate(self.db)
        self.assert_no_ready_copy(str(caught.exception))
        self.assert_repeat_succeeds()

    def test_copy_interrupted_by_a_kill_is_not_a_backup(self):
        killed = subprocess.run([sys.executable, "-c", KILLED_WHILE_COPYING, "--db", str(self.db), "migrate"],
                                cwd=ROOT, timeout=60)
        self.assertEqual((killed.returncode, self.copies("backup")), (9, []))
        self.assertTrue(self.copies("partial"))
        self.assertEqual((dump(self.db), database.inspect(self.db)), (self.original, self.STATE))
        self.assert_repeat_succeeds()

    def test_interrupted_command_names_the_files_it_left(self):
        for stopped_at, ready in (("_check_copy", False), ("_mark", True)):  # до готовой копии и после неё
            with self.subTest(stopped_at=stopped_at):
                with mock.patch.object(database, stopped_at, side_effect=KeyboardInterrupt), \
                        redirect_stderr(io.StringIO()) as err:
                    self.assertEqual(main(["--db", str(self.db), "migrate"]), 130)
                self.assertIn("команду migrate можно повторить", err.getvalue())
                if not ready:
                    self.assert_no_ready_copy(err.getvalue())
                    continue
                backup, = self.copies("backup")
                self.assertIn(f"Готовая резервная копия: {backup}.", err.getvalue())
                self.assertEqual((dump(backup), dump(self.db)), (self.original, self.original))
                backup.unlink()
        self.assert_repeat_succeeds()

    def test_copy_that_fails_the_check_is_not_a_backup(self):
        database.initialize(self.dir / "new.db")
        whole, check = self.db.read_bytes(), database._check_copy
        for name, content in (("пустая", b""), ("половина", whole[:len(whole) // 2]), ("не база", b"\0" * len(whole)),
                              ("испорчена последняя страница", whole[:-4096] + b"\xff" * 4096),
                              ("другой версии", (self.dir / "new.db").read_bytes())):
            def damaged(path, state):
                path.write_bytes(content)
                check(path, state)

            with self.subTest(name), mock.patch.object(database, "_check_copy", damaged):
                with self.assertRaisesRegex(DatabaseFileError, "База не изменена, команду можно повторить") as caught:
                    database.migrate(self.db)
                self.assert_no_ready_copy(str(caught.exception))
        self.assert_repeat_succeeds()

    def test_foreign_file_that_takes_the_name_at_the_last_moment_survives(self):
        """Чужой файл появляется между проверкой и публикацией копии — при любом способе дать ей имя."""
        link, foreign, taken = os.link, "Чужие данные".encode(), []

        def foreign_first(operation):
            def race(draft, target):
                if ".backup-" in str(target):
                    Path(target).write_bytes(foreign)
                    taken.append(Path(target))
                operation(draft, target)  # настоящая операция: отказать должна сама система
            return race

        def no_links(draft, target):
            raise OSError(errno.EPERM, "нет ссылок")

        def links_until_the_copy(draft, target):
            (no_links if ".backup-" in str(target) else link)(draft, target)

        for way, operation, races in (("обычный диск", link, 1), ("жёстких ссылок нет", no_links, 0),
                                      ("жёсткие ссылки пропали по дороге", links_until_the_copy, 1)):
            # В Windows имя даёт rename, а в Linux и macOS он затёр бы чужой файл, поэтому не должен вызываться вовсе.
            with self.subTest(way), mock.patch("os.link", foreign_first(operation) if races else operation), \
                    mock.patch("os.rename", foreign_first(os.rename)):
                taken.clear()
                with self.assertRaisesRegex(DatabaseFileError, "Не удалось сделать резервную копию") as caught:
                    database.migrate(self.db)
                self.assertEqual(self.copies("backup"), taken)
                self.assertEqual(len(taken), 1 if os.name == "nt" else races)
                for path in taken:
                    self.assertEqual(path.read_bytes(), foreign)
                    path.unlink()
                self.assertIn("База не изменена", str(caught.exception))
                self.assertEqual((dump(self.db), database.inspect(self.db)), (self.original, self.STATE))
                if taken:
                    self.assert_no_ready_copy(str(caught.exception))
        self.assert_repeat_succeeds()

    def test_nothing_is_touched_where_the_copy_cannot_be_named_safely(self):
        before = files_in(self.dir)
        for number in (errno.EPERM, errno.ENOSYS, errno.EOPNOTSUPP):  # так об этом сообщают разные системы
            with self.subTest(errno=number), mock.patch("os.link", side_effect=OSError(number, "нет ссылок")):
                if os.name == "nt":  # там программа обходится без ссылок
                    self.assert_repeat_succeeds()
                    return
                with self.assertRaisesRegex(DatabaseFileError, "нет жёстких ссылок.*База не изменена.*--db"):
                    database.migrate(self.db)
                self.assertEqual(files_in(self.dir), before)  # ни базы другой, ни копии, ни временных файлов
        for error, code in ((KeyboardInterrupt(), 130), (OSError(errno.EIO, "сбой диска"), 2)):
            with self.subTest(code=code), mock.patch("os.link", side_effect=error), \
                    redirect_stderr(io.StringIO()) as err:
                self.assertEqual(main(["--db", str(self.db), "migrate"]), code)
                self.assertIn("команду", err.getvalue())
                self.assertEqual(files_in(self.dir), before)
        self.assert_repeat_succeeds()

    def test_temporary_files_that_could_not_be_deleted_are_named(self):
        with mock.patch("os.remove", side_effect=PermissionError(errno.EACCES, "нет прав")):
            report = database.migrate(self.db)
        backup, = self.copies("backup")
        self.assertEqual((report["backup"], dump(backup)), (str(backup), self.original))
        left = self.copies("partial")
        self.assertEqual(len(left), 0 if os.name == "nt" else 3)  # проба под двумя именами и второе имя копии
        for path in left:
            self.assertIn(path.name, report["warning"])

    def test_database_in_use_is_not_migrated(self):
        self.addCleanup(setattr, database, "BUSY_TIMEOUT_MS", database.BUSY_TIMEOUT_MS)
        database.BUSY_TIMEOUT_MS = 50
        with closing(sqlite3.connect(self.db, isolation_level=None)) as other:
            other.execute("BEGIN")
            other.execute("SELECT * FROM projects").fetchall()
            with self.assertRaises(ConcurrencyError):
                database.migrate(self.db)
        self.assertEqual(dump(self.db), self.original)


class TestMigrationFrom021(AnyMigration, TempDirTestCase):
    """База настоящей версии 0.2.1, проблемы в ней без типа.

    open — проблема в коде открыта, миссия ждёт проверки текста; formal — такую же закрыла проверка текста,
    миссия ждёт приёмки; mixed — sec-1 из текста закрыта на тексте, sec-2 и sec-3 закрыты на коммите.
    """

    SQL, STATE, JOURNAL = PREVIOUS_SQL, database.PREVIOUS, "DELETE"

    def migrated(self):
        self.report = database.migrate(self.db)
        return Store(self.db)

    def issues(self, store):
        return {(project, issue["id"]): issue["status"] for project in ("formal", "mixed", "open")
                for issue in store.status(project)["security_issues"]}

    def refuse(self, store, answer, text):
        before = dump(self.db)
        with self.assertRaises(ValidationError) as caught:
            store.apply_result(answer)
        self.assertIn(text, str(caught.exception))
        self.assertEqual(dump(self.db), before)

    def close_on_code(self, store, project):
        """Новая миссия с кодом: только она закрывает проблему, и миссию можно принять."""
        store.new_mission(project, "Исправить утечку", BASE)
        store.apply_result(fill(store.next_prompt(project)))
        fixed = fill(store.next_prompt(project))
        store.apply_result(fixed)
        self.assertEqual(store.apply_result(fill(store.next_prompt(project)))["closed_security_issues"], ["sec-1"])
        self.assertEqual(store.status(project)["security_issues"][0]["closed_sha"], fixed["sha"])
        self.assertEqual(store.apply_result(fill(store.next_prompt(project)))["status"], "completed")

    def test_every_row_is_kept_and_types_are_not_guessed(self):
        tables = ("projects", "settings", "missions", "steps", "answers", "events", "security_issues")
        old = {table: self.rows(self.db, table) for table in tables}
        store = self.migrated()
        self.assertEqual((self.report["migrated"], self.report["stopped_missions"]), (True, []))
        self.assertEqual(dump(self.report["backup"]), self.original)
        self.assertEqual(sorted(files_in(self.dir)), sorted([self.db.name, os.path.basename(self.report["backup"])]))
        old["security_issues"] = [{**row, "concerns": "unclear", "concerns_reason": None}
                                  for row in old["security_issues"]]
        old["missions"] = [{**row, "execution_mode": "sequential", "phase_id": None} for row in old["missions"]]
        old["projects"] = [{**row, "repo_folder": None, "host_name": None, "access_mode": None,
                            "operator_note": None}
                           for row in old["projects"]]  # контекст ПК (схема 5) пуст, пока не задан
        self.assertEqual({table: self.rows(self.db, table) for table in tables}, old)
        # Открыты и те, что 0.2.1 закрыла проверкой текста: кода она не видела. migrate называет ровно их.
        self.assertEqual(self.issues(store), {
            ("formal", "sec-1"): "open", ("mixed", "sec-1"): "open", ("mixed", "sec-2"): "closed",
            ("mixed", "sec-3"): "closed", ("open", "sec-1"): "open"})
        self.assertEqual(
            {(issue["project_id"], issue["issue"]): issue["status_before"] for issue in self.report["unclear_issues"]},
            {("formal", "sec-1"): "closed", ("mixed", "sec-1"): "closed", ("open", "sec-1"): "open"})
        self.assertIn("issue-type", self.report["warning"])
        self.assertEqual(database.migrate(self.db), {"migrated": False, "database": str(self.db)})

    def test_mission_goes_on_but_a_text_does_not_close_the_old_issue(self):
        step_id = next(row["id"] for row in self.rows(self.db, "steps")
                       if (row["project_id"], row["status"]) == ("open", "open"))
        store = self.migrated()
        answer = fill(store.next_prompt("open"))
        self.assertEqual(answer["step_id"], step_id)
        # Так ответил бы агент на промпт 0.2.1: формально закрыл проблему или вернул новую одной строкой.
        self.refuse(store, {**answer, "resolved_security_issues": [{"id": "sec-1", "basis": "В тексте токена нет"}]},
                    "sec-1 — карточка этого не проверяет")
        self.refuse(store, {**answer, "verdict": "rework", "critical_security_issues": ["Токен"]},
                    "промпт прежней версии программы")
        self.assertIn("sec-1", store.apply_result(answer)["warning"])
        self.refuse(store, fill(store.next_prompt("open")), "(sec-1)")
        store.stop_mission("open", "Нужна карточка с кодом")
        self.close_on_code(store, "open")

    def test_formal_closing_no_longer_lets_the_mission_through(self):
        store = self.migrated()
        prompt = store.next_prompt("formal")
        self.assertIn("| sec-1. The previous closure does not count: only text was checked", prompt)
        self.refuse(store, fill(prompt), "(sec-1)")
        store.apply_result(fill(prompt, decision="reject", remarks=["Код не проверяли"]))
        self.close_on_code(store, "formal")
        found, formal, closed = (step for step in store.issue_history("formal", "sec-1")["steps"]
                                 if step["stage"] == "awaiting_auditor")
        self.assertEqual(found["events"][0]["answer"]["critical_security_issues"], ["Токен в app.py"])
        self.assertIsNone(formal["events"][0]["details"]["sha"])  # прежнее закрытие осталось в истории
        self.assertIsNotNone(closed["events"][0]["details"]["sha"])

    def test_owner_is_told_that_the_decision_makes_an_old_closing_count_again(self):
        store = self.migrated()
        counted = "Прежнее закрытие засчитано после решения владельца о типе, новой проверки не было"
        counted_en = "The previous closure counts after the owner's decision on the type; no new check was made"
        for project, mission, issue_id, types in (
                ("formal", "formal-2", "sec-1", ["text"]), ("mixed", "mixed-1", "sec-1", ["text"]),
                ("mixed", "mixed-2", "sec-2", ["text", "code"])):  # последнюю закрыли на коде
            with self.subTest(project=project, issue=issue_id):
                for concerns in types:
                    said = store.set_issue_type(project, issue_id, concerns, f"Проблема была там: {concerns}")
                    if concerns != types[-1]:
                        self.assertEqual(said["status"], "open")
                        self.assertIn("проверяли только код, а проблема в тексте", said["note"])
                self.assertEqual((said["status"], said["note"]), ("closed", counted))
                self.assertEqual(self.issues(store)[project, issue_id], "closed")
                for text in (f"{issue_id} снова считается закрытой и приёмке не мешает",
                             f"засчитано прежнее закрытие (миссия {mission}, проверка на шаге ",
                             "Новой проверки не было", "Это ваше мнение, а не проверка"):
                    self.assertIn(text, said["next_action"])
        prompt = store.next_prompt("formal")
        # Приёмка узнаёт об этом тоже, но её промпт английский.
        self.assertIn(f"| sec-1. {counted_en} (mission formal-2, ", prompt)
        self.assertIn("The mark «set by the owner» is their decision, not a check", prompt)
        self.assertEqual(store.apply_result(fill(prompt))["status"], "completed")


class TestDatabaseOf030(TempDirTestCase):
    """База настоящей версии 0.3.0 (схема 3). Сначала штатная migrate с резервной копией;
    начатые миссии продолжаются как последовательные (режим им задаёт DEFAULT 'sequential').

    named-text — проблему в коде аудитор назвал «text», её закрыла проверка текста, миссия ждёт приёмки;
    named-code — утечку в тексте аудитор назвал «code», в следующей миссии её проверяет аудит кода;
    done — тип указал владелец, проблема закрыта, миссия завершена.
    """

    def setUp(self):
        super().setUp()
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript(SAME_SCHEMA_SQL)
        self.assertTrue(database.migrate(self.db)["migrated"])
        self.store = Store(self.db)

    def go(self, project, **changes):
        return self.store.apply_result(fill(self.store.next_prompt(project), **changes))

    def finish(self, project, planned, closes):
        """Приёмка отказывает, пока открыта вторая запись. Её закрывает следующая миссия с нужной карточкой."""
        with self.assertRaisesRegex(ValidationError, "sec-2"):
            self.go(project)
        self.go(project, decision="reject", remarks=["Проверено не всё"])
        self.store.new_mission(project, "Дальше", BASE)
        self.go(project, cards=[planned])
        self.go(project)
        self.assertEqual(self.go(project)["closed_security_issues"], closes)
        self.assertEqual(self.go(project)["status"], "completed")

    def test_it_is_used_as_it_is(self):
        before = dump(self.db)
        self.assertEqual(database.migrate(self.db), {"migrated": False, "database": str(self.db)})
        for project, stage, status, author in (
                ("named-text", "awaiting_final_acceptance", "closed", "агент"),
                ("named-code", "awaiting_auditor", "open", "агент"), ("done", "completed", "closed", "владелец")):
            with self.subTest(project=project):
                found = self.store.status(project)
                issue, = found["security_issues"]
                self.assertEqual((found["mission"]["stage"], issue["status"], issue["note"]), (stage, status, None))
                self.assertTrue(issue["concerns_set_by"].startswith(author))
                self.assertTrue(self.store.issue_history(project, "sec-1")["steps"][0]["card"]["criteria"])
        self.assertEqual(dump(self.db), before)

    def test_answer_to_a_prompt_of_030_is_still_accepted(self):
        """Промпт выдала 0.3.0, а программу обновили, пока агент отвечал. Ответ составлен по её шаблону."""
        self.assertIn("| sec-1 (affects text — by the agent's word; ", self.store.next_prompt("named-text"))
        accepted = self.store.apply_result({
            "type": "final_acceptance", "project_id": "named-text", "mission_id": "named-text-1",
            "step_id": "step-6-ed39065911f34f96", "decision": "accept",
            "card_reviews": [{"card_id": "report", "result": "confirmed", "basis": "Сверен с кодом"}],
            "remarks": [], "critical_security_issues": []})
        self.assertEqual((accepted["applied"], accepted["status"]), (True, "completed"))

    def test_active_missions_go_on_with_both_places_recorded(self):
        self.store.set_issue_type("named-text", "sec-1", "both", "app.py — это код")
        self.finish("named-text", card("fix"), ["sec-2"])
        self.store.set_issue_type("named-code", "sec-1", "both", "Ключ был в отчёте")
        self.assertEqual(self.go("named-code")["closed_security_issues"], ["sec-1"])
        self.finish("named-code", card("report", code_change=False), ["sec-2"])


class TestDatabaseOf031(TempDirTestCase):
    """База настоящей версии 0.3.1. Она записывала пояснение владельца как повтор типа и так его подтверждала.

    explained — sec-1 касается кода, но аудитор назвал её «text», а владелец сообщил об отзыве токена; sec-2 была
    неясной, тип решил владелец, пояснение добавил потом. Обе закрыла проверка текста, миссия ждёт приёмки;
    lost — владелец указал «both», а потом «code» и для записи о тексте. Миссия с кодом ждёт проверки.
    """

    def setUp(self):
        super().setUp()
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript(EXPLAINED_SQL)
        self.assertTrue(database.migrate(self.db)["migrated"])
        self.store = Store(self.db)

    def issue(self, project, number):
        return next(issue for issue in self.store.status(project)["security_issues"] if issue["id"] == f"sec-{number}")

    def test_explanation_is_no_longer_taken_for_a_confirmation(self):
        before = dump(self.db)
        self.assertEqual(database.migrate(self.db), {"migrated": False, "database": str(self.db)})
        first, second = self.issue("explained", 1), self.issue("explained", 2)
        self.assertTrue(first["concerns_set_by"].startswith("агент"))
        self.assertEqual((first["concerns_reason"], first["owner_explanation"]), (None, "Токен отозван"))
        self.assertTrue(second["concerns_set_by"].startswith("владелец"))
        self.assertEqual((second["concerns_reason"], second["owner_explanation"]),
                         ("Ключ вымышленный", "Пример убрали и из справки"))
        for issue_id, decisions, explanations in (("sec-1", [], ["Токен отозван"]),
                                                  ("sec-2", ["Ключ вымышленный"], ["Пример убрали и из справки"])):
            shown = self.store.issue_history("explained", issue_id, for_auditor=True)
            self.assertEqual([[event["details"]["reason"] for event in shown[words]]
                              for words in ("owner_decisions", "owner_explanations")], [decisions, explanations])
        prompt = self.store.next_prompt("explained")
        self.assertIn("| sec-1 (affects text — by the agent's word; ", prompt)
        self.assertIn("| sec-2 (affects text — set by the owner; ", prompt)
        self.assertEqual(dump(self.db), before)  # прежние записи только читаются иначе
        confirmed = self.store.set_issue_type("explained", "sec-1", "text", "Сверил: в коде токена нет", confirm=True)
        self.assertEqual((confirmed["concerns_reason"], confirmed["owner_explanation"]),
                         ("Сверил: в коде токена нет", "Токен отозван"))

    def test_answer_to_a_prompt_of_031_is_still_accepted(self):
        accepted = self.store.apply_result({
            "type": "final_acceptance", "project_id": "explained", "mission_id": "explained-1",
            "step_id": "step-6-aae4547051a74dbb", "decision": "accept",
            "card_reviews": [{"card_id": "report", "result": "confirmed", "basis": "Сверен с кодом"}],
            "remarks": [], "critical_security_issues": []})
        self.assertEqual((accepted["applied"], accepted["status"]), (True, "completed"))

    def test_owner_is_told_about_the_record_that_031_lost(self):
        # Владельцу status и предупреждения приходят по-русски, промпт агента — по-английски.
        lost = ("Владелец указал, что она есть и в тексте, но записи об этом нет, и проверки никто не потребует. "
                "Вернёт запись команда issue-type с --concerns both")
        lost_en = ("The owner said it is also in the text, but there is no record of that, and "
                   "no check will be required. The issue-type command with --concerns both "
                   "restores the record")
        self.assertEqual([self.issue("lost", number)["note"] for number in (1, 2)], [lost, lost])
        closed = self.store.apply_result(fill(self.store.next_prompt("lost")))
        self.assertEqual(closed["closed_security_issues"], ["sec-1", "sec-2"])
        for issue_id in ("sec-1", "sec-2"):
            self.assertIn(f"{issue_id}: Закрыта. {lost}.", closed["warning"])
        returned = self.store.set_issue_type("lost", "sec-1", "both", "Ключ был и в отчёте")
        self.assertEqual((returned["added_issue"]["id"], returned["added_issue"]["concerns"]), ("sec-3", "text"))
        self.assertEqual([self.issue("lost", number)["note"] for number in (1, 2, 3)], [None] * 3)
        with self.assertRaisesRegex(ValidationError, "sec-3"):
            self.store.apply_result(fill(self.store.next_prompt("lost")))

    def test_auditor_is_warned_about_the_lost_record_while_it_is_open(self):
        """Пока запись с потерянной областью открыта, аудитор обязан видеть предупреждение в промпте."""
        # Владельцу status и предупреждения приходят по-русски, промпт агента — по-английски.
        lost = ("Владелец указал, что она есть и в тексте, но записи об этом нет, и проверки никто не потребует. "
                "Вернёт запись команда issue-type с --concerns both")
        lost_en = ("The owner said it is also in the text, but there is no record of that, and "
                   "no check will be required. The issue-type command with --concerns both "
                   "restores the record")
        self.assertEqual([self.issue("lost", number)["status"] for number in (1, 2)], ["open"] * 2)
        prompt = self.store.next_prompt("lost")
        self.assertTrue(prompt.startswith("Role: independent Auditor"))
        for number in (1, 2):
            with self.subTest(issue=f"sec-{number}"):
                self.assertIn(f"| sec-{number}, warning: {lost_en}\n", prompt)
        # обычные закрытые проблемы не меняются: у них по-прежнему основание закрытия, а не «предупреждение»
        closed = self.store.next_prompt("explained")
        self.assertIn("| sec-1. Closed (", closed)
        self.assertNotIn("warning", closed)


class TestMigration(AnyMigration, TempDirTestCase):
    SQL, STATE, JOURNAL = LEGACY_SQL, database.LEGACY, "WAL"  # WAL — как у настоящей базы 0.1.0

    def test_migration_keeps_every_row_and_a_backup(self):
        old = {table: self.rows(self.db, table) for table in
               ("projects", "settings", "missions", "events", "applied_results")}
        report = database.migrate(self.db)
        self.assertEqual((report["migrated"], report["stopped_missions"]), (True, ["m-active"]))
        self.assertEqual(dump(report["backup"]), self.original)
        self.assertEqual(sorted(files_in(self.dir)), sorted([self.db.name, os.path.basename(report["backup"])]))
        for table, rows in old.items():
            for before, after in zip(rows, self.rows(self.db, table)):
                changed = {name for name in before if before[name] != after[name]}
                allowed = {"status", "stage", "paused", "updated_at"} if before.get("id") == "m-active" else set()
                self.assertLessEqual(changed, allowed)
        added = self.rows(self.db, "events")[len(old["events"]):]
        self.assertEqual([event["event_type"] for event in added], ["stopped_by_migration"])

        store = Store(self.db)
        self.assertEqual(store.status("legacy-done")["mission"]["status"], "completed")
        self.assertEqual(store.status("legacy-active")["mission"]["stop_kind"], "migrated")
        self.assertEqual(len(store.history("legacy-active")), 8)
        store.new_mission("legacy-active", "Продолжить", BASE, "m-new")
        self.assertTrue(store.apply_result(fill(store.next_prompt("legacy-active")))["applied"])
        self.assertFalse(database.migrate(self.db)["migrated"])

    def test_what_010_kept_outside_the_history_is_within_the_owners_reach(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE missions SET pending_summary = 'ОПРАВДАНИЕ исполнителя' WHERE id = 'm-active'")
        database.migrate(self.db)
        store = Store(self.db)
        mission = self.rows(self.db, "missions")[1]
        self.assertEqual(mission["id"], "m-active")
        for for_auditor, shown in (
                (False, {"summary": "ОПРАВДАНИЕ исполнителя", "files_changed": ["widget.py"]}),
                (True, {"hidden_from_auditor": ["summary", "files_changed"]})):
            with self.subTest(for_auditor=for_auditor):
                events = {event["event_type"]: event
                          for event in store.history("legacy-active", for_auditor=for_auditor)}
                self.assertEqual(events["stopped_by_migration"]["unchecked_result"],
                                 {"sha": mission["pending_sha"], **shown})
                self.assertEqual(events["mission_proposal_applied"]["cards"][0]["criteria"], ["Есть тест"])
        self.assertNotIn("unchecked_result", str(store.history("legacy-done")))  # проверенный результат 0.1.0 стёрла
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE missions SET pending_summary = NULL WHERE id = 'm-active'")
        self.assertNotIn("unchecked_result", str(store.history("legacy-active")))  # исполнитель ещё не ответил
        store.new_mission("legacy-active", "Продолжить", BASE)
        while store.status("legacy-active")["mission"]["status"] == "active":  # агенты объяснений не получают
            prompt = store.next_prompt("legacy-active")
            self.assertNotIn("ОПРАВДАНИЕ", prompt)
            store.apply_result(fill(prompt))

    def test_pause_mark_of_a_finished_legacy_mission_does_not_mislead(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE missions SET paused = 1")
            conn.execute("UPDATE missions SET status = 'stopped', stage = 'stopped' WHERE id = 'm-active'")
        database.migrate(self.db)
        store = Store(self.db)
        for project, stage, text in (("legacy-done", "completed", "Миссия завершена"),
                                     ("legacy-active", "stopped", "Миссия остановлена")):
            with self.subTest(stage=stage):
                status = store.status(project)
                self.assertEqual((status["mission"]["stage"], status["mission"]["paused"]), (stage, False))
                self.assertIn(text, status["next_action"])
                self.assertNotIn("resume", status["next_action"])
                self.assertRaises(StateError, store.resume, project)
                store.new_mission(project, "Продолжить", BASE)  # названная команда действительно доступна
        self.assertEqual([row["paused"] for row in self.rows(self.db, "missions")], [1, 1, 0, 0])  # данные прежние

    def test_changes_left_in_the_journal_by_a_crash_are_kept(self):
        crashed = self.dir / "crashed.db"
        with closing(sqlite3.connect(self.db)) as conn:
            with conn:
                conn.execute("INSERT INTO projects VALUES ('in-wal', 'Из журнала', ?, '')", (REPO,))
            for suffix in ("", "-wal"):  # пока база открыта, её файлы такие же, как после сбоя
                shutil.copy(f"{self.db}{suffix}", f"{crashed}{suffix}")
        self.assertNotIn("Из журнала".encode(), crashed.read_bytes())
        report = database.migrate(crashed)
        self.assertEqual(Store(crashed).get_project("in-wal")["name"], "Из журнала")
        self.assertIn("Из журнала", "\n".join(dump(report["backup"])))

    def test_tables_still_in_the_journal_are_refused_with_advice(self):
        # 0.1.0 убили раньше, чем SQLite впервые перенесла журнал: в самом файле таблиц ещё нет.
        crashed = self.dir / "crashed.db"
        with closing(sqlite3.connect(self.dir / "fresh.db")) as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(LEGACY_SQL)
            for suffix in ("", "-wal"):
                shutil.copy(self.dir / f"fresh.db{suffix}", f"{crashed}{suffix}")
        before = files_in(self.dir)
        with self.assertRaisesRegex(DatabaseFileError, "-wal.*project-list версии 0.1.0"):
            database.migrate(crashed)
        self.assertEqual(files_in(self.dir), before)
        with closing(sqlite3.connect(crashed)) as conn:  # то же делает любая команда 0.1.0
            conn.execute("SELECT * FROM projects").fetchall()
        self.assertTrue(database.migrate(crashed)["migrated"])

    def test_failed_migration_leaves_data_as_it_was(self):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("CREATE TRIGGER failure BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT, 'сбой'); END")
        original = dump(self.db)
        with self.assertRaisesRegex(DatabaseFileError, "сбой"):
            database.migrate(self.db)
        self.assertEqual(dump(self.db), original)
        self.assertEqual(database.inspect(self.db), database.LEGACY)

    def test_mission_added_by_old_version_can_be_stopped(self):
        database.migrate(self.db)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("INSERT INTO missions (id, project_id, status, stage, created_at, updated_at)"
                         " VALUES ('m-old', 'legacy-done', 'active', 'mission_proposal', '', '')")
        store = Store(self.db)
        with self.assertRaisesRegex(StateError, "stop"):
            store.next_prompt("legacy-done")
        store.stop_mission("legacy-done", "Создана старой версией")
        store.new_mission("legacy-done", "Продолжить", BASE)


class TestAtomicity(StoreTestCase):
    def test_schema_itself_forbids_a_second_active_mission(self):
        self.start()
        with closing(sqlite3.connect(self.db)) as conn, self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO missions (id, project_id, status, stage, created_at, updated_at)"
                         " VALUES ('second', 'proj-a', 'active', 'mission_proposal', '', '')")

    def test_failed_write_rolls_back_the_whole_operation(self):
        self.start()
        answer = self.answer()
        operations = {
            "apply": lambda: self.store.apply_result(answer),
            "pause": lambda: self.store.pause("proj-a"),
            "stop": lambda: self.store.stop_mission("proj-a", "Причина"),
            "project-create": lambda: self.store.create_project("Второй", REPO, "proj-b"),
            "label-set": lambda: self.store.set_session_label("proj-a", "executor", label="ORC-EXE-01"),
        }
        for moment in ("INSERT ON events", "UPDATE ON missions", "INSERT ON steps", "INSERT ON answers"):
            with closing(sqlite3.connect(self.db)) as conn:
                conn.execute(f"CREATE TRIGGER failure BEFORE {moment} BEGIN SELECT RAISE(ABORT, 'сбой записи'); END")
            for name in operations if moment == "INSERT ON events" else ("apply",):
                with self.subTest(moment=moment, operation=name):
                    self.assert_refused(operations[name], "сбой записи", DatabaseFileError)
            with closing(sqlite3.connect(self.db)) as conn:
                conn.execute("DROP TRIGGER failure")
        self.assertTrue(self.store.apply_result(answer)["applied"])

    def test_busy_database_is_a_safe_refusal(self):
        self.start()
        answer = self.answer()
        impatient = Store(self.db, busy_timeout_ms=50)
        # Писатель не даёт начать запись, читатель — завершить её.
        for lock in ("BEGIN IMMEDIATE", "BEGIN"):
            with self.subTest(lock=lock), closing(sqlite3.connect(self.db, isolation_level=None)) as other:
                other.execute(lock)
                other.execute("SELECT * FROM projects").fetchall()
                self.assert_refused(lambda: impatient.apply_result(answer), "занята", ConcurrencyError)
        self.assertTrue(impatient.apply_result(answer)["applied"])

    @unittest.skipIf(resource is None, "нужен предел размера файла POSIX")
    def test_failed_commit_is_reported_as_unconfirmed(self):
        self.start()
        answer = self.answer(summary="я" * 100_000)
        limits = resource.getrlimit(resource.RLIMIT_FSIZE)
        self.addCleanup(resource.setrlimit, resource.RLIMIT_FSIZE, limits)
        resource.setrlimit(resource.RLIMIT_FSIZE, (self.db.stat().st_size, limits[1]))  # как полный диск
        self.assert_refused(lambda: self.store.apply_result(answer), "не подтвердила запись", UnconfirmedWriteError)
        resource.setrlimit(resource.RLIMIT_FSIZE, limits)
        self.assertTrue(self.store.apply_result(answer)["applied"])

    @unittest.skipIf(os.name != "nt" and os.geteuid() == 0, "root может писать и в файл только для чтения")
    def test_read_only_database_is_refused(self):
        self.start()
        self.db.chmod(0o444)
        self.assert_refused(lambda: self.store.pause("proj-a"), "readonly", DatabaseFileError)
        self.assertEqual(self.stage(), "awaiting_executor")


class TestMigrationFromSchema6(TempDirTestCase):
    """База схемы 6 (фазы, без реестра миноров): migrate добавляет minor_remarks,
    данные целы, старая база до migrate программой не используется."""

    def setUp(self):
        super().setUp()
        self.assertTrue(database.initialize(self.db))
        store = Store(self.db)
        store.create_project("Проект", REPO, "proj-a")
        store.new_mission("proj-a", "Цель", BASE, "mission-a")
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("DROP TABLE IF EXISTS skill_candidates")
            conn.execute("DROP TABLE IF EXISTS skills")
            conn.execute("DROP TABLE minor_remarks")
            conn.execute("DROP TABLE IF EXISTS project_roles")
            conn.execute("PRAGMA user_version = 6")
            conn.commit()

    def test_schema6_requires_migrate_then_reads(self):
        self.assertEqual(database.inspect(self.db), database.PREVIOUS6)
        with self.assertRaisesRegex(DatabaseFileError, "migrate"):
            database.require_current(self.db)

        def rows(table):
            with closing(sqlite3.connect(self.db)) as conn:
                return conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()

        projects, missions = rows("projects"), rows("missions")
        report = database.migrate(self.db)
        self.assertTrue(report["migrated"])
        self.assertEqual(database.inspect(self.db), database.CURRENT)
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], database.SCHEMA_VERSION)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM minor_remarks").fetchone()[0], 0)
        # Миграция только добавила таблицу: прежние данные не тронуты.
        self.assertEqual((rows("projects"), rows("missions")), (projects, missions))
        store = Store(self.db)
        self.assertEqual(store.status("proj-a")["mission"]["open_minors"], 0)
        self.assertEqual(database.migrate(self.db), {"migrated": False, "database": str(self.db)})


if __name__ == "__main__":
    unittest.main()
