"""Необязательный блок phase в mission_proposal: атомарность и совместимость."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from arena_orchestrator.database import initialize
from arena_orchestrator.errors import StateError, ValidationError
from arena_orchestrator.store import Store
from support import BASE, REPO, StoreTestCase, card, dump, fill, template_of


def phase(phase_id="phase-a", name="Phase A", version=1, gate="G1"):
    return {
        "id": phase_id,
        "name": name,
        "gates_version": version,
        "gates": [{"id": gate, "criterion": f"criterion {gate}"}],
    }


class TestPhaseProposal(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")

    def start(self, *, parallel=False, mission="mission-a"):
        self.store.new_mission("proj-a", "Цель", BASE, mission, parallel=parallel)

    def answer(self, specification=None):
        return fill(self.store.next_prompt("proj-a"), cards=[card()], phase=specification)

    def rows(self, sql):
        with closing(sqlite3.connect(self.db)) as conn:
            return conn.execute(sql).fetchall()

    def test_reviewer_prompt_documents_the_optional_block(self):
        self.start()
        prompt = self.store.next_prompt("proj-a")
        self.assertIsNone(template_of(prompt)["phase"])
        self.assertIn("Optional phase block", prompt)
        self.assertIn("one transaction", prompt)

    def test_phase_and_cards_are_applied_together(self):
        self.start()
        applied = self.store.apply_result(self.answer(phase()))

        self.assertTrue(applied["applied"])
        self.assertEqual(applied["phase_id"], "phase-a")
        self.assertEqual(self.rows("SELECT phase_id FROM missions WHERE id = 'mission-a'"), [("phase-a",)])
        self.assertEqual(self.rows("SELECT id, status FROM phases"), [("phase-a", "open")])
        cards = json.loads(self.rows("SELECT cards_json FROM missions WHERE id = 'mission-a'")[0][0])
        self.assertEqual([item["id"] for item in cards], ["card-1"])
        event = self.rows(
            "SELECT details_json FROM events WHERE event_type = 'mission_proposal_applied'")
        self.assertEqual(json.loads(event[0][0])["phase_id"], "phase-a")

    def test_second_proposal_phase_supersedes_open_phase(self):
        self.start()
        self.store.apply_result(self.answer(phase()))
        self.store.stop_mission("proj-a", "Первая фаза проверена")
        self.start(mission="mission-b")
        self.store.apply_result(self.answer(phase("phase-b", "Phase B", 2, "G2")))

        self.assertEqual(
            self.rows("SELECT id, status FROM phases ORDER BY rowid"),
            [("phase-a", "superseded"), ("phase-b", "open")],
        )
        self.assertEqual(
            self.rows("SELECT id, phase_id FROM missions ORDER BY rowid"),
            [("mission-a", "phase-a"), ("mission-b", "phase-b")],
        )

    def test_missing_or_null_phase_keeps_phase_id_null(self):
        for omit in (False, True):
            with self.subTest(omit=omit), tempfile.TemporaryDirectory() as directory:
                # Каждый вариант получает новую базу, чтобы не зависеть от
                # предыдущего применённого proposal.
                db = Path(directory) / "orch.db"
                initialize(db)
                store = Store(db)
                store.create_project("Проект", REPO, "proj-a")
                store.new_mission("proj-a", "Цель", BASE, "mission-a")
                answer = fill(store.next_prompt("proj-a"), cards=[card()], phase=None)
                if omit:
                    answer.pop("phase")
                applied = store.apply_result(answer)
                self.assertIsNone(applied["phase_id"])
                with closing(sqlite3.connect(db)) as conn:
                    self.assertIsNone(conn.execute(
                        "SELECT phase_id FROM missions WHERE id = 'mission-a'").fetchone()[0])
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM phases").fetchone()[0], 0)

    def test_gates_version_conflict_rolls_back_entire_proposal(self):
        self.store.create_phase("proj-a", phase())
        self.start()
        before = dump(self.db)
        changed = phase(gate="G2")
        self.assert_answer_refused(self.answer(changed), "gates_version", StateError)
        self.assertEqual(dump(self.db), before)
        self.assertEqual(self.rows("SELECT status FROM steps WHERE mission_id = 'mission-a'"), [("open",)])
        self.assertEqual(self.rows("SELECT cards_json FROM missions WHERE id = 'mission-a'"), [(None,)])

    def test_unknown_phase_field_is_refused_without_changes(self):
        self.start()
        before = dump(self.db)
        bad = {**phase(), "unexpected": True}
        self.assert_answer_refused(self.answer(bad), "phase", ValidationError)
        self.assertEqual(dump(self.db), before)

    def test_parallel_proposal_registers_phase_and_ready_cards(self):
        self.start(parallel=True)
        applied = self.store.apply_result(self.answer(phase()))

        self.assertEqual(applied["phase_id"], "phase-a")
        self.assertEqual(len(applied["open_steps"]), 1)
        self.assertEqual(applied["open_steps"][0]["card_id"], "card-1")
        self.assertEqual(self.rows("SELECT phase_id FROM missions"), [("phase-a",)])

    def test_prebound_mission_keeps_phase_when_proposal_has_no_phase(self):
        self.store.create_phase("proj-a", phase())
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a", phase_id="phase-a")
        applied = self.store.apply_result(self.answer())

        self.assertTrue(applied["applied"])
        self.assertEqual(self.rows("SELECT phase_id FROM missions WHERE id = 'mission-a'"), [("phase-a",)])
        self.assertEqual(applied["phase_id"], "phase-a")


if __name__ == "__main__":
    unittest.main()
