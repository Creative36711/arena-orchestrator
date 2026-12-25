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
        elif self.stage() not in ("stopped", "completed"):
            self.store.stop_mission("proj-a", "Меняем план")
        self.store.new_mission("proj-a", "Следующая цель", BASE)
        return self.apply(cards=list(cards))

    def fix_code_and_finish(self):
        """Исправить код на текущей карточке, проверить ровно этот коммит и принять миссию."""
        result = self.answer()
        self.store.apply_result(result)
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("checked by this card:\n| sec-1 (", prompt)
        self.assertIn(f"Check each one on commit {result['sha']}", prompt)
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
        self.assertIn("does NOT check:\n| sec-1 (affects code — by the agent's word; mission mission-a", prompt)
        self.assertIn(f"SHA {self.found_on}", prompt)
        self.assertEqual(template_of(prompt)["resolved_security_issues"], [])
        self.assert_answer_refused(self.answer(resolved_security_issues=FORMAL), "sec-1 — карточка этого не проверяет",
                                   ValidationError)
        self.assertEqual(self.issues(), {"sec-1": "open"})

    def test_text_passes_with_the_issue_open_but_the_mission_is_not_accepted(self):
        self.assertIn("В плане нет карточки, аудит которой закрыл бы sec-1", self.planned["warning"])
        self.assertIn("this card does not fix:\n| sec-1 (", self.executor_prompt)
        self.assertNotIn("Fix them in this same step", self.executor_prompt)
        passed = self.apply()
        self.assertEqual((passed["stage"], passed["closed_security_issues"]), ("awaiting_final_acceptance", []))
        self.assertIn("не закрывает критичные проблемы: sec-1", passed["warning"])
        self.assertIn("подходящей карточки нет", passed["warning"])
        self.assertIn("accept is impossible:\n| sec-1 (affects code", self.store.next_prompt("proj-a"))
        self.assert_answer_refused(self.answer(), "незакрытые критичные проблемы безопасности (sec-1)",
                                   ValidationError)
        self.assertEqual(self.issues(), {"sec-1": "open"})

    def test_later_fix_checked_at_the_exact_sha_closes_it_and_completes_the_mission(self):
        self.apply()
        warning = self.next_mission(card("text", code_change=False), card("fix"))["warning"]
        self.assertIn("обязан закрыть аудит первой подходящей карточки: sec-1 — fix.", warning)
        self.assertNotIn("В плане нет карточки", warning)
        self.apply()
        self.assertNotIn("подходящей карточки нет", self.apply()["warning"])
        self.assertIn("Fix them in this same step", self.store.next_prompt("proj-a"))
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
        self.assertIn("Fix them in this same step", self.store.next_prompt("proj-a"))
        self.apply()
        self.assertIn("whether this one replaces it", self.store.next_prompt("proj-a"))
        self.assertEqual(self.apply()["closed_security_issues"], ["sec-1"])
        self.assertEqual(self.apply()["status"], "completed")

    def test_text_is_not_a_choice_where_nobody_saw_a_text(self):
        self.start([card("code")])
        self.apply()
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("what it affects: code or unclear", prompt)
        self.assert_answer_refused(self.answer(**REWORK, critical_security_issues=[new_issue(LEAK, "text")]),
                                   "Проблема в файле репозитория, в том числе в документации, — «code»",
                                   ValidationError)
        self.apply()
        self.assert_answer_refused(
            self.answer(decision="reject", critical_security_issues=[new_issue(LEAK, "text")]),
            "здесь такого текста нет", ValidationError)
        self.start([card("code"), card("text", code_change=False)], "proj-b", "mission-b")
        for choice in ("code or unclear", "code, text or unclear"):  # текст появляется только на второй карточке
            self.apply("proj-b")
            self.assertIn(f"what it affects: {choice}", self.store.next_prompt("proj-b"))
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
        self.assertIsNone(self.issue()["concerns_set_by"])
        self.apply()
        self.assertIn("does NOT check:\n| sec-1 (unclear what it affects", self.store.next_prompt("proj-a"))
        self.assert_answer_refused(self.answer(resolved_security_issues=FORMAL), "не проверяет", ValidationError)
        self.apply()
        self.assert_answer_refused(self.answer(), "sec-1", ValidationError)
        self.next_mission(card("fix"))
        self.assertIn("First find an unclear one. If it is not in code, tell the owner about that too.",
                      self.store.next_prompt("proj-a"))
        self.apply()
        self.assertIn("Close an unclear one only if you found out where it is", self.store.next_prompt("proj-a"))
        closed = self.apply()
        self.assertEqual(closed["closed_security_issues"], ["sec-1"])
        self.assertIn("Проверка кода закрыла sec-1, но нет ли проблемы и в тексте", closed["warning"])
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
        self.assertIn("| sec-1, why the owner set this type: Токен вымышленный, взят из примера в отчёте\n", prompt)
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
        said = "Токен настоящий, он из app.py"
        self.store.set_issue_type("proj-a", "sec-1", "code", said)
        for concerns, text in (("text", "отнести её к тексту нельзя"), ("code", "уже указано")):
            with self.subTest(concerns=concerns):
                self.assert_refused(lambda: self.store.set_issue_type("proj-a", "sec-1", concerns, said), text,
                                    StateError)

    def test_correcting_the_type_reopens_an_issue_closed_by_the_wrong_check(self):
        self.apply(**REWORK, critical_security_issues=[new_issue(LEAK, "text")])  # аудитор ошибся с типом
        self.apply()
        self.assertEqual(self.apply()["closed_security_issues"], ["sec-1"])
        basis = self.issue()["closed_basis"]
        self.store.set_issue_type("proj-a", "sec-1", "code", "Файл app.py — это код")
        issue = self.issue()
        self.assertEqual((issue["status"], issue["closed_basis"]), ("open", basis))  # само закрытие не стёрто
        self.assertIn("Прежнее закрытие не засчитано: проверяли только текст, а проблема есть или может быть в коде",
                      issue["note"])
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("| sec-1. The previous closure does not count: only text was checked", prompt)
        self.assert_answer_refused(self.answer(), "(sec-1)", ValidationError)
        self.next_mission(card("fix"))
        self.fix_code_and_finish()


class TestTypeNamedByAnAgent(IssueTestCase):
    """Тип со слов агента — не факт. Программа говорит об этом везде, где его показывает, а решает владелец."""

    DOUBT = "The mark «by the agent's word» is not an established fact"

    def setUp(self):
        """Проблему в коде аудитор отнёс к тексту."""
        super().setUp()
        self.start([card("report", code_change=False)])
        self.apply()
        self.found = self.apply(**REWORK, critical_security_issues=[
            new_issue("app.py, строка 10: eval от ввода", "text")])

    def finish(self):
        while self.stage() != "completed":
            self.apply()

    def test_doubt_is_shown_in_status_and_in_every_prompt(self):
        self.assertIn("программа его не проверяла: сверьте его с описанием", self.found["warning"])
        question = {"verdict": "clarification", "clarification_question": "Что проверять?"}
        for role, answer in (("Executor", {}), ("independent Auditor", question), ("Reviewer — clarification for the auditor", {}),
                             ("independent Auditor", {}), ("Reviewer — final acceptance", {})):
            with self.subTest(role=role):
                prompt = self.store.next_prompt("proj-a")
                self.assertTrue(prompt.startswith(f"Role: {role}"))
                self.assertIn("| sec-1 (affects text — by the agent's word; ", prompt)
                self.assertIn(self.DOUBT, prompt)
                self.assertIn("программа этого не проверяла", self.issue()["concerns_set_by"])
                self.apply(**answer)
        self.assertEqual((self.stage(), self.issue()["status"]), ("completed", "closed"))
        self.assertIn("программа этого не проверяла", self.issue()["concerns_set_by"])  # закрытие тип не доказывает

    def test_closing_reminds_what_the_check_did_not_see(self):
        self.apply()
        closed = self.apply()
        self.assertEqual(closed["closed_security_issues"], ["sec-1"])
        self.assertIn("Проверка текста закрыла sec-1, но нет ли проблемы и в коде, она не проверяла", closed["warning"])
        self.assertIn("--concerns both", closed["warning"])

    def test_reminder_names_only_what_was_closed(self):
        self.apply()
        self.apply(**REWORK, critical_security_issues=[new_issue("В run() есть eval", "code")])
        self.apply()
        self.assertIn("Проверка текста закрыла sec-1, но", self.apply()["warning"])
        self.assertEqual(self.issues(), {"sec-1": "closed", "sec-2": "open"})

    def test_two_records_of_one_area_do_not_cover_the_other(self):
        self.start([card("report", code_change=False)], "proj-b", "mission-b")
        self.apply("proj-b")
        self.apply("proj-b", **REWORK, critical_security_issues=[new_issue("Ключ", "text")] * 2)
        self.apply("proj-b")
        self.assertIn("Проверка текста закрыла sec-1, sec-2, но", self.apply("proj-b")["warning"])

    def test_owner_is_warned_about_a_type_named_at_the_acceptance(self):
        for concerns, expected in (("text", "отнесена только к тексту"), ("code", "отнесена только к коду")):
            with self.subTest(concerns=concerns):
                project = f"p-{concerns}"
                self.start([card("report", code_change=False)], project, f"m-{concerns}")
                for _ in range(2):
                    self.apply(project)
                found = [new_issue("Ключ", concerns)]
                rejected = self.apply(project, decision="reject", critical_security_issues=found)
                self.assertEqual(rejected["status"], "stopped")
                self.assertIn(expected, rejected["warning"])

    def test_issue_found_and_closed_at_commits_needs_no_reminder(self):
        self.start([card("code")], "proj-b", "mission-b")
        self.apply("proj-b")
        self.assertNotIn("warning", self.apply("proj-b", **REWORK, critical_security_issues=[new_issue("Токен")]))
        self.apply("proj-b")
        closed = self.apply("proj-b")
        self.assertEqual(closed["closed_security_issues"], ["sec-1"])
        self.assertNotIn("warning", closed)

    def test_doubt_is_shown_to_the_planner_of_the_next_mission(self):
        self.store.stop_mission("proj-a", "Новый план")
        self.store.new_mission("proj-a", "Дальше", BASE)
        self.assertIn(self.DOUBT, self.store.next_prompt("proj-a"))

    def test_owner_decision_replaces_the_doubt(self):
        self.store.set_issue_type("proj-a", "sec-1", "text", "eval есть только в примере из отчёта", confirm=True)
        self.assertEqual(self.issue()["concerns_set_by"], "владелец; это его решение, а не проверка")
        for _ in range(3):
            prompt = self.store.next_prompt("proj-a")
            self.assertIn("| sec-1 (affects text — set by the owner; ", prompt)
            self.assertIn("| sec-1, why the owner set this type: eval есть только в примере из отчёта\n", prompt)
            self.assertIn("The mark «set by the owner» is their decision, not a check", prompt)
            self.assertNotIn(self.DOUBT, prompt)
            self.assertNotIn("issue-type", self.apply().get("warning", ""))  # решение принято, напоминать не о чем
        self.assertEqual(self.stage(), "completed")

    def test_correction_after_acceptance_opens_the_issue_and_repeats_nothing(self):
        self.finish()
        self.assertNotIn("проблемы", self.store.status("proj-a")["next_action"])
        closing, history = self.issue(), self.store.history("proj-a")
        changed = self.store.set_issue_type("proj-a", "sec-1", "code", "app.py — это код")
        self.assertIn("sec-1 снова открыта", changed["next_action"])
        self.assertIn("заново ничего не проверено", changed["next_action"])
        self.assertIn("new-mission", changed["next_action"])
        status = self.store.status("proj-a")
        self.assertEqual((status["mission"]["status"], self.issues()), ("completed", {"sec-1": "open"}))
        self.assertIn("проблемы открыты: sec-1. Приёмка этого не учитывала и не повторялась", status["next_action"])
        for name in ("closed_step_id", "closed_basis", "closed_at"):  # запись о прежнем закрытии цела
            self.assertEqual(self.issue()[name], closing[name])
        self.assertEqual(self.store.history("proj-a")[1:], history)
        self.next_mission(card("fix"))
        self.fix_code_and_finish()

    def test_open_issue_is_announced_when_the_mission_is_stopped(self):
        self.store.stop_mission("proj-a", "Новый план")
        self.assertIn("перейдут в неё: sec-1", self.store.status("proj-a")["next_action"])


class TestIssueInBothPlaces(IssueTestCase):
    """Проблема и в коде, и в тексте — это две записи: каждую закрывает проверка, которая это место видит."""

    def leak_called_code(self):
        """Утечку в тексте аудитор отнёс к коду: проверка кода закрыла бы её, не увидев текста."""
        self.start([card("report", code_change=False)])
        self.text = self.answer(result_text="Ключ сервиса: abc")
        self.store.apply_result(self.text)
        self.found = self.answer(critical_security_issues=[new_issue("Ключ сервиса в отчёте")])
        return self.store.apply_result(self.found)

    def test_mission_is_accepted_only_after_both_checks(self):
        self.assertIn("нашедший видел и текст (report): её закроет проверка кода, а текста она не касается",
                      self.leak_called_code()["warning"])
        self.next_mission(card("fix"), card("report", code_change=False))
        changed = self.store.set_issue_type("proj-a", "sec-1", "both", "Ключ и в отчёте, и в config.py")
        self.assertEqual((changed["id"], changed["added_issue"]["id"]), ("sec-1", "sec-2"))
        first, second = self.issue(1), self.issue(2)
        self.assertEqual((first["concerns"], second["concerns"]), ("code", "text"))
        self.assertEqual((first["same_as"], second["same_as"]), (["sec-2"], ["sec-1"]))
        own = ("id", "concerns", "same_as")
        self.assertEqual({name: value for name, value in first.items() if name not in own},
                         {name: value for name, value in second.items() if name not in own})

        self.apply()
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("checked by this card:\n| sec-1 (", prompt)
        self.assertIn("does NOT check:\n| sec-2 (", prompt)
        self.assertIn("| sec-1, the same problem in another record: sec-2\n", prompt)
        checked = [{"id": issue_id, "basis": "Ключа нет"} for issue_id in ("sec-1", "sec-2")]
        self.assert_answer_refused(self.answer(resolved_security_issues=checked),
                                   "sec-2 — карточка этого не проверяет", ValidationError)
        self.assertEqual(self.apply()["closed_security_issues"], ["sec-1"])
        self.assertEqual(self.issues(), {"sec-1": "closed", "sec-2": "open"})
        self.apply(result_text="Отчёт без ключа")
        self.assertIn("checked by this card:\n| sec-2 (", self.store.next_prompt("proj-a"))
        closed = self.apply()
        self.assertEqual(closed["closed_security_issues"], ["sec-2"])
        self.assertNotIn("warning", closed)  # обе области проверены
        self.assertEqual(self.apply()["status"], "completed")

    def test_check_of_the_code_alone_does_not_let_the_mission_through(self):
        self.leak_called_code()
        self.next_mission(card("fix"))
        self.apply()
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("If the one who found it also saw the answer text", prompt)
        self.assertIn("the owner will record it with the issue-type command", " ".join(prompt.split()))
        closed = self.apply()
        self.assertEqual(closed["closed_security_issues"], ["sec-1"])
        self.assertIn("Проверка кода закрыла sec-1, но нет ли проблемы и в тексте", closed["warning"])
        self.store.set_issue_type("proj-a", "sec-1", "both", "Ключ был в отчёте")
        self.assertEqual(self.issues(), {"sec-1": "closed", "sec-2": "open"})
        self.assert_answer_refused(self.answer(), "(sec-2)", ValidationError)
        self.next_mission(card("report", code_change=False))
        self.apply(result_text="Отчёт без ключа")
        self.assertEqual(self.apply()["closed_security_issues"], ["sec-2"])
        self.assertEqual(self.apply()["status"], "completed")

    def test_added_record_leads_to_the_text_and_the_state_it_was_checked_against(self):
        self.leak_called_code()
        self.store.set_issue_type("proj-a", "sec-1", "both", "Ключ был в отчёте")
        self.next_mission(card("report", code_change=False))  # проблема перешла из прошлой миссии
        self.apply(result_text="Отчёт без ключа")
        prompt = self.store.next_prompt("proj-a")
        self.assertIn(f"text from step {self.text['step_id']}; repository state for comparison — {BASE})", prompt)
        self.assertIn("history --issue <id> --for-auditor", prompt)
        for issue_id in ("sec-1", "sec-2"):
            with self.subTest(issue=issue_id):
                record = self.store.issue_history("proj-a", issue_id, for_auditor=True)
                self.assertEqual([step["step_id"] for step in record["steps"]],
                                 [self.text["step_id"], self.found["step_id"]])
                self.assertEqual(record["steps"][0]["events"][0]["answer"]["result_text"], "Ключ сервиса: abc")
                self.assertEqual(record["issue"]["opened_repo_sha"], BASE)
                self.assertEqual([event["details"] for event in record["owner_decisions"]], [
                    {"issue": "sec-1", "concerns": "both", "previous": "code", "reason": "Ключ был в отчёте",
                     "added_issue": "sec-2"}])

    def test_second_record_is_added_once_whatever_the_first_one_was(self):
        for concerns, kept, added in (("code", "code", "text"), ("text", "text", "code"), ("unclear", "code", "text")):
            with self.subTest(concerns=concerns):
                project = f"from-{concerns}"
                self.start([card("report", code_change=False)], project, f"m-{concerns}")
                self.apply(project)
                self.apply(project, **REWORK, critical_security_issues=[new_issue("Ключ", concerns)])
                changed = self.store.set_issue_type(project, "sec-1", "both", "Есть и там, и там")
                self.assertEqual((changed["concerns"], changed["added_issue"]["concerns"]), (kept, added))
                for issue_id, other in (("sec-1", "sec-2"), ("sec-2", "sec-1")):
                    self.assert_refused(lambda: self.store.set_issue_type(project, issue_id, "both", "Ещё раз"),
                                        f"уже есть: {other}", StateError)
                self.assertEqual(self.issues(project), {"sec-1": "open", "sec-2": "open"})

    def test_closing_of_the_first_record_does_not_cover_the_second(self):
        self.start([card("report", code_change=False)])
        self.apply()
        self.apply(**REWORK, critical_security_issues=[new_issue("Ключ", "text")])
        self.apply(result_text="Отчёт без ключа")
        self.apply()
        self.store.set_issue_type("proj-a", "sec-1", "both", "Ключ и в config.py")
        self.assertEqual(self.issues(), {"sec-1": "closed", "sec-2": "open"})
        self.assertEqual([self.issue(2)[name] for name in ("closed_step_id", "closed_basis", "closed_at")], [None] * 3)
        self.assert_answer_refused(self.answer(), "(sec-2)", ValidationError)

    def test_issue_in_a_text_found_by_a_check_of_the_code(self):
        self.start([card("report", code_change=False), card("code")])
        for _ in range(3):
            self.apply()
        self.apply(**REWORK, critical_security_issues=[new_issue("Ключ в отчёте", "text")])
        self.assertIsNotNone(self.issue()["opened_sha"])
        self.next_mission(card("report", code_change=False))
        self.apply(result_text="Отчёт без ключа")
        self.assertIn("закрыла sec-1, но нет ли проблемы и в коде, она не проверяла", self.apply()["warning"])

    def test_agent_may_record_both_at_once(self):
        self.start([card("report", code_change=False)])
        self.apply()
        self.assertIn("record it twice", self.store.next_prompt("proj-a"))
        found = self.apply(**REWORK, critical_security_issues=[new_issue("Ключ", "code"), new_issue("Ключ", "text")])
        self.assertNotIn("Тип назвал агент", found["warning"])  # закрывающие проверки увидят оба места
        self.assertEqual([self.issue(number)["same_as"] for number in (1, 2)], [["sec-2"], ["sec-1"]])
        self.apply(result_text="Отчёт без ключа")
        closed = self.apply()
        self.assertEqual(closed["closed_security_issues"], ["sec-2"])
        self.assertNotIn("она не проверяла", closed["warning"])
        self.next_mission(card("fix"))
        self.apply()
        self.assertNotIn("Если нашедший её видел", self.store.next_prompt("proj-a"))  # текстом занята вторая запись
        closed = self.apply()
        self.assertEqual(closed["closed_security_issues"], ["sec-1"])
        self.assertNotIn("warning", closed)


    def test_changing_one_record_cannot_drop_the_check_of_the_other_area(self):
        """После «both» каждую область проверяет своя запись. Сойтись в одной записи не могут — ни сразу, ни потом."""
        self.start([card("report", code_change=False)])
        self.apply(result_text="Ключ сервиса: abc")
        self.apply(**REWORK, critical_security_issues=[new_issue("Ключ сервиса", "text")])
        self.store.set_issue_type("proj-a", "sec-1", "both", "Есть и в config.py")
        self.next_mission(card("fix"), card("report", code_change=False))

        def assert_kept():
            for issue_id, concerns, text in (
                    ("sec-1", "code",
                     "О коде уже есть запись sec-2, и проверку текста после этого никто бы не потребовал"),
                    ("sec-2", "text", "отнести её к тексту нельзя"), ("sec-1", "both", "уже есть: sec-2")):
                with self.subTest(issue=issue_id, concerns=concerns, stage=self.stage()):
                    self.assert_refused(lambda: self.store.set_issue_type("proj-a", issue_id, concerns, "Ключ отозван"),
                                        text, StateError)

        assert_kept()
        self.apply()
        self.assertEqual(self.apply()["closed_security_issues"], ["sec-2"])
        assert_kept()  # запись о коде уже закрыта, но текста её проверка не видела
        self.assertEqual(self.issues(), {"sec-1": "open", "sec-2": "closed"})
        self.apply(result_text="Отчёт без ключа")
        self.assertEqual(self.apply()["closed_security_issues"], ["sec-1"])
        self.assertEqual(self.apply()["status"], "completed")

    def test_records_an_agent_wrote_twice_are_kept_apart_too(self):
        self.start([card("report", code_change=False)])
        self.apply()
        self.apply(**REWORK, critical_security_issues=[
            new_issue("Ключ", "unclear"), new_issue("Ключ", "text"),  # одна проблема
            new_issue("Токен", "text"), new_issue("Токен", "text"), new_issue("Токен")])  # другая: о тексте две записи
        for issue_id, concerns, text in (("sec-1", "text", "проверку кода после этого никто бы не потребовал"),
                                         ("sec-2", "code", "проверку текста после этого никто бы не потребовал"),
                                         ("sec-2", "both", "уже есть: sec-1, concerns: unclear")):
            with self.subTest(issue=issue_id, concerns=concerns):
                self.assert_refused(lambda: self.store.set_issue_type("proj-a", issue_id, concerns, "Причина"), text,
                                    StateError)
        self.store.set_issue_type("proj-a", "sec-1", "code", "Ключ из config.py")
        self.store.set_issue_type("proj-a", "sec-3", "code", "Токен есть и в app.py")  # о тексте остаётся sec-4
        self.assert_refused(lambda: self.store.set_issue_type("proj-a", "sec-4", "code", "Причина"),
                            "О коде уже есть запись sec-3, sec-5", StateError)
        self.assertEqual([self.issue(number)["concerns"] for number in range(1, 6)],
                         ["code", "text", "code", "text", "code"])

    def test_two_records_about_the_code_do_not_replace_the_one_about_the_text(self):
        """Неясную закрывает проверка кода, поэтому рядом с code она о тексте ничего не говорит."""
        self.start([card("report", code_change=False), card("fix")])
        self.apply()
        self.apply(**REWORK, critical_security_issues=[new_issue("Ключ"), new_issue("Ключ", "unclear")])
        for _ in range(3):
            self.apply()
        closed = self.apply()
        self.assertEqual(closed["closed_security_issues"], ["sec-1", "sec-2"])
        self.assertIn("Проверка кода закрыла sec-1, sec-2, но нет ли проблемы и в тексте", closed["warning"])
        self.assertEqual(self.store.set_issue_type("proj-a", "sec-2", "both", "Есть и в отчёте")["added_issue"]["id"],
                         "sec-3")

    def test_leak_in_an_accepted_text_is_not_passed_over_when_called_code(self):
        """Утечку в принятом тексте нашли при проверке кода и отнесли к коду: коммит эту область не покрывает."""
        self.start([card("report", code_change=False), card("code")])
        self.apply(result_text="Ключ сервиса: abc")
        self.apply()
        self.apply()
        found = self.apply(**REWORK, critical_security_issues=[new_issue("Ключ сервиса в отчёте")])
        self.assertIn("отнесена только к коду, хотя нашедший видел и текст (report)", found["warning"])
        self.assertIn("видел и тексты, принятые раньше, — из шага ", self.issue()["opened_context"])
        self.apply()
        self.assertIn("If the one who found it also saw the answer text", self.store.next_prompt("proj-a"))
        closed = self.apply()
        self.assertEqual(closed["closed_security_issues"], ["sec-1"])
        self.assertIn("Проверка кода закрыла sec-1, но нет ли проблемы и в тексте, который видел нашедший её, она не "
                      "проверяла", closed["warning"])
        self.store.set_issue_type("proj-a", "sec-1", "both", "Ключ в отчёте")
        self.assert_answer_refused(self.answer(), "(sec-2)", ValidationError)


class TestOwnerExplanation(IssueTestCase):
    def test_explanation_does_not_confirm_the_type(self):
        """Проблему в коде аудитор назвал «text», владелец сообщил об отзыве токена. Сверять тип по-прежнему нужно."""
        self.start([card("report", code_change=False)])
        self.apply()
        self.apply(**REWORK, critical_security_issues=[new_issue(LEAK, "text")])
        before, said = self.issue(), "Токен отозван"
        self.assert_refused(lambda: self.store.set_issue_type("proj-a", "sec-1", "text", said),
                            "со слов агента. Подтвердить это — значит решить: проблема только в тексте ответа. Её "
                            "закрывает проверка текста, а кода эта проверка не касается", StateError)
        explained = self.store.explain_issue("proj-a", "sec-1", said)
        self.assertIn("Тип проблемы оно не подтверждает и ничего не закрывает", explained["next_action"])
        self.assertEqual(self.issue(), {**before, "owner_explanation": said})
        self.assert_refused(lambda: self.store.explain_issue("proj-a", "sec-1", said), "уже такое", StateError)
        for _ in range(3):
            prompt = self.store.next_prompt("proj-a")
            for text in ("| sec-1 (affects text — by the agent's word; ", f"| sec-1, owner explanation: {said}\n",
                         TestTypeNamedByAnAgent.DOUBT):
                self.assertIn(text, prompt)
            answered = self.apply()
            if answered["closed_security_issues"]:
                self.assertIn("закрыла sec-1, но нет ли проблемы и в коде, она не проверяла", answered["warning"])
        self.assertEqual(self.stage(), "completed")
        self.assertTrue(self.issue()["concerns_set_by"].startswith("агент"))

    def test_confirmation_says_what_exactly_was_decided(self):
        self.start([card("report", code_change=False)])
        self.apply()
        self.apply(**REWORK, critical_security_issues=[
            new_issue("Ключ", "text"), new_issue("Токен", "code"), new_issue("Пароль", "code"),
            new_issue("Пароль", "text"), new_issue("Чей-то ключ", "unclear")])
        only = "проблема только в {}. Её закрывает проверка {}, а {} эта проверка не касается"
        for number, concerns, meaning in (
                (1, "text", only.format("тексте ответа", "текста", "кода")),
                (2, "code", only.format("коде", "кода", "текста")),
                (3, "code", "эта запись — о коде, а о тексте ответа — sec-4. Каждую закрывает своя проверка"),
                (4, "text", "эта запись — о тексте ответа, а о коде — sec-3. Каждую закрывает своя проверка")):
            with self.subTest(issue=number):
                issue_id, reason = f"sec-{number}", "Сверил с описанием"
                self.assert_refused(lambda: self.store.set_issue_type("proj-a", issue_id, concerns, reason),
                                    f"значит решить: {meaning}, и предупреждать об этом программа перестанет",
                                    StateError)
                changed = self.store.set_issue_type("proj-a", issue_id, concerns, reason, confirm=True)
                self.assertIn(f"Ваше решение о {issue_id}: {meaning}. Это ваше мнение, а не проверка.",
                              changed["next_action"])
                self.assertEqual((changed["concerns_set_by"], changed["concerns_reason"], changed["status"]),
                                 ("владелец; это его решение, а не проверка", reason, "open"))
                self.assertEqual(self.store.history("proj-a")[0]["details"], {
                    "issue": issue_id, "concerns": concerns, "previous": concerns, "reason": reason, "confirmed": True})
                self.assert_refused(lambda: self.store.set_issue_type("proj-a", issue_id, concerns, "Ещё раз",
                                                                      confirm=True), "это ваше решение", StateError)
        self.store.explain_issue("proj-a", "sec-5", "Ключ отозван")  # неясную пояснение не проясняет
        self.assertEqual((self.issue(5)["concerns"], self.issue(5)["concerns_set_by"]), ("unclear", None))

    def test_revoked_secret_is_told_to_the_auditor_but_closes_nothing(self):
        self.start([card("code")])
        self.apply()
        self.apply(**REWORK, critical_security_issues=[new_issue("Токен в истории git")])
        self.assertIn("it must be revoked", self.store.next_prompt("proj-a"))
        self.apply()
        self.assertIn("ask the owner to revoke the secret", self.store.next_prompt("proj-a"))
        said = ["Токен отозван", "Токен отозван, запросов с ним в журнале сервиса нет"]
        for reason in said:
            changed = self.store.explain_issue("proj-a", "sec-1", reason)
            self.assertEqual((changed["status"], changed["owner_explanation"]), ("open", reason))
            prompt = self.store.next_prompt("proj-a")
            self.assertIn(f"| sec-1, owner explanation: {reason}\n", prompt)
            self.assertIn("The owner's words are not a check", prompt)
            self.assertIn("do not close it, even if the owner accepted", prompt)
        self.assert_answer_refused(self.answer(resolved_security_issues=[]), "не подтверждено закрытие",
                                   ValidationError)  # слов владельца для закрытия мало
        self.assertEqual(self.apply()["closed_security_issues"], ["sec-1"])
        self.assertEqual(self.issue()["closed_basis"], "Проверено запуском")  # основание — слова аудитора
        for for_auditor in (False, True):  # решения, которые заменили в промпте, остались в истории
            record = self.store.issue_history("proj-a", "sec-1", for_auditor=for_auditor)
            self.assertEqual(([event["details"]["reason"] for event in record["owner_explanations"]],
                              record["owner_decisions"]), (said, []))


class TestWhichCardClosesTheIssue(IssueTestCase):
    """Проблему обязан закрыть аудит первой подходящей карточки, даже если карточка о другом."""

    def assert_stuck(self):
        """Честно получить pass карточка не может: проблему она не устранила, а без закрытия будет отказ."""
        self.apply()
        self.assert_answer_refused(self.answer(resolved_security_issues=[]), "не подтверждено закрытие",
                                   ValidationError)

    def test_owner_is_warned_about_the_order_of_cards_and_the_way_out_works(self):
        report, other = card("report", code_change=False), card("other", code_change=False)
        self.start([report])
        self.apply()
        self.apply(**REWORK, critical_security_issues=[new_issue("Ключ в отчёте", "text")])
        self.store.stop_mission("proj-a", "Новый план")
        self.store.new_mission("proj-a", "Дальше", BASE)
        self.assertIn("The audit of the first such card must close it", self.store.next_prompt("proj-a"))
        warning = self.apply(cards=[other, report])["warning"]
        for text in ("обязан закрыть аудит первой подходящей карточки: sec-1 — other.", "командой stop"):
            self.assertIn(text, warning)
        self.assert_stuck()
        self.assertIn("sec-1 — report.", self.next_mission(report, other)["warning"])
        for closed in (["sec-1"], []):
            self.apply(result_text="Отчёт без ключа")
            self.assertEqual(self.apply()["closed_security_issues"], closed)
        self.assertEqual(self.apply()["status"], "completed")

    def test_plan_without_open_issues_needs_no_warning(self):
        self.start([card("report", code_change=False)])
        self.store.stop_mission("proj-a", "Новый план")
        self.assertNotIn("warning", self.next_mission(card("report", code_change=False)))

    def test_issue_in_an_accepted_text_has_a_way_out(self):
        first, second = card("report1", code_change=False), card("report2", code_change=False)
        self.start([first, second])
        for _ in range(3):
            self.apply()
        self.assertIn("name that card", self.store.next_prompt("proj-a"))
        warning = self.apply(**REWORK, critical_security_issues=[new_issue("Ключ в report1", "text")])["warning"]
        for text in ("в уже принятом тексте (report1)", "обязан аудит карточки report2", "командой stop"):
            self.assertIn(text, warning)
        self.assertIn("If the problem is in another text and yours will not replace it", self.store.next_prompt("proj-a"))
        self.assert_stuck()
        self.assertIn("another card must\nreplace that text", self.store.next_prompt("proj-a"))
        self.next_mission(first, second)
        for closed in (["sec-1"], []):
            self.apply(result_text="Отчёт без ключа")
            self.assertEqual(self.apply()["closed_security_issues"], closed)
        self.assertEqual(self.apply()["status"], "completed")

    def test_way_out_depends_on_the_cards_that_are_left(self):
        text, code = card("report1", code_change=False), card("code")
        for number, (name, cards, concerns, expected) in enumerate((
                ("дальше есть текст", [text, code, card("report2", code_change=False)], "text",
                 "обязан аудит карточки report2"),
                ("дальше текста нет", [text, code], "text", "В новой миссии она должна идти первой"),
                ("принятых текстов нет", [code, text], "text", None),
                ("проблема в коде", [text, card("report2", code_change=False)], "code", None))):
            with self.subTest(name):
                self.start(cards, f"p-{number}", f"m-{number}")
                for _ in range(3):
                    self.apply(f"p-{number}")
                leak = [new_issue("Ключ", concerns)]
                warning = self.apply(f"p-{number}", **REWORK, critical_security_issues=leak)["warning"]
                self.assertEqual("в уже принятом тексте (report1)" in warning, expected is not None)
                self.assertEqual("в уже принятом тексте" in warning, expected is not None)
                self.assertIn(expected or "Новая проблема отнесена только к", warning)


class TestClosedWhereItWasFound(IssueTestCase):
    """Закрытие без изменений возможно — например, ложная тревога, — но исправлением его называть нельзя."""

    def assert_noted(self, closed, where, where_en):
        """Предупреждение и status — по-русски, промпт агента — по-английски."""
        note = f"Закрыта на {where}: возможно, это ложная тревога, но исправление не доказано"
        note_en = f"Closed on the {where_en}: possibly a false alarm, but the fix is not proven"
        self.assertEqual(closed["closed_security_issues"], ["sec-1"])
        self.assertIn(f"sec-1: {note}.", closed["warning"])
        self.assertEqual((self.issue()["status"], self.issue()["note"]), ("closed", note))
        self.assertIn(f"| sec-1. {note_en} (mission ", self.store.next_prompt("proj-a"))
        self.assertEqual(self.apply()["status"], "completed")

    def test_same_commit_in_the_next_mission(self):
        self.start([card("code")])
        result = self.answer()
        self.store.apply_result(result)
        self.apply()
        self.apply(decision="reject", critical_security_issues=[new_issue(LEAK)])
        self.next_mission(card("fix"))
        self.apply(sha=result["sha"])
        self.assert_noted(self.apply(), "том же коммите, где её нашли", "same commit where it was found")

    def test_same_text_sent_again(self):
        self.start([card("report", code_change=False)])
        self.apply(result_text="Ключ сервиса: abc")
        self.apply(**REWORK, critical_security_issues=[new_issue("Ключ в отчёте", "text")])
        self.apply(result_text="Ключ сервиса: abc")
        self.assert_noted(self.apply(), "том же тексте, где её нашли", "same text where it was found")

    def test_text_accepted_before_the_issue_was_found_in_it(self):
        """Проблему в тексте карточки a нашли при проверке карточки b, а новая миссия вернула дословно тот же текст."""
        for checked in (card("b", code_change=False), card("b")):
            with self.subTest(code_change=checked["code_change"]):
                project = f"proj-{checked['code_change']}".lower()
                self.start([card("a", code_change=False), checked], project, f"{project}-1")
                leaked = self.answer(project, result_text="Ключ сервиса: abc")
                self.store.apply_result(leaked)
                self.apply(project)
                self.apply(project, **({} if checked["code_change"] else {"result_text": "Другой текст"}))
                self.apply(project, **REWORK, critical_security_issues=[new_issue("Ключ в тексте карточки a", "text")])
                shown = self.store.issue_history(project, "sec-1", for_auditor=True)
                self.assertEqual(shown["steps"][0]["events"][0]["answer"]["result_text"], "Ключ сервиса: abc")
                self.assertIn(f"видел и тексты, принятые раньше, — из шага {leaked['step_id']}",
                              shown["issue"]["opened_context"])
                self.store.stop_mission(project, "Новый план")
                self.store.new_mission(project, "Заменить текст", BASE)
                self.apply(project, cards=[card("a", code_change=False)])
                self.apply(project, result_text="Ключ сервиса: abc")
                closed = self.apply(project)
                self.assertEqual(closed["closed_security_issues"], ["sec-1"])
                note = ("Закрыта на тексте, который приняли ещё до того, как её нашли: возможно, это ложная "
                        "тревога, но исправление не доказано")
                note_en = ("Closed on the text accepted before it was found: possibly a false alarm, "
                           "but the fix is not proven")
                self.assertIn(f"sec-1: {note}.", closed["warning"])
                self.assertIn(f"| sec-1. {note_en} (mission ", self.store.next_prompt(project))

    def test_note_is_not_repeated_when_another_issue_is_closed(self):
        self.start([card("report", code_change=False), card("report2", code_change=False)])
        for _ in range(2):  # ложная тревога, а потом настоящая утечка в другой карточке
            self.apply(result_text="Ключ сервиса: abc")
            self.apply(**REWORK, critical_security_issues=[new_issue("Ключ в отчёте", "text")])
            self.apply(result_text="Ключ сервиса: abc" if len(self.issues()) == 1 else "Отчёт без ключа")
            closed = self.apply()
        self.assertEqual(closed["closed_security_issues"], ["sec-2"])
        self.assertIsNotNone(self.issue()["note"])
        self.assertNotIn("sec-1", closed["warning"])

    def test_new_result_needs_no_note(self):
        self.start([card("report", code_change=False)])
        self.apply(result_text="Ключ сервиса: abc")
        self.apply(**REWORK, critical_security_issues=[new_issue("Ключ в отчёте", "text")])
        self.apply(result_text="Отчёт без ключа")
        self.assertNotIn("исправление не доказано", self.apply()["warning"])
        self.assertIsNone(self.issue()["note"])


if __name__ == "__main__":
    unittest.main()
