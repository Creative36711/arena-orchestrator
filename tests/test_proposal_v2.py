"""Proposal v2 (карточка 2 Этапа 2): критерии миссии, поля карточек, слой 1.

Валидный v2 принимается и сохраняет поля в cards_json; карточка без
обязательного поля и непокрытый критерий отклоняются с именованной ошибкой,
а база при этом не меняется. Legacy v1 (criteria отсутствует или null)
Продолжает работать по прежним правилам.
"""

from __future__ import annotations

import json
import sqlite3
import unittest
from contextlib import closing

from arena_orchestrator.errors import ValidationError
from support import BASE, REPO, StoreTestCase, card, fill, template_of


def v2_card(card_id="card-1", *, covers=("c1",), code_change=True, **changes):
    parsed = {
        **card(card_id, code_change=code_change),
        "covers": list(covers),
        "negative_case": "Негативный случай: критерий не выполняется — план обязан это показать",
        "allowed_paths": ["arena_orchestrator/answers.py", "tests/test_proposal_v2.py"]
        if code_change else [],
        "context_files": ["docs/process/PLAN.md"],
    }
    parsed.update(changes)
    return parsed


def mission_criteria():
    return [
        {"id": "c1", "text": "Каждая карточка объявляет обязательные поля v2"},
        {"id": "c2", "text": "Непокрытый критерий отклоняется с именованной ошибкой"},
    ]


class TestProposalV2(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")

    def start(self):
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")

    def proposal(self, cards, criteria):
        return fill(self.store.next_prompt("proj-a"), cards=cards, criteria=criteria)

    def stored_cards(self):
        with closing(sqlite3.connect(self.db)) as conn:
            row = conn.execute("SELECT cards_json FROM missions WHERE id = 'mission-a'").fetchone()
        return json.loads(row[0])

    def proposal_event_criteria(self):
        with closing(sqlite3.connect(self.db)) as conn:
            row = conn.execute(
                "SELECT details_json FROM events WHERE event_type = 'mission_proposal_applied'").fetchone()
        return json.loads(row[0]).get("criteria")

    def test_valid_v2_proposal_is_applied_and_stored(self):
        self.start()
        cards = [
            v2_card("card-1", covers=("c1",), commands=["python -m unittest test_proposal_v2"],
                    cost="низкая", risk="низкий"),
            v2_card("card-2", covers=("c2", "c1")),
        ]
        applied = self.store.apply_result(self.proposal(cards, mission_criteria()))

        self.assertTrue(applied["applied"])
        self.assertEqual(self.stage(), "awaiting_executor")
        stored = self.stored_cards()
        self.assertEqual([item["covers"] for item in stored], [["c1"], ["c2", "c1"]])
        self.assertEqual(stored[0]["negative_case"], cards[0]["negative_case"])
        self.assertEqual(stored[0]["allowed_paths"], cards[0]["allowed_paths"])
        self.assertEqual(stored[0]["context_files"], cards[0]["context_files"])
        self.assertEqual(stored[0]["commands"], ["python -m unittest test_proposal_v2"])
        self.assertEqual((stored[0]["cost"], stored[0]["risk"]), ("низкая", "низкий"))
        self.assertEqual(self.proposal_event_criteria(), mission_criteria())

    def test_missing_declared_field_is_refused_without_changes(self):
        self.start()
        incomplete = v2_card("card-1")
        del incomplete["negative_case"]
        payload = self.proposal([incomplete], mission_criteria()[:1])

        self.assert_answer_refused(payload, "negative_case", ValidationError)
        self.assertEqual(self.stage(), "mission_proposal")
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(
                conn.execute("SELECT cards_json FROM missions WHERE id = 'mission-a'").fetchone(), (None,))

    def test_uncovered_criterion_is_refused_by_name_without_changes(self):
        self.start()
        payload = self.proposal([v2_card("card-1", covers=("c1",))], mission_criteria())

        # Именованная ошибка называет непокрытый критерий c2.
        self.assert_answer_refused(payload, "c2", ValidationError)
        self.assertEqual(self.stage(), "mission_proposal")
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(
                conn.execute("SELECT cards_json FROM missions WHERE id = 'mission-a'").fetchone(), (None,))

    def test_legacy_v1_without_criteria_still_applies(self):
        self.start()
        prompt = self.store.next_prompt("proj-a")
        self.assertIsNone(template_of(prompt)["criteria"])
        self.assertIn("Optional mission criteria (proposal v2)", prompt)
        self.assertIn('"covers"', prompt)
        # Минимальная карточка v1 без полей v2 принимается как раньше.
        applied = self.store.apply_result(fill(prompt, cards=[card()]))
        self.assertTrue(applied["applied"])
        self.assertNotIn("covers", self.stored_cards()[0])


if __name__ == "__main__":
    unittest.main()
