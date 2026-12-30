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


class TestReviseCardCoverage(StoreTestCase):
    """Карточка 4 Этапа 2: revise_card перепроверяет критерии миссии целиком.

    Ревизия карточки меняет covers, поэтому одного разбора новой карточки мало:
    после замены в cards_json каждый критерий миссии обязан остаться покрытым,
    а неизвестный id в covers — отказ. Проверка идёт в той же транзакции, что и
    замена cards_json, поэтому неудачная ревизия не меняет базу.
    """

    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")

    def start_v2(self, cards=None, criteria=None):
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        self.store.apply_result(fill(
            self.store.next_prompt("proj-a"),
            cards=cards or [v2_card("card-1", covers=("c1",)), v2_card("card-2", covers=("c2",))],
            criteria=criteria or mission_criteria()))
        self.assertEqual(self.stage(), "awaiting_executor")

    def open_feedback(self):
        """Executor присылает блокирующий feedback — открывается шаг Reviewer."""
        template = template_of(self.store.next_prompt("proj-a"))
        payload = {key: template[key] for key in
                   ("type", "project_id", "mission_id", "step_id", "card_id", "attempt")}
        payload.update(type="executor_feedback", kind="question",
                       message="Какой формат выхода нужен?", blocking=True)
        self.assertTrue(self.store.apply_result(payload)["applied"])
        self.assertEqual(self.stage(), "awaiting_feedback")

    def resolution(self, card):
        template = template_of(self.store.next_prompt("proj-a"))
        self.assertEqual(template["type"], "feedback_resolution")
        return dict(template, resolution="revise_card", answer="Правлю карточку.", card=card)

    def cards_in_db(self):
        with closing(sqlite3.connect(self.db)) as conn:
            row = conn.execute("SELECT cards_json FROM missions WHERE id = 'mission-a'").fetchone()
        return json.loads(row[0])

    def test_revise_card_with_unknown_criterion_is_refused(self):
        self.start_v2()
        self.open_feedback()
        payload = self.resolution(v2_card("card-1", covers=("c999",)))
        before = self.cards_in_db()

        self.assert_answer_refused(payload, "c999", ValidationError)
        self.assertEqual(self.cards_in_db(), before)
        self.assertEqual(self.stage(), "awaiting_feedback")

    def test_revise_card_with_criterion_that_does_not_exist_is_refused(self):
        # Миссия объявила только c1: covers=[c2] — такой критерий не существует.
        self.start_v2(cards=[v2_card("card-1", covers=("c1",))],
                      criteria=mission_criteria()[:1])
        self.open_feedback()
        payload = self.resolution(v2_card("card-1", covers=("c2",)))

        self.assert_answer_refused(payload, "c2", ValidationError)
        self.assertEqual(self.cards_in_db()[0]["covers"], ["c1"])
        self.assertEqual(self.stage(), "awaiting_feedback")

    def test_revise_card_that_drops_mission_coverage_is_refused(self):
        # card-1 покрывает c1, card-2 — c2. Ревизия card-1 на covers=[c2] оставила
        # бы критерий c1 без покрытия, хотя сама новая карточка валидна.
        self.start_v2()
        self.open_feedback()
        payload = self.resolution(v2_card("card-1", covers=("c2",)))
        before_status = self.store.status("proj-a")
        before = self.cards_in_db()

        self.assert_answer_refused(payload, "c1", ValidationError)
        self.assertEqual(self.cards_in_db(), before)
        self.assertEqual(self.store.status("proj-a"), before_status)
        self.assertEqual(self.stage(), "awaiting_feedback")

    def test_failed_revision_is_refused_by_validate_without_changes(self):
        self.start_v2()
        self.open_feedback()
        payload = self.resolution(v2_card("card-1", covers=("c2",)))
        before = self.cards_in_db()

        self.assert_refused(lambda: self.store.validate_result(payload), "c1", ValidationError)
        self.assertEqual(self.cards_in_db(), before)

    def test_valid_revision_is_stored_after_coverage_succeeds(self):
        self.start_v2()
        self.open_feedback()

        applied = self.store.apply_result(self.resolution(v2_card("card-1", covers=("c1", "c2"))))
        self.assertTrue(applied["applied"])
        stored = self.cards_in_db()
        self.assertEqual(stored[0]["version"], 2)
        self.assertEqual(stored[0]["covers"], ["c1", "c2"])
        self.assertEqual(stored[1]["covers"], ["c2"])
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_legacy_v1_revision_without_mission_criteria_still_works(self):
        # Legacy v1: критериев миссии нет, covers у карточек тоже — ревизия идёт
        # по прежним правилам и не требует покрытия.
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        self.store.apply_result(fill(self.store.next_prompt("proj-a"), cards=[card("card-1")]))
        self.assertEqual(self.stage(), "awaiting_executor")
        self.open_feedback()

        applied = self.store.apply_result(
            self.resolution(card("card-1", criteria=("Новое условие приёмки",))))
        self.assertTrue(applied["applied"])
        self.assertEqual(self.cards_in_db()[0]["criteria"], ["Новое условие приёмки"])
        self.assertNotIn("covers", self.cards_in_db()[0])
        self.assertEqual(self.stage(), "awaiting_executor")


if __name__ == "__main__":
    unittest.main()
