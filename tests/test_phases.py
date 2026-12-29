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

    def mark_gates(self, results, name="gate-results.json", phase="phase-a"):
        path = self.gates_file(name, results)
        return self.ok_json(
            "phase-gate-status", "--project", "proj-a", "--phase", phase, "--file", path)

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
        before_bytes = self.db.read_bytes()
        self.refused(
            "phase-close", "--project", "proj-a", "--phase-id", "phase-a", "--confirm",
            text="активна миссия mission-a")
        self.assertEqual(dump(self.db), before)
        self.assertEqual(self.db.read_bytes(), before_bytes)
        self.refused(
            "phase-close", "--project", "proj-a", "--phase-id", "phase-a", text="--confirm")
        self.assertEqual(dump(self.db), before)
        self.assertEqual(self.db.read_bytes(), before_bytes)

        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE missions SET status = 'completed' WHERE id = 'mission-a'")
        recorded = self.mark_gates([{"id": "G1", "status": "green", "basis": "CI и targeted tests passed"}])
        self.assertTrue(recorded["recorded"])
        self.assertEqual(recorded["gate_results"][0]["status"], "green")
        status = self.ok_json("phase-status", "--project", "proj-a")
        self.assertEqual(status["gate_results"][0]["basis"], "CI и targeted tests passed")
        closed = self.ok_json(
            "phase-close", "--project", "proj-a", "--phase-id", "phase-a", "--confirm",
            "--reason", "Гейты проверены")
        self.assertEqual(closed["status"], "closed")
        self.assertEqual(closed["mission_count"], 1)
        self.assertIn("PHASE-EXIT: phase-a", closed["phase_exit"])
        self.assertIn("G1: green", closed["phase_exit"])
        self.assertIn("External phase auditor: not invoked", closed["phase_exit"])
        with closing(sqlite3.connect(self.db)) as conn:
            event = conn.execute(
                "SELECT details_json FROM events WHERE event_type = 'phase_closed'").fetchone()
            gates = conn.execute("SELECT gates FROM phases WHERE id = 'phase-a'").fetchone()[0]
        details = json.loads(event[0])
        self.assertEqual(details["phase_id"], "phase-a")
        self.assertEqual(details["reason"], "Гейты проверены")
        self.assertEqual(details["phase_exit"], closed["phase_exit"])
        self.assertEqual(json.loads(gates), [{"id": "G1"}])

    def test_phase_close_rejects_missing_and_non_green_gate_results(self):
        self.store.create_phase("proj-a", {
            "id": "phase-a", "name": "Phase A", "gates_version": 1,
            "gates": [{"id": "G1"}, {"id": "G2"}],
        })
        before = dump(self.db)
        self.refused(
            "phase-close", "--project", "proj-a", "--phase", "phase-a", "--confirm",
            text="G1: результат отсутствует")
        self.assertEqual(dump(self.db), before)

        self.mark_gates([
            {"id": "G1", "status": "green", "basis": "G1 passed"},
            {"id": "G2", "status": "red", "basis": "G2 failed"},
        ])
        before = dump(self.db)
        self.refused(
            "phase-close", "--project", "proj-a", "--phase", "phase-a", "--confirm",
            text="G2: статус red")
        self.assertEqual(dump(self.db), before)

        self.mark_gates([
            {"id": "G1", "status": "green", "basis": "G1 passed"},
            {"id": "G2", "status": "green", "basis": "G2 passed after fix"},
        ], name="gate-results-green.json")
        closed = self.ok_json("phase-close", "--project", "proj-a", "--phase", "phase-a", "--confirm")
        self.assertEqual(closed["status"], "closed")
        self.assertIn("G2: green — G2 passed after fix", closed["phase_exit"])

    def test_gate_status_rejects_invalid_or_incomplete_results_without_changes(self):
        self.store.create_phase("proj-a", {
            "id": "phase-a", "name": "Phase A", "gates_version": 1,
            "gates": [{"id": "G1"}, {"id": "G2"}],
        })
        cases = [
            ("missing.json", [{"id": "G1", "status": "green", "basis": "ok"}], "G2"),
            ("duplicate.json", [
                {"id": "G1", "status": "green", "basis": "one"},
                {"id": "G1", "status": "green", "basis": "two"},
            ], "дубликат"),
            ("unknown.json", [
                {"id": "G1", "status": "green", "basis": "one"},
                {"id": "G2", "status": "green", "basis": "two"},
                {"id": "G3", "status": "green", "basis": "three"},
            ], "G3"),
            ("status.json", [
                {"id": "G1", "status": "unknown", "basis": "one"},
                {"id": "G2", "status": "green", "basis": "two"},
            ], "status"),
            ("basis.json", [
                {"id": "G1", "status": "green", "basis": " "},
                {"id": "G2", "status": "green", "basis": "two"},
            ], "basis"),
        ]
        for name, payload, message in cases:
            with self.subTest(name=name):
                before = dump(self.db)
                before_bytes = self.db.read_bytes()
                path = self.gates_file(name, payload)
                self.refused(
                    "phase-gate-status", "--project", "proj-a", "--phase", "phase-a", "--file", path,
                    text=message)
                self.assertEqual(dump(self.db), before)
                self.assertEqual(self.db.read_bytes(), before_bytes)

    def test_embedded_green_gate_evidence_can_close_without_rewriting_gates(self):
        specification = {
            "id": "phase-a", "name": "Phase A", "gates_version": 1,
            "gates": [{"id": "G1", "status": "green", "basis": "CI evidence"}],
        }
        self.store.create_phase("proj-a", specification)
        closed = self.ok_json("phase-close", "--project", "proj-a", "--phase", "phase-a", "--confirm")
        self.assertEqual(closed["status"], "closed")
        self.assertIn("CI evidence", closed["phase_exit"])
        with closing(sqlite3.connect(self.db)) as conn:
            gates = conn.execute("SELECT gates FROM phases WHERE id = 'phase-a'").fetchone()[0]
        self.assertEqual(json.loads(gates), specification["gates"])


if __name__ == "__main__":
    unittest.main()
