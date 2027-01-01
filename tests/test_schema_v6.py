"""Текущая схема базы: фазы (схема 6), реестр минорных замечаний (схема 7)
и реестр ролей проекта (схема 8)."""

from __future__ import annotations

import sqlite3
import unittest
from contextlib import closing

from arena_orchestrator import database
from arena_orchestrator.store import Store
from support import BASE, REPO, StoreTestCase, TempDirTestCase, dump


class TestFreshCurrentSchema(TempDirTestCase):
    def test_fresh_database_has_current_schema_and_four_phase_statuses(self):
        self.assertTrue(database.initialize(self.db))
        self.assertEqual(database.SCHEMA_VERSION, 9)
        self.assertEqual(database.inspect(self.db), database.CURRENT)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], database.SCHEMA_VERSION)
            phase_columns = {row[1]: row for row in conn.execute("PRAGMA table_info(phases)")}
            mission_columns = {row[1]: row for row in conn.execute("PRAGMA table_info(missions)")}
            project_columns = {row[1]: row for row in conn.execute("PRAGMA table_info(projects)")}
            self.assertEqual(set(phase_columns), {"id", "project_id", "name", "gates", "gates_version", "status"})
            self.assertEqual(mission_columns["phase_id"][3], 0)  # nullable
            self.assertEqual(project_columns["operator_note"][3], 0)  # nullable
            conn.execute("INSERT INTO projects (id, name, repo_url, created_at) VALUES ('p', 'P', ?, 't')", (REPO,))
            for status in ("open", "closed", "blocked", "superseded"):
                conn.execute(
                    "INSERT INTO phases (id, project_id, name, gates, gates_version, status)"
                    " VALUES (?, 'p', 'Phase', '[{\"gate\": \"tests\"}]', 1, ?)", (status, status))
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO phases (id, project_id, name, gates, gates_version, status)"
                    " VALUES ('bad', 'p', 'Phase', '[]', 1, 'unknown')")


class TestPhaseLessMission(StoreTestCase):
    def test_null_phase_id_reads_and_completes(self):
        self.start()
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertIsNone(conn.execute("SELECT phase_id FROM missions WHERE id = 'mission-a'").fetchone()[0])
        for _ in range(20):
            if self.store.status("proj-a")["mission"]["status"] == "completed":
                break
            self.apply()
        else:
            self.fail("Миссия без фазы не завершилась")
        self.assertEqual(self.store.status("proj-a")["mission"]["status"], "completed")
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertIsNone(conn.execute("SELECT phase_id FROM missions WHERE id = 'mission-a'").fetchone()[0])


class TestSchema5Migration(TempDirTestCase):
    def test_v5_fixture_migrates_without_losing_rows(self):
        database.initialize(self.db)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                conn.execute(
                    "INSERT INTO projects (id, name, repo_url, repo_folder, host_name, access_mode, created_at)"
                    " VALUES ('p', 'Project', ?, 'folder', 'host', 'direct', 'created')", (REPO,))
                conn.execute(
                    "INSERT INTO missions (id, project_id, owner_goal, base_sha, execution_mode, status, stage,"
                    " created_at, updated_at) VALUES ('m', 'p', 'goal', ?, 'sequential', 'completed', 'completed',"
                    " 'created', 'updated')", (BASE,))
                # Получить fixture схемы 5 из текущей базы: убрать объекты схем 6, 7, 8 и 9.
                conn.execute("DROP TABLE minor_remarks")
                conn.execute("DROP TABLE IF EXISTS project_roles")
                conn.execute("DROP TABLE IF EXISTS skill_candidates")
                conn.execute("DROP TABLE IF EXISTS skills")
                conn.execute("ALTER TABLE missions DROP COLUMN phase_id")
                conn.execute("DROP TABLE phases")
                conn.execute("ALTER TABLE projects DROP COLUMN operator_note")
                conn.execute("PRAGMA user_version = 5")
            original = {table: [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]
                        for table in ("projects", "missions")}
        before_dump = dump(self.db)
        self.assertEqual(database.inspect(self.db), database.PREVIOUS5)

        report = database.migrate(self.db)
        self.assertTrue(report["migrated"])
        self.assertEqual(dump(report["backup"]), before_dump)
        self.assertEqual(database.inspect(self.db), database.CURRENT)
        self.assertEqual(Store(self.db).get_project("p")["name"], "Project")
        with closing(sqlite3.connect(self.db)) as conn:
            conn.row_factory = sqlite3.Row
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], database.SCHEMA_VERSION)
            self.assertIsNotNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'phases'").fetchone())
            self.assertIsNotNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'minor_remarks'").fetchone())
            self.assertIsNotNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'skill_candidates'").fetchone())
            self.assertIsNotNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'skills'").fetchone())
            for table, rows in original.items():
                current = [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]
                self.assertEqual(len(current), len(rows))
                for before, after in zip(rows, current):
                    for key, value in before.items():
                        self.assertEqual(after[key], value)
                    self.assertIsNone(after["phase_id"] if table == "missions" else after["operator_note"])


if __name__ == "__main__":
    unittest.main()
