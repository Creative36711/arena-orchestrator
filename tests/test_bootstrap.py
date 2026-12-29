"""Карточка 5 Этапа 2: планировочная (bootstrap) первая миссия проекта.

Bootstrap-миссия не выполняет код: Reviewer читает черновые документы по
путям из цели и возвращает план проекта (инварианты, варианты, фазы с
гейтами, первую миссию); карточки самой миссии текстовые, файлы репозитория
не меняются, result_sha остаётся базовым.
"""

from __future__ import annotations

import json
import sqlite3
import unittest

from arena_orchestrator.errors import StateError, ValidationError
from support import BASE, REPO, StoreTestCase, card, fill, run_cli, template_of


def bootstrap_plan():
    return {
        "invariants": ["Программа не меняет файлы в планировочной миссии"],
        "variants": ["Один проект — одна активная миссия"],
        "phases": [{"name": "Фаза 1", "gates": ["Целевые тесты зелёные"]}],
        "first_mission": {
            "goal": "Первая рабочая миссия проекта",
            "cards": [card("first-1")],
        },
    }


class TestBootstrap(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")

    def start_bootstrap(self):
        self.store.new_mission(
            "proj-a", "Черновые документы: docs/draft.md, docs/ideas.md",
            BASE, "mission-a", bootstrap=True)

    def proposal(self, **changes):
        return fill(self.store.next_prompt("proj-a"), **changes)

    def text_card(self):
        return card(code_change=False)

    def test_bootstrap_flow_is_planning_only_and_changes_no_files(self):
        self.start_bootstrap()
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("Bootstrap (planning-only) mission", prompt)

        template = template_of(prompt)
        self.assertIn("plan", template)
        self.assertEqual(template["plan"]["phases"][0]["gates"], [template["plan"]["phases"][0]["gates"][0]])
        self.assertFalse(template["cards"][0]["code_change"])
        self.assertTrue(self.store.status("proj-a")["mission"]["bootstrap"])

        applied = self.store.apply_result(
            self.proposal(cards=[self.text_card()], plan=bootstrap_plan()))
        self.assertTrue(applied["applied"])
        self.assertEqual(self.stage(), "awaiting_executor")

        # Шаг исполнителя — текстовый: результата коммита здесь нет по построению.
        executor_template = template_of(self.store.next_prompt("proj-a"))
        self.assertIn("result_text", executor_template)
        self.assertNotIn("sha", executor_template)

        self.apply("proj-a")  # executor (текст)
        self.apply("proj-a")  # auditor
        self.apply("proj-a")  # final acceptance
        mission = self.store.status("proj-a")["mission"]
        self.assertEqual(mission["status"], "completed")
        self.assertEqual(mission["result_sha"], BASE)

        # План сохранён в событии принятого proposal и в самом ответе.
        with sqlite3.connect(self.db) as conn:
            event = conn.execute(
                "SELECT details_json FROM events WHERE mission_id = 'mission-a'"
                " AND event_type = 'mission_proposal_applied'").fetchone()[0]
            expected_plan = bootstrap_plan()
            expected_plan["phases"][0]["gates_version"] = 1  # фаза плана разбирается как phase-create
            self.assertEqual(json.loads(event)["plan"], expected_plan)

    def test_bootstrap_proposal_requires_plan(self):
        self.start_bootstrap()
        payload = self.proposal(cards=[self.text_card()])
        del payload["plan"]

        self.assert_answer_refused(payload, "plan", ValidationError)
        self.assertEqual(self.stage(), "mission_proposal")

    def test_bootstrap_proposal_with_code_card_is_refused(self):
        self.start_bootstrap()
        payload = self.proposal(cards=[card()], plan=bootstrap_plan())

        self.assert_answer_refused(payload, "bootstrap", ValidationError)
        self.assertEqual(self.stage(), "mission_proposal")

    def test_bootstrap_plan_phases_need_gates(self):
        self.start_bootstrap()
        plan = bootstrap_plan()
        plan["phases"] = [{"name": "Фаза без гейтов"}]
        payload = self.proposal(cards=[self.text_card()], plan=plan)

        self.assert_answer_refused(payload, "gates", ValidationError)

    def test_bootstrap_plan_first_mission_needs_cards(self):
        self.start_bootstrap()
        plan = bootstrap_plan()
        plan["first_mission"]["cards"] = []
        payload = self.proposal(cards=[self.text_card()], plan=plan)

        self.assert_answer_refused(payload, "first_mission.cards", ValidationError)

    def test_bootstrap_is_only_the_first_mission(self):
        self.store.new_mission("proj-a", "Обычная цель", BASE, "mission-a")
        self.assert_refused(
            lambda: self.store.new_mission("proj-a", "Цель", BASE, "mission-b", bootstrap=True),
            "bootstrap", StateError)

        self.store.stop_mission("proj-a", "остановлена владельцем")
        self.assert_refused(
            lambda: self.store.new_mission("proj-a", "Цель", BASE, "mission-b", bootstrap=True),
            "bootstrap", StateError)

    def test_normal_mission_has_no_plan_and_rejects_it(self):
        self.store.new_mission("proj-a", "Обычная цель", BASE, "mission-a")
        prompt = self.store.next_prompt("proj-a")
        self.assertNotIn("Bootstrap (planning-only)", prompt)
        self.assertNotIn("plan", template_of(prompt))
        self.assertFalse(self.store.status("proj-a")["mission"]["bootstrap"])

        payload = fill(prompt, plan=bootstrap_plan())
        self.assert_answer_refused(payload, "только в планировочной", ValidationError)

    def test_cli_bootstrap_flag(self):
        created = run_cli(
            self.db, "new-mission", "--project", "proj-a",
            "--goal", "Документы: docs/draft.md", "--base-sha", BASE,
            "--id", "mission-a", "--bootstrap")
        self.assertEqual(created.returncode, 0, created.stderr)
        mission = self.store.status("proj-a")["mission"]
        self.assertTrue(mission["bootstrap"])
        self.assertEqual(mission["stage"], "mission_proposal")


if __name__ == "__main__":
    unittest.main()
