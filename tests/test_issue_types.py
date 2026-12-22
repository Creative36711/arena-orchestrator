"""Чего касается критичная проблема и какая проверка может её закрыть."""

from __future__ import annotations

import unittest

from arena_orchestrator.errors import StateError, ValidationError
from arena_orchestrator.process import MAX_ATTEMPTS
from support import BASE, StoreTestCase, card, new_issue, template_of

REWORK = {"verdict": "rework", "remarks": ["Нет теста"]}
LEAK = "Токен в app.py"
FORMAL = [{"id": "sec-1", "basis": "В тексте токена нет"}]


class IssueTestCase(StoreTestCase):
    def issue(self, number=1):
        return next(issue for issue in self.store.status("proj-a")["security_issues"] if issue["id"] == f"sec-{number}")

    def next_mission(self, *cards):
        """Закончить текущую миссию отказом или остановкой и начать следующую с такими карточками."""
        if self.stage() == "awaiting_final_acceptance":
            self.apply(decision="reject", remarks=["Есть открытая критичная проблема"])
        elif self.stage() != "stopped":
            self.store.stop_mission("proj-a", "Меняем план")
        self.store.new_mission("proj-a", "Следующая цель", BASE)
        return self.apply(cards=list(cards))

    def fix_code_and_finish(self):
        """Исправить код на текущей карточке, проверить ровно этот коммит и принять миссию."""
        result = self.answer()
        self.store.apply_result(result)
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("которые проверяет эта карточка:\n| sec-1 (", prompt)
        self.assertIn(f"Проверь каждую на коммите {result['sha']}", prompt)
        audit = self.answer()
        self.assert_answer_refused({**audit, "sha": "9" * 40}, "sha: аудитор проверил", ValidationError)
        self.assert_answer_refused({**audit, "resolved_security_issues": []}, "не подтверждено закрытие",
                                   ValidationError)
        self.assertEqual(self.store.apply_result(audit)["closed_security_issues"], ["sec-1"])
        issue = self.issue()
        self.assertEqual((issue["status"], issue["note"], issue["closed_sha"], issue["closed_step_id"]),
                         ("closed", None, result["sha"], audit["step_id"]))
        self.assertEqual(self.apply()["status"], "completed")


class TestCodeIssueAndTextCard(IssueTestCase):
    def setUp(self):
        """Проблема найдена в коде, миссия остановлена, в следующей только карточка с текстом."""
        super().setUp()
        self.start([card("code")])
        self.found_on = self.answer()["sha"]
        self.apply()
        self.apply(**REWORK, critical_security_issues=[new_issue(LEAK)])
        self.planned = self.next_mission(card("text", code_change=False))
        self.executor_prompt = self.store.next_prompt("proj-a")
        self.apply()

    def test_text_audit_cannot_close_it_formally(self):
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("которые эта карточка НЕ проверяет:\n| sec-1 (касается кода; миссия mission-a", prompt)
        self.assertIn(f"SHA {self.found_on}", prompt)
        self.assertEqual(template_of(prompt)["resolved_security_issues"], [])
        self.assert_answer_refused(self.answer(resolved_security_issues=FORMAL), "sec-1 — карточка этого не проверяет",
                                   ValidationError)
        self.assertEqual(self.issues(), {"sec-1": "open"})

    def test_text_passes_with_the_issue_open_but_the_mission_is_not_accepted(self):
        self.assertIn("В плане нет карточки, аудит которой закрыл бы sec-1", self.planned["warning"])
        self.assertIn("которые эта карточка не исправляет:\n| sec-1 (", self.executor_prompt)
        self.assertNotIn("Устрани их в этом же шаге", self.executor_prompt)
        passed = self.apply()
        self.assertEqual((passed["stage"], passed["closed_security_issues"]), ("awaiting_final_acceptance", []))
        self.assertIn("не закрывает критичные проблемы: sec-1", passed["warning"])
        self.assertIn("подходящей карточки нет", passed["warning"])
        self.assertIn("accept невозможен:\n| sec-1 (касается кода", self.store.next_prompt("proj-a"))
        self.assert_answer_refused(self.answer(), "незакрытые критичные проблемы безопасности (sec-1)",
                                   ValidationError)
        self.assertEqual(self.issues(), {"sec-1": "open"})

    def test_later_fix_checked_at_the_exact_sha_closes_it_and_completes_the_mission(self):
        self.apply()
        self.assertNotIn("warning", self.next_mission(card("text", code_change=False), card("fix")))
        self.apply()
        self.assertNotIn("подходящей карточки нет", self.apply()["warning"])
        self.assertIn("Устрани их в этом же шаге", self.store.next_prompt("proj-a"))
        self.fix_code_and_finish()

    def test_same_mission_may_go_on_from_the_text_to_the_fix(self):
        self.next_mission(card("text", code_change=False), card("fix"))
        for _ in range(MAX_ATTEMPTS - 1):  # сам текст можно и вернуть: проблема в коде этому не мешает
            self.apply()
            self.assertEqual(self.apply(**REWORK)["stage"], "awaiting_executor")
        self.apply()
        self.apply()
        self.fix_code_and_finish()


class TestWhereItWasFoundIsNotWhatItConcerns(IssueTestCase):
    def test_true_report_about_a_code_defect_passes_and_the_defect_stays_open(self):
        self.start([card("report", code_change=False), card("notes", code_change=False), card("fix")])
        self.apply(result_text="В app.py токен пишется в лог.")
        self.assert_answer_refused(self.answer(verdict="rework", critical_security_issues=[new_issue(LEAK)]),
                                   "её можно вернуть вместе с pass", ValidationError)
        found = self.apply(critical_security_issues=[new_issue(LEAK)])
        self.assertEqual((found["stage"], found["opened_security_issues"]), ("awaiting_executor", ["sec-1"]))
        self.assertIn("новые из этого ответа", found["warning"])
        issue = self.issue()
        self.assertEqual((issue["concerns"], issue["opened_sha"], issue["opened_repo_sha"]), ("code", None, BASE))
        self.apply()
        self.assert_answer_refused(self.answer(resolved_security_issues=FORMAL), "не проверяет", ValidationError)
        self.apply()
        self.fix_code_and_finish()

    def test_code_defect_found_at_final_acceptance_of_texts(self):
        self.start([card("report", code_change=False)])
        self.apply()
        self.apply()
        self.assert_answer_refused(self.answer(critical_security_issues=[new_issue(LEAK)]), "accept невозможен",
                                   ValidationError)
        rejected = self.apply(decision="reject", critical_security_issues=[new_issue(LEAK)])
        self.assertEqual((rejected["stop_kind"], rejected["opened_security_issues"]), ("final_rejected", ["sec-1"]))
        self.next_mission(card("text", code_change=False))
        self.apply()
        self.assert_answer_refused(self.answer(resolved_security_issues=FORMAL), "не проверяет", ValidationError)
        self.apply()
        self.assert_answer_refused(self.answer(), "sec-1", ValidationError)
        self.next_mission(card("fix"))
        self.fix_code_and_finish()

    def test_issue_in_a_text_is_closed_only_by_an_audit_of_a_text(self):
        self.start([card("report", code_change=False), card("code")])
        self.apply()
        self.assert_answer_refused(self.answer(critical_security_issues=[new_issue("Токен в отчёте", "text")]),
                                   "pass несовместим", ValidationError)
        found = self.apply(**REWORK, critical_security_issues=[new_issue("Токен в отчёте", "text")])
        self.assertIn("отнесена только к тексту", found["warning"])  # тип назвал агент, владелец его видит
        self.next_mission(card("code"))
        self.apply()
        self.assert_answer_refused(self.answer(resolved_security_issues=FORMAL),
                                   "Проблему в тексте закрывает только аудит карточки с текстом", ValidationError)
        self.apply()
        self.assert_answer_refused(self.answer(), "sec-1", ValidationError)
        self.next_mission(card("report", code_change=False))
        self.assertIn("Устрани их в этом же шаге", self.store.next_prompt("proj-a"))
        self.apply()
        self.assertIn("заменяет ли его этот", self.store.next_prompt("proj-a"))
        self.assertEqual(self.apply()["closed_security_issues"], ["sec-1"])
        self.assertEqual(self.apply()["status"], "completed")

    def test_text_is_not_a_choice_where_nobody_saw_a_text(self):
        self.start([card("code")])
        self.apply()
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("чего она касается: code или unclear", prompt)
        self.assert_answer_refused(self.answer(**REWORK, critical_security_issues=[new_issue(LEAK, "text")]),
                                   "Проблема в файле репозитория, в том числе в документации, — «code»",
                                   ValidationError)
        self.apply()
        self.assert_answer_refused(
            self.answer(decision="reject", critical_security_issues=[new_issue(LEAK, "text")]),
            "здесь такого текста нет", ValidationError)
        self.start([card("code"), card("text", code_change=False)], "proj-b", "mission-b")
        for choice in ("code или unclear", "code, text или unclear"):  # текст появляется только на второй карточке
            self.apply("proj-b")
            self.assertIn(f"чего она касается: {choice}", self.store.next_prompt("proj-b"))
            self.apply("proj-b")

    def test_type_is_required_and_known(self):
        self.start([card("text", code_change=False)])
        self.apply()
        for issue, text in ((LEAK, "description и concerns"), ({"description": LEAK}, "concerns"),
                            (new_issue(LEAK, "код"), "concerns"), (new_issue(LEAK, None), "concerns"),
                            (new_issue(" "), "description")):
            with self.subTest(issue=issue):
                self.assert_answer_refused(self.answer(**REWORK, critical_security_issues=[issue]), text,
                                           ValidationError)

    def test_final_acceptance_warns_about_an_issue_said_to_be_only_in_a_text(self):
        for concerns in ("text", "code", "unclear"):
            with self.subTest(concerns=concerns):
                self.start([card(code_change=False)], concerns, f"m-{concerns}")
                self.apply(concerns)
                self.apply(concerns)
                rejected = self.apply(concerns, decision="reject",
                                      critical_security_issues=[new_issue(LEAK, concerns)])
                self.assertEqual("отнесена только к тексту" in rejected.get("warning", ""), concerns == "text")


class TestUnclearIssue(IssueTestCase):
    def setUp(self):
        """Аудитор текста нашёл проблему, но не установил, в тексте она или в коде."""
        super().setUp()
        self.start([card("text", code_change=False)])
        self.apply()
        self.unclear = [new_issue("В отчёте показан чей-то токен", "unclear")]

    def test_it_is_not_treated_as_harmless(self):
        self.assert_answer_refused(self.answer(critical_security_issues=self.unclear), "pass несовместим",
                                   ValidationError)
        found = self.apply(**REWORK, critical_security_issues=self.unclear)
        self.assertIn("не закрывает критичные проблемы: новые из этого ответа", found["warning"])
        self.apply()
        self.assertIn("НЕ проверяет:\n| sec-1 (неясно, чего касается", self.store.next_prompt("proj-a"))
        self.assert_answer_refused(self.answer(resolved_security_issues=FORMAL), "не проверяет", ValidationError)
        self.apply()
        self.assert_answer_refused(self.answer(), "sec-1", ValidationError)
        self.next_mission(card("fix"))
        self.assertIn("Неясную сначала найди. Если в коде её нет, напиши об этом", self.store.next_prompt("proj-a"))
        self.apply()
        self.assertIn("Неясную закрывай, только если выяснил, где она", self.store.next_prompt("proj-a"))
        self.assertEqual(self.apply()["closed_security_issues"], ["sec-1"])
        self.assertEqual(self.apply()["status"], "completed")

    def test_owner_may_say_that_it_is_only_in_the_text(self):
        self.apply(**REWORK, critical_security_issues=self.unclear)
        self.apply()
        issued = self.answer()  # промпт выдан до решения владельца
        self.assertEqual(issued["resolved_security_issues"], [])
        changed = self.store.set_issue_type("proj-a", "sec-1", "text", "Токен вымышленный, взят из примера в отчёте")
        self.assertEqual((changed["concerns"], changed["status"]), ("text", "open"))
        self.assertIn("получите его заново", changed["next_action"])
        self.assert_answer_refused(issued, "(sec-1)", ValidationError)
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("указал владелец: Токен вымышленный, взят из примера в отчёте", prompt)
        fresh = self.answer()
        self.assertEqual(fresh["step_id"], issued["step_id"])
        self.assertEqual(self.store.apply_result(fresh)["closed_security_issues"], ["sec-1"])
        self.assertEqual(self.apply()["status"], "completed")
        event = next(event for event in self.store.history("proj-a") if event["event_type"] == "issue_type_set")
        self.assertEqual(event["details"], {"issue": "sec-1", "concerns": "text", "previous": "unclear",
                                            "reason": "Токен вымышленный, взят из примера в отчёте"})

    def test_owner_decision_never_weakens_the_check_of_code(self):
        self.apply(**REWORK, critical_security_issues=self.unclear)
        for issue, concerns, reason, text in (
                ("sec-2", "code", "Причина", "проблемы sec-2 в этом проекте нет"),
                ("sec-1", "unclear", "Причина", "concerns"), ("sec-1", "code", "  ", "reason"),
                ("1", "code", "Причина", "проблемы 1 в этом проекте нет")):
            with self.subTest(issue=issue, concerns=concerns, reason=reason):
                self.assert_refused(lambda: self.store.set_issue_type("proj-a", issue, concerns, reason), text,
                                    ValidationError)
        self.store.set_issue_type("proj-a", "sec-1", "code", "Токен настоящий, он из app.py")
        for concerns, text in (("text", "отнести её к тексту нельзя"), ("code", "уже указано")):
            with self.subTest(concerns=concerns):
                self.assert_refused(lambda: self.store.set_issue_type("proj-a", "sec-1", concerns, "Причина"), text,
                                    StateError)

    def test_correcting_the_type_reopens_an_issue_closed_by_the_wrong_check(self):
        self.apply(**REWORK, critical_security_issues=[new_issue(LEAK, "text")])  # аудитор ошибся с типом
        self.apply()
        self.assertEqual(self.apply()["closed_security_issues"], ["sec-1"])
        basis = self.issue()["closed_basis"]
        self.store.set_issue_type("proj-a", "sec-1", "code", "Файл app.py — это код")
        issue = self.issue()
        self.assertEqual((issue["status"], issue["closed_basis"]), ("open", basis))  # само закрытие не стёрто
        self.assertIn("Прежнее закрытие не засчитано: проверяли только текст", issue["note"])
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("|   Прежнее закрытие не засчитано: проверяли только текст", prompt)
        self.assert_answer_refused(self.answer(), "(sec-1)", ValidationError)
        self.next_mission(card("fix"))
        self.fix_code_and_finish()


if __name__ == "__main__":
    unittest.main()
