"""T3.2: после final_rejected новая миссия начинается с промпта восстановления Reviewer."""

from __future__ import annotations

import unittest

import sqlite3
from contextlib import closing

from arena_orchestrator.errors import ValidationError
from support import BASE, REPO, StoreTestCase, card, fill, new_issue, run_cli, template_of

CRITICAL_FEEDBACK = {
    "tool": "file-bridge", "version": "1", "expected": "безопасно", "actual": "падает",
    "basis": "КРИТИЧНЫЙ ФОЛБЭК НЕДОСТУПЕН", "severity": "critical", "concerns": "code",
}
FINAL_REMARK = "Итог не работает на пустом вводе"
FINAL_ISSUE = "Дыра в финальной проверке"


class TestRecoveryPrompt(StoreTestCase):
    def _reject_final(self, *, feedback: bool = True):
        """Довести первую миссию до final_rejected с замечанием финала, открытой
        проблемой из финала и (по умолчанию) неразобранным критичным tool_feedback."""
        self.start()  # миссия mission-a принята, открыт Executor
        if feedback:
            self.apply(tool_feedback=[CRITICAL_FEEDBACK])
        else:
            self.apply()
        self.apply(verdict="rework", remarks=["Нет теста"], critical_security_issues=[new_issue("Утечка токена")])
        self.apply()  # executor, попытка 2
        self.apply()  # auditor pass закрывает открытые проблемы
        rejected = self.apply(decision="reject", remarks=[FINAL_REMARK],
                              critical_security_issues=[new_issue(FINAL_ISSUE)])
        self.assertEqual((rejected["status"], rejected["stop_kind"]), ("stopped", "final_rejected"))
        return rejected

    def test_recovery_prompt_after_final_rejected(self):
        self._reject_final()
        # Владелец стартует новую миссию — и обычный prompt сразу даёт восстановление.
        self.store.new_mission("proj-a", "Исправить причины отклонения финала", BASE, "mission-b")
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("Recovery after a rejected final acceptance", prompt)
        self.assertIn("mission-a", prompt)  # названа отклонённая миссия
        # Все причины отказа в одном промпте: замечание финала, открытая проблема, критичный feedback.
        self.assertIn(FINAL_REMARK, prompt)
        self.assertIn(FINAL_ISSUE, prompt)
        self.assertIn("КРИТИЧНЫЙ ФОЛБЭК НЕДОСТУПЕН", prompt)
        # Готовое задание на восстановление, а не «посмотри историю».
        self.assertIn("Your task: revise the plan so the new mission addresses every recorded reason", prompt)
        # Это настоящий planning-промпт Reviewer: шаблон mission_proposal на месте и ровно один.
        self.assertEqual(template_of(prompt)["type"], "mission_proposal")
        self.assertEqual(prompt.count("\n{\n"), 1)
        # Обычная команда prompt открывает тот же текст.
        self.assertIn("Recovery after a rejected final acceptance",
                      run_cli(self.db, "prompt", "--project", "proj-a").stdout)

    def test_recovery_disappears_after_recovery_mission_completes(self):
        # Без критичного feedback миссии A: его отдельное подтверждение владельцем
        # (issue-type) — своя механика, здесь проверяем только жизненный цикл recovery.
        self._reject_final(feedback=False)
        # Миссия B — сама recovery-миссия: её промпт ещё содержит причины.
        self.store.new_mission("proj-a", "Исправить причины отклонения финала", BASE, "mission-b")
        self.assertIn("Recovery after a rejected final acceptance", self.store.next_prompt("proj-a"))
        self.apply()  # proposal принят
        self.apply()  # executor
        self.apply()  # auditor pass
        done = self.apply()  # final accept по шаблону
        self.assertEqual(done["status"], "completed")
        # Миссия C: причины уже учтены в B — recovery-раздела больше нет.
        self.store.new_mission("proj-a", "Следующая обычная миссия", BASE, "mission-c")
        prompt = self.store.next_prompt("proj-a")
        self.assertNotIn("Recovery after a rejected final acceptance", prompt)
        self.assertNotIn(FINAL_REMARK, prompt)
        self.assertNotIn("Mission mission-a was stopped", prompt)

    def test_status_after_final_rejected_points_to_recovery_mission(self):
        rejected = self._reject_final()
        self.assertIn("промптом восстановления", rejected["next_action"])
        self.assertNotIn("изучите history", rejected["next_action"])

    def test_first_mission_prompt_has_no_recovery_section(self):
        self.store.create_project("Проект", f"{REPO}-fresh", "proj-fresh")
        self.store.new_mission("proj-fresh", "Добавить приветствие", BASE, "mission-fresh")
        prompt = self.store.next_prompt("proj-fresh")
        self.assertNotIn("Recovery after a rejected final acceptance", prompt)
        self.assertNotIn("Local PC context", prompt)


def fix_card(card_id, covers_remarks):
    return {
        "id": card_id,
        "title": f"Исправление: {card_id}",
        "description": "Закрыть замечания финальной приёмки.",
        "criteria": ["Каждое названное замечание устранено и проверяемо"],
        "code_change": False,
        "covers_remarks": list(covers_remarks),
    }


class TestFinalReturn(StoreTestCase):
    """D-016: return_for_rework для финально отклонённой миссии."""

    def reach_final(self):
        self.start()  # mission-a: план принят, открыт Executor (карточка card-1)
        self.apply()  # executor_result
        self.apply()  # auditor pass
        self.assertEqual(self.stage(), "awaiting_final_acceptance")

    def returns_used(self, mission="mission-a"):
        with closing(sqlite3.connect(self.db)) as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM events WHERE mission_id = ?"
                " AND event_type = 'final_return_applied'", (mission,)).fetchone()[0]

    def cards_in_db(self, mission="mission-a"):
        with closing(sqlite3.connect(self.db)) as conn:
            row = conn.execute("SELECT cards_json FROM missions WHERE id = ?",
                               (mission,)).fetchone()
        import json
        return json.loads(row[0])

    def final_payload(self, **changes):
        return fill(self.store.next_prompt("proj-a"), decision="reject", **changes)

    def test_return_for_rework_reopens_with_fix_cards(self):
        self.reach_final()
        applied = self.apply(decision="reject", remarks=["Итог не работает на пустом вводе"],
                             return_for_rework=True,
                             fix_cards=[fix_card("fix-1", [0])])
        self.assertTrue(applied["applied"])
        self.assertEqual(applied["status"], "active")
        self.assertEqual(self.stage(), "awaiting_executor")
        self.assertEqual(self.returns_used(), 1)

        template = template_of(self.store.next_prompt("proj-a"))
        self.assertEqual((template["card_id"], template["attempt"]), ("fix-1", 1))

        self.apply()  # executor по fix-карточке
        self.apply()  # auditor pass
        self.assertEqual(self.stage(), "awaiting_final_acceptance")
        done = self.apply()  # финальный accept по шаблону (все карточки confirmed)
        self.assertEqual(done["status"], "completed")
        # Успешный повторный финал счётчик не обнуляет.
        self.assertEqual(self.returns_used(), 1)

    def test_return_without_remarks_is_refused(self):
        self.reach_final()
        payload = self.final_payload(remarks=[], return_for_rework=True,
                                     fix_cards=[fix_card("fix-1", [])])
        self.assert_answer_refused(payload, "remarks", ValidationError)
        self.assertEqual(self.stage(), "awaiting_final_acceptance")
        self.assertEqual(self.returns_used(), 0)

    def test_uncovered_remark_is_refused_by_validation(self):
        self.reach_final()
        payload = self.final_payload(
            remarks=["Первое замечание", "Второе замечание"],
            return_for_rework=True, fix_cards=[fix_card("fix-1", [0])])
        self.assert_answer_refused(payload, "Второе замечание", ValidationError)
        self.assert_refused(lambda: self.store.validate_result(payload),
                            "Второе замечание", ValidationError)
        self.assertEqual(self.stage(), "awaiting_final_acceptance")
        self.assertEqual([c["id"] for c in self.cards_in_db()], ["card-1"])

    def test_fix_cards_without_return_flag_are_refused(self):
        self.reach_final()
        payload = self.final_payload(remarks=["Замечание"], fix_cards=[fix_card("fix-1", [0])])
        self.assert_answer_refused(payload, "fix_cards", ValidationError)

    def test_return_with_accept_decision_is_refused(self):
        self.reach_final()
        payload = self.final_payload(remarks=["Замечание"],
                                     return_for_rework=True,
                                     fix_cards=[fix_card("fix-1", [0])])
        payload["decision"] = "accept"
        self.assert_answer_refused(payload, "return_for_rework", ValidationError)

    def test_plain_reject_without_return_stays_terminal(self):
        self.reach_final()
        rejected = self.apply(decision="reject", remarks=["Замечание финала"])
        self.assertEqual((rejected["status"], rejected["stop_kind"]),
                         ("stopped", "final_rejected"))
        self.assertEqual(self.returns_used(), 0)

    def test_fourth_return_exhausts_to_final_rejected_with_escalation(self):
        self.reach_final()
        for number in range(1, 4):
            applied = self.apply(decision="reject",
                                 remarks=[f"Замечание {number}"],
                                 return_for_rework=True,
                                 fix_cards=[fix_card(f"fix-{number}", [0])])
            self.assertEqual(applied["status"], "active", applied)
            self.assertEqual(self.returns_used(), number)
            self.apply()  # executor fix-карточки
            self.apply()  # auditor pass
            self.assertEqual(self.stage(), "awaiting_final_acceptance")

        exhausted = self.apply(decision="reject", remarks=["Четвёртое замечание"],
                               return_for_rework=True,
                               fix_cards=[fix_card("fix-4", [0])])
        self.assertTrue(exhausted["applied"])
        self.assertEqual((exhausted["status"], exhausted["stop_kind"]),
                         ("stopped", "final_rejected"))
        self.assertIn("Эскалация владельцу", exhausted["warning"])
        self.assertEqual(self.returns_used(), 3)
        self.assertNotIn("fix-4", [c["id"] for c in self.cards_in_db()])

    def test_parallel_return_for_rework_opens_fix_card(self):
        # D-016 в параллельной миссии: возврат открывает fix-карточку,
        # после её pass миссия снова на финальной приёмке.
        self.store.create_project("Проект", f"{REPO}-par", "proj-par")
        self.store.new_mission("proj-par", "Цель", BASE, "mission-par", parallel=True)
        text_cards = [
            {**card("card-1", code_change=False), "depends_on": []},
            {**card("card-2", code_change=False), "depends_on": []},
        ]
        self.store.apply_result(fill(self.store.next_prompt("proj-par"), cards=text_cards))

        def answer_for(card_id, **changes):
            return fill(self.store.next_prompt("proj-par", card_id=card_id), **changes)

        for card_id in ("card-1", "card-2"):
            self.store.apply_result(answer_for(card_id))  # executor
            self.store.apply_result(answer_for(card_id))  # auditor pass
        self.assertEqual(self.store.status("proj-par")["mission"]["stage"],
                         "awaiting_final_acceptance")

        applied = self.store.apply_result(fill(
            self.store.next_prompt("proj-par"), decision="reject",
            remarks=["Параллельный итог не сходится"],
            return_for_rework=True, fix_cards=[fix_card("fix-1", [0])],
            integrated_sha=None,
            integration_basis="reject: код не менялся, интегрировать нечего"))
        self.assertTrue(applied["applied"], applied)
        self.assertEqual(applied["status"], "active")
        open_ids = [entry["card_id"] for entry in
                    self.store.status("proj-par")["mission"]["open_steps"]]
        self.assertEqual(open_ids, ["fix-1"])

        self.store.apply_result(answer_for("fix-1"))  # executor fix-карточки
        self.store.apply_result(answer_for("fix-1"))  # auditor pass
        self.assertEqual(self.store.status("proj-par")["mission"]["stage"],
                         "awaiting_final_acceptance")


if __name__ == "__main__":
    unittest.main()
