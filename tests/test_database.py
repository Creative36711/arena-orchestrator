"""Файл базы: чужие и повреждённые файлы, миграция, откат и занятость."""

from __future__ import annotations

import os
import shutil
import sqlite3
import unittest
from contextlib import closing
from unittest import mock

from arena_orchestrator import database
from arena_orchestrator.errors import ConcurrencyError, DatabaseFileError, StateError, UnconfirmedWriteError
from arena_orchestrator.store import Store
from support import BASE, LEGACY_SQL, REPO, ROOT, StoreTestCase, TempDirTestCase, dump, files_in, fill

try:
    import resource
except ImportError:  # Windows
    resource = None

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


class TestMigration(TempDirTestCase):
    def setUp(self):
        super().setUp()
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript(LEGACY_SQL)
            conn.execute("PRAGMA journal_mode = WAL")  # как у настоящей базы 0.1.0
        self.original = dump(self.db)

    def rows(self, path, table):
        with closing(sqlite3.connect(path)) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]

    def test_legacy_database_is_used_only_after_migrate(self):
        before = files_in(self.dir)
        operations = {name: action for name, action in EVERY_OPERATION.items() if name != "migrate"}
        for name, operation in {**operations, "init": lambda store: database.initialize(store.path)}.items():
            with self.subTest(operation=name), self.assertRaisesRegex(DatabaseFileError, "migrate"):
                operation(Store(self.db))
        self.assertEqual(files_in(self.dir), before)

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
                self.assertEqual(database.inspect(self.db), database.LEGACY)
                self.assertEqual(dump(self.db), self.original)
        self.assertTrue(database.migrate(self.db)["migrated"])

    def test_failed_migration_leaves_data_as_it_was(self):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("CREATE TRIGGER failure BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT, 'сбой'); END")
        original = dump(self.db)
        with self.assertRaisesRegex(DatabaseFileError, "сбой"):
            database.migrate(self.db)
        self.assertEqual(dump(self.db), original)
        self.assertEqual(database.inspect(self.db), database.LEGACY)

    def test_database_in_use_is_not_migrated(self):
        self.addCleanup(setattr, database, "BUSY_TIMEOUT_MS", database.BUSY_TIMEOUT_MS)
        database.BUSY_TIMEOUT_MS = 50
        with closing(sqlite3.connect(self.db)) as other:
            other.execute("SELECT * FROM projects").fetchone()
            with self.assertRaises(ConcurrencyError):
                database.migrate(self.db)
        self.assertEqual(dump(self.db), self.original)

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


if __name__ == "__main__":
    unittest.main()
