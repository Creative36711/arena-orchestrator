"""T3.2: после final_rejected новая миссия начинается с промпта восстановления Reviewer."""

from __future__ import annotations

import unittest

from support import BASE, REPO, StoreTestCase, new_issue, run_cli, template_of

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


if __name__ == "__main__":
    unittest.main()
