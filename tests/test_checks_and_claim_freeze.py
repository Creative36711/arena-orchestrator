"""Карточка 9 Этапа 2: claim-freeze lite и необязательные поля проверок (D-11).

Со второй попытки промпт аудитора фокусируется на закрытии прежних замечаний
и регрессии по критериям (валидация та же). executor_result принимает
необязательные checks_run/checks_seconds: телеметрия без гейтинга, хранится
в истории; отрицательные и нецелые секунды отклоняются.
"""

from __future__ import annotations

import unittest

from arena_orchestrator.errors import ValidationError
from support import BASE, REPO, StoreTestCase, card, fill, template_of


class TestChecksFields(StoreTestCase):
    def executor_event(self):
        return next(event for event in self.store.history("proj-a")
                    if event["event_type"] == "executor_result_applied")

    def test_template_carries_optional_checks_fields(self):
        self.start()
        template = template_of(self.store.next_prompt("proj-a"))
        self.assertEqual(template["checks_run"], [])
        self.assertEqual(template["checks_seconds"], 0)

    def test_checks_are_stored_in_answer_and_event_details(self):
        self.start()
        applied = self.apply(checks_run=["pytest -q", "ruff check ."], checks_seconds=42)
        self.assertTrue(applied["applied"])
        self.assertEqual(self.stage(), "awaiting_auditor")
        details = self.executor_event()["details"]
        self.assertEqual(details["checks_run"], ["pytest -q", "ruff check ."])
        self.assertEqual(details["checks_seconds"], 42)
        import json
        with self.store._read() as conn:
            row = conn.execute("SELECT payload_json FROM answers ORDER BY rowid DESC LIMIT 1").fetchone()
        answer = json.loads(row["payload_json"])
        self.assertEqual(answer["checks_run"], ["pytest -q", "ruff check ."])
        self.assertEqual(answer["checks_seconds"], 42)

    def test_checks_absent_still_applies(self):
        self.start()
        payload = self.answer()
        del payload["checks_run"], payload["checks_seconds"]
        self.assertTrue(self.store.apply_result(payload)["applied"])
        details = self.executor_event()["details"]
        self.assertNotIn("checks_run", details)
        self.assertNotIn("checks_seconds", details)

    def test_checks_null_treated_as_absent(self):
        self.start()
        payload = self.answer(checks_run=None, checks_seconds=None)
        self.assertTrue(self.store.apply_result(payload)["applied"])
        self.assertNotIn("checks_run", self.executor_event()["details"])

    def test_negative_checks_seconds_refused(self):
        self.start()
        payload = self.answer(checks_seconds=-1)
        self.assert_answer_refused(payload, "checks_seconds", ValidationError)
        self.assert_refused(lambda: self.store.validate_result(payload),
                            "checks_seconds", ValidationError)

    def test_non_integer_checks_seconds_refused(self):
        self.start()
        for value in (True, "5", 1.5, [5]):
            with self.subTest(value=value):
                self.assert_answer_refused(self.answer(checks_seconds=value),
                                           "checks_seconds", ValidationError)

    def test_checks_run_must_be_list_of_strings(self):
        self.start()
        for value in ("pytest -q", [1], [""]):
            with self.subTest(value=value):
                self.assert_answer_refused(self.answer(checks_run=value),
                                           "checks_run", ValidationError)

    def test_checks_do_not_gate_acceptance(self):
        self.start()
        self.apply(checks_run=["pytest -q"], checks_seconds=7)
        # Аудитор по-прежнему вправе вернуть rework — проверки не гейтят.
        self.apply(verdict="rework", remarks=["Не то"])
        self.assertEqual(self.stage(), "awaiting_executor")
        self.apply(checks_run=[], checks_seconds=0)
        self.apply()
        self.assertTrue(self.apply()["applied"])
        self.assertEqual(self.store.status("proj-a")["mission"]["status"], "completed")

    def test_text_card_accepts_checks_fields(self):
        self.start(cards=[card("text", code_change=False)])
        self.apply(checks_run=["вычитал"], checks_seconds=3)
        details = self.executor_event()["details"]
        self.assertEqual((details["checks_run"], details["checks_seconds"]), (["вычитал"], 3))


class TestClaimFreeze(StoreTestCase):
    def reach_auditor(self, verdict_changes=None):
        self.apply()
        return self.store.next_prompt("proj-a")

    def test_first_attempt_prompt_has_no_focus_section(self):
        self.start()
        prompt = self.reach_auditor()
        self.assertNotIn("regression:", prompt)
        self.assertNotIn("Focus now", prompt)

    def test_second_attempt_prompt_names_remarks_and_regression(self):
        self.start()
        self.apply()
        self.apply(verdict="rework", remarks=["Дефект вывода"])
        self.apply()  # исполнитель, попытка 2
        prompt = self.store.next_prompt("proj-a")
        collapsed = " ".join(prompt.split())
        self.assertIn("This is attempt 2", collapsed)
        self.assertIn("close every prior remark (remark-1)", collapsed)
        self.assertIn("regression: re-check every criterion of this card", collapsed)
        self.assertIn("remark-1 (attempt 1):", prompt)
        self.assertIn("Дефект вывода", prompt)

    def test_second_attempt_pass_still_requires_exact_resolved_remarks(self):
        self.start()
        self.apply()
        self.apply(verdict="rework", remarks=["Дефект вывода"])
        self.apply()
        payload = fill(self.store.next_prompt("proj-a"))
        payload["resolved_remarks"] = []
        self.assert_answer_refused(payload, "resolved_remarks", ValidationError)
        payload = fill(self.store.next_prompt("proj-a"))
        payload["criteria_results"][0]["result"] = "not_met"
        self.assert_answer_refused(payload, "criteria_results", ValidationError)
        # Штатный pass с полными resolved_remarks по-прежнему принимается.
        self.assertTrue(self.apply()["applied"])


class TestParallelChecks(StoreTestCase):
    def test_parallel_executor_checks_stored(self):
        self.store.create_project("Проект", f"{REPO}-proj-a", "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a", parallel=True)
        self.assertTrue(self.apply(cards=[{**card("a"), "depends_on": []}])["applied"])
        applied = self.store.apply_result(fill(
            self.store.next_prompt("proj-a", card_id="a"),
            checks_run=["make test"], checks_seconds=9))
        self.assertTrue(applied["applied"])
        event = next(event for event in self.store.history("proj-a")
                     if event["event_type"] == "executor_result_applied")
        self.assertEqual(event["details"]["checks_seconds"], 9)


if __name__ == "__main__":
    unittest.main()
