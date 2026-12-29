"""Операторские команды фаз: создание, чтение и неизменяемость гейтов."""

from __future__ import annotations

import json
import sqlite3
import unittest
from contextlib import closing

from arena_orchestrator.database import initialize
from arena_orchestrator.errors import ValidationError
from arena_orchestrator.store import Store
from support import BASE, REPO, TempDirTestCase, dump, run_cli


class TestPhaseCommands(TempDirTestCase):
    def setUp(self):
        super().setUp()
        initialize(self.db)
        self.store = Store(self.db)
        self.store.create_project("Проект", REPO, "proj-a")

    def ok_json(self, *args):
        result = run_cli(self.db, *args)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        return json.loads(result.stdout)

    def refused(self, *args, text):
        result = run_cli(self.db, *args)
        self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn(text, result.stderr)
        return result.stderr

    def gates_file(self, name, value):
        path = self.dir / name
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        return path

    def test_create_status_mission_count_and_event(self):
        path = self.gates_file("phase.json", {
            "id": "phase-a", "name": "Phase A", "gates_version": 1,
            "gates": [{"id": "G1", "criterion": "tests pass"}],
        })
        created = self.ok_json("phase-create", "--project", "proj-a", "--file", path)
        self.assertEqual(created["id"], "phase-a")
        self.assertEqual(created["status"], "open")
        self.assertEqual(created["gates_version"], 1)
        self.assertEqual(created["mission_count"], 0)
        self.assertEqual(created["gates"][0]["id"], "G1")

        self.store.new_mission("proj-a", "Добавить функцию", BASE, "mission-a")
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE missions SET phase_id = 'phase-a' WHERE id = 'mission-a'")
        status = self.ok_json("phase-status", "--project", "proj-a")
        self.assertEqual(status["id"], "phase-a")
        self.assertEqual(status["status"], "open")
        self.assertEqual(status["gates_version"], 1)
        self.assertEqual(status["mission_count"], 1)

        with closing(sqlite3.connect(self.db)) as conn:
            event = conn.execute(
                "SELECT event_type, details_json FROM events WHERE project_id = 'proj-a'"
                " AND event_type = 'phase_created'").fetchone()
        self.assertIsNotNone(event)
        details = json.loads(event[1])
        self.assertEqual(details["phase_id"], "phase-a")
        self.assertEqual(details["gates_version"], 1)

    def test_same_version_with_different_gates_is_refused_without_changes(self):
        original = self.gates_file("original.json", {
            "id": "phase-a", "name": "Phase A", "gates_version": 1,
            "gates": [{"id": "G1", "criterion": "original"}],
        })
        self.ok_json("phase-create", "--project", "proj-a", "--file", original)
        before = dump(self.db)
        before_bytes = self.db.read_bytes()
        changed = self.gates_file("changed.json", {
            "id": "phase-a", "name": "Phase A", "gates_version": 1,
            "gates": [{"id": "G1", "criterion": "changed"}],
        })
        self.refused("phase-create", "--project", "proj-a", "--file", changed, text="gates_version")
        self.assertEqual(dump(self.db), before)
        self.assertEqual(self.db.read_bytes(), before_bytes)
        with closing(sqlite3.connect(self.db)) as conn:
            gates = conn.execute("SELECT gates FROM phases WHERE id = 'phase-a'").fetchone()[0]
            events = conn.execute("SELECT COUNT(*) FROM events WHERE event_type = 'phase_created'").fetchone()[0]
        self.assertEqual(json.loads(gates)[0]["criterion"], "original")
        self.assertEqual(events, 1)

    def test_retry_without_identity_cannot_create_a_conflicting_phase(self):
        original = self.gates_file("original.json", {
            "id": "phase-a", "name": "Phase A", "gates_version": 1, "gates": [{"id": "G1"}],
        })
        self.ok_json("phase-create", "--project", "proj-a", "--file", original)
        before = dump(self.db)
        changed = self.gates_file("changed.json", {
            "gates_version": 1, "gates": [{"id": "G2"}],
        })
        self.refused("phase-create", "--project", "proj-a", "--file", changed, text="gates_version")
        self.assertEqual(dump(self.db), before)

    def test_identical_retry_is_idempotent(self):
        path = self.gates_file("phase.json", {
            "id": "phase-a", "name": "Phase A", "gates_version": 1, "gates": [{"id": "G1"}],
        })
        first = self.ok_json("phase-create", "--project", "proj-a", "--file", path)
        before = dump(self.db)
        second = self.ok_json("phase-create", "--project", "proj-a", "--file", path)
        self.assertEqual(second["id"], first["id"])
        self.assertEqual(dump(self.db), before)

    def test_malformed_json_and_bad_field_leave_database_unchanged(self):
        before = dump(self.db)
        before_bytes = self.db.read_bytes()
        malformed = self.dir / "malformed.json"
        malformed.write_text('{"gates": [\n  {"id": "G1",}\n]}', encoding="utf-8")
        error = self.refused("phase-create", "--project", "proj-a", "--file", malformed, text="строка")
        self.assertIn("столбец", error)
        self.assertEqual(dump(self.db), before)
        self.assertEqual(self.db.read_bytes(), before_bytes)

        bad_field = self.gates_file("bad-field.json", {"gates": "not-a-list"})
        error = self.refused("phase-create", "--project", "proj-a", "--file", bad_field, text="gates")
        self.assertIn("список", error)
        self.assertEqual(dump(self.db), before)
        self.assertEqual(self.db.read_bytes(), before_bytes)

    def test_new_version_preserves_old_gates_and_supersedes_open_phase(self):
        first = self.gates_file("first.json", {
            "id": "phase-a", "name": "Phase A", "gates_version": 1, "gates": [{"id": "G1"}],
        })
        second = self.gates_file("second.json", {
            "id": "phase-b", "name": "Phase A", "gates_version": 2, "gates": [{"id": "G2"}],
        })
        self.ok_json("phase-create", "--project", "proj-a", "--file", first)
        created = self.ok_json("phase-create", "--project", "proj-a", "--file", second)
        self.assertEqual(created["status"], "open")
        self.assertEqual(created["gates_version"], 2)
        with closing(sqlite3.connect(self.db)) as conn:
            rows = conn.execute("SELECT id, gates, status FROM phases ORDER BY rowid").fetchall()
        self.assertEqual(json.loads(rows[0][1]), [{"id": "G1"}])
        self.assertEqual(rows[0][2], "superseded")
        self.assertEqual(rows[1][2], "open")

    def test_distinct_phase_can_start_at_version_one(self):
        first = self.gates_file("first.json", {
            "id": "phase-a", "name": "Phase A", "gates_version": 1, "gates": [{"id": "G1"}],
        })
        second = self.gates_file("second.json", {
            "id": "phase-b", "name": "Phase B", "gates_version": 1, "gates": [{"id": "G2"}],
        })
        self.ok_json("phase-create", "--project", "proj-a", "--file", first)
        created = self.ok_json("phase-create", "--project", "proj-a", "--file", second)
        self.assertEqual(created["gates_version"], 1)
        with closing(sqlite3.connect(self.db)) as conn:
            rows = conn.execute("SELECT id, gates, status FROM phases ORDER BY rowid").fetchall()
        self.assertEqual(json.loads(rows[0][1]), [{"id": "G1"}])
        self.assertEqual(rows[0][2], "superseded")
        self.assertEqual(rows[1][2], "open")

    def test_gate_list_shorthand_starts_at_version_one(self):
        path = self.gates_file("list.json", [{"id": "G1"}])
        created = self.ok_json("phase-create", "--project", "proj-a", "--file", path)
        self.assertEqual(created["gates_version"], 1)
        self.assertEqual(created["gates"], [{"id": "G1"}])

    def test_new_mission_binds_phase_and_rejects_unknown_or_foreign_phase(self):
        self.store.create_phase("proj-a", {
            "id": "phase-a", "name": "Phase A", "gates_version": 1, "gates": [{"id": "G1"}],
        })
        self.store.create_project("Другой проект", REPO, "proj-b")
        self.store.create_phase("proj-b", {
            "id": "phase-b", "name": "Phase B", "gates_version": 1, "gates": [{"id": "G2"}],
        })
        for phase_id, message in (("missing", "не найдена"), ("phase-b", "принадлежит")):
            before = dump(self.db)
            with self.subTest(phase_id=phase_id):
                with self.assertRaises(ValidationError) as caught:
                    self.store.new_mission("proj-a", "Цель", BASE, "mission-a", phase_id=phase_id)
                self.assertIn(message, str(caught.exception))
                self.assertEqual(dump(self.db), before)

        started = self.ok_json(
            "new-mission", "--project", "proj-a", "--goal", "Цель", "--base-sha", BASE,
            "--id", "mission-a", "--phase-id", "phase-a")
        self.assertEqual(started["phase_id"], "phase-a")
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(
                conn.execute("SELECT phase_id FROM missions WHERE id = 'mission-a'").fetchone()[0], "phase-a")

    def test_phase_close_refuses_active_mission_and_closes_after_completion(self):
        self.store.create_phase("proj-a", {
            "id": "phase-a", "name": "Phase A", "gates_version": 1, "gates": [{"id": "G1"}],
        })
        self.ok_json(
            "new-mission", "--project", "proj-a", "--goal", "Цель", "--base-sha", BASE,
            "--id", "mission-a", "--phase", "phase-a")

        before = dump(self.db)
        self.refused(
            "phase-close", "--project", "proj-a", "--phase-id", "phase-a", "--confirm",
            text="активна миссия mission-a")
        self.assertEqual(dump(self.db), before)
        self.refused(
            "phase-close", "--project", "proj-a", "--phase-id", "phase-a", text="--confirm")
        self.assertEqual(dump(self.db), before)

        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE missions SET status = 'completed' WHERE id = 'mission-a'")
        closed = self.ok_json(
            "phase-close", "--project", "proj-a", "--phase-id", "phase-a", "--confirm",
            "--reason", "Гейты проверены")
        self.assertEqual(closed["status"], "closed")
        self.assertEqual(closed["mission_count"], 1)
        with closing(sqlite3.connect(self.db)) as conn:
            event = conn.execute(
                "SELECT details_json FROM events WHERE event_type = 'phase_closed'").fetchone()
        self.assertEqual(json.loads(event[0])["phase_id"], "phase-a")
        self.assertEqual(json.loads(event[0])["reason"], "Гейты проверены")


if __name__ == "__main__":
    unittest.main()
