"""Процесс: шаги, доработка, разъяснения, критичные проблемы, история и остановка."""

from __future__ import annotations

import sqlite3
import unittest
from contextlib import closing

from arena_orchestrator.errors import StateError, ValidationError
from arena_orchestrator.process import MAX_ATTEMPTS, MAX_CLARIFICATIONS
from arena_orchestrator.store import Store
from support import BASE, REPO, StoreTestCase, card

QUESTION = {"verdict": "clarification", "clarification_question": "Нужна ли точка в конце?"}
REWORK = {"verdict": "rework", "remarks": ["Нет теста на пустое имя"]}
LEAK = "Токен пишется в лог открытым текстом"


class TestStepBinding(StoreTestCase):
    def test_stale_pass_after_clarification_is_refused(self):
        for code_change in (True, False):
            project = f"code-{code_change}"
            with self.subTest(code_change=code_change):
                self.start([card(code_change=code_change)], project, f"m-{code_change}")
                self.apply(project)
                stale_pass = self.answer(project)
                self.apply(project, **QUESTION)
                self.assert_answer_refused(stale_pass, "устарел", StateError)
                self.apply(project)
                self.assertEqual(self.stage(project), "awaiting_auditor")
                self.assert_answer_refused(stale_pass, "устарел", StateError)
                fresh_pass = self.answer(project)
                self.assertNotEqual(fresh_pass["step_id"], stale_pass["step_id"])
                self.assertEqual({**fresh_pass, "step_id": ""}, {**stale_pass, "step_id": ""})
                self.store.apply_result(fresh_pass)
                self.assertEqual(self.stage(project), "awaiting_final_acceptance")

    def test_same_text_on_different_steps_is_not_a_duplicate(self):
        self.start([card(code_change=False)])
        for stage in ("awaiting_auditor", "awaiting_executor", "awaiting_auditor"):  # тот же текст дважды
            result = self.apply(**(REWORK if stage == "awaiting_executor" else {}))
            self.assertTrue(result["applied"])
            self.assertEqual(result["stage"], stage)
        for _ in range(2):  # тот же вопрос и тот же ответ дважды
            self.assertEqual(self.apply(**QUESTION)["stage"], "awaiting_clarification")
            self.assertEqual(self.apply()["stage"], "awaiting_auditor")

    def test_repeat_of_applied_answer_changes_nothing_at_any_time(self):
        self.start()
        executor_answer = self.answer()
        self.store.apply_result(executor_answer)
        final_answer = None
        for changes in (None, REWORK, {}, {}, {}):
            if changes is not None:
                final_answer = self.answer(**changes)
                self.store.apply_result(final_answer)
            before = self.store.history("proj-a")
            repeated = self.store.apply_result(dict(reversed(executor_answer.items())))
            self.assertEqual((repeated["applied"], repeated["duplicate"]), (False, True))
            self.assertIn("Нового перехода нет", repeated["message"])
            self.assertEqual(self.store.history("proj-a"), before)
        self.assertEqual(self.stage(), "completed")
        self.assertTrue(self.store.apply_result(final_answer)["duplicate"])

    def test_different_answer_to_closed_step_is_refused(self):
        self.start()
        self.apply()
        first = self.answer()
        second = self.answer(**REWORK)
        self.store.apply_result(first)
        self.assert_answer_refused(second, "уже закрыт другим ответом", StateError)

    def test_step_id_is_required_and_must_exist(self):
        self.start()
        answer = self.answer()
        self.assert_answer_refused({**answer, "step_id": "step-2-0000000000000000"}, "такого шага", StateError)
        del answer["step_id"]
        self.assert_answer_refused(answer, "step_id: обязательное поле", ValidationError)

    def test_other_project_mission_card_and_attempt_are_refused(self):
        self.start()
        self.start(project="proj-b", mission="mission-b")
        answer = self.answer()
        for field, value in (("mission_id", "mission-b"), ("mission_id", "mission-x"), ("project_id", "proj-b"),
                             ("card_id", "card-2"), ("attempt", 2), ("attempt", True), ("attempt", "1")):
            with self.subTest(field=field, value=value):
                self.assert_answer_refused({**answer, field: value}, field, ValidationError)
        self.assert_answer_refused({**answer, "project_id": "proj-b", "mission_id": "mission-b"}, "project_id")
        self.assertTrue(self.store.apply_result(answer)["applied"])
        self.assertEqual(self.stage("proj-b"), "awaiting_executor")

    def test_answer_of_wrong_type_is_refused(self):
        self.start()
        self.assert_answer_refused({**self.answer(), "type": "final_acceptance"}, "ожидается ответ executor_result")
        self.assert_answer_refused({**self.answer(), "type": "unknown"}, "type")

    def test_auditor_must_name_the_checked_sha(self):
        self.start()
        self.apply(sha="AB" * 20)
        self.assert_answer_refused(self.answer(sha=BASE), "на проверку передан", ValidationError)
        self.assertEqual(self.apply(sha="ab" * 20)["stage"], "awaiting_final_acceptance")


class TestRework(StoreTestCase):
    def test_executor_and_next_auditor_get_what_to_recheck(self):
        self.start([card(criteria=("Приветствие верное", "Есть тест"))])
        rejected = self.answer()["sha"]
        self.apply(summary="ОПРАВДАНИЕ")
        self.apply(**REWORK, criteria_results=[
            {"criterion": 1, "result": "met", "basis": "Запустил"},
            {"criterion": 2, "result": "not_met", "basis": "Файла с тестом нет"}])
        prompt = self.store.next_prompt("proj-a")
        for text in ("Попытка: 2 из 3", "remark-1 (попытка 1): Нет теста на пустое имя",
                     f"Отклонённый SHA: {rejected}", "2 (not_met): Файла с тестом нет"):
            self.assertIn(text, prompt)
        self.apply(summary="ОПРАВДАНИЕ")
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("Пункты для перепроверки", prompt)
        self.assertIn("remark-1 (попытка 1): Нет теста на пустое имя", prompt)
        self.assertNotIn("ОПРАВДАНИЕ", prompt)

    def test_result_must_be_a_new_commit(self):
        self.start([card("one"), card("two")])
        self.assert_answer_refused(self.answer(sha=BASE), "базовый", ValidationError)
        rejected = self.answer()["sha"]
        self.apply()
        self.apply(**REWORK)
        self.assert_answer_refused(self.answer(sha=rejected.upper()), "уже отклонён", ValidationError)
        accepted = self.answer()["sha"]
        self.apply()
        self.apply()
        self.assertIn(f"Базовый SHA: {accepted} (принятый результат карточки one)", self.store.next_prompt("proj-a"))
        self.assert_answer_refused(self.answer(sha=accepted), "уже принятый", ValidationError)
        self.apply()
        self.assertIn(f"git diff {accepted} ", self.store.next_prompt("proj-a"))

    def test_next_card_starts_afresh_and_sees_previous_results(self):
        self.start([card("one"), card("two", code_change=False), card("three")])
        self.apply()
        self.apply(**REWORK)
        accepted = self.answer()["sha"]
        self.apply()
        self.apply()
        self.assertEqual((self.answer()["card_id"], self.answer()["attempt"]), ("two", 1))
        self.assertNotIn("Нет теста на пустое имя", self.store.next_prompt("proj-a"))
        self.apply(result_text="Решение: хранить имя в UTF-8")
        self.apply()
        for role in ("Executor", "Auditor"):
            prompt = self.store.next_prompt("proj-a")
            self.assertIn(role, prompt)
            self.assertIn(f"one — Карточка one: {accepted}", prompt)
            self.assertIn("Решение: хранить имя в UTF-8", prompt)
            self.assertIn(f"Базовый SHA: {accepted} (принятый результат карточки one)", prompt)
            self.apply()

    def test_pass_needs_every_criterion_and_remark_confirmed(self):
        self.start([card(criteria=("Первый", "Второй"))])
        self.apply()
        self.apply(**REWORK)
        self.apply()
        good = self.answer()
        met = good["criteria_results"]
        for changes, text in (
                ({"criteria_results": met[:1]}, "нет для: 2"),
                ({"criteria_results": [met[0], {**met[1], "result": "not_checked"}]}, "нет для: 2"),
                ({"criteria_results": [met[0], met[0]]}, "указан дважды"),
                ({"criteria_results": [met[0], {**met[1], "criterion": 3}]}, "критерии с 1 по 2"),
                ({"criteria_results": [met[0], {**met[1], "basis": " "}]}, "basis"),
                ({"resolved_remarks": []}, "нет для: remark-1"),
                ({"resolved_remarks": [{"id": "remark-1", "basis": ""}]}, "basis"),
                ({"resolved_remarks": [*good["resolved_remarks"], {"id": "remark-9", "basis": "x"}]}, "remark-9")):
            with self.subTest(text=text):
                self.assert_answer_refused({**good, **changes}, text, ValidationError)
        self.assertTrue(self.store.apply_result(good)["applied"])

    def test_rework_needs_a_remark(self):
        self.start()
        self.apply()
        for remarks in ([], ["  "], "замечание", None):
            with self.subTest(remarks=remarks):
                self.assert_answer_refused(self.answer(verdict="rework", remarks=remarks), "remarks")

    def test_attempts_run_out_and_owner_decides(self):
        self.start()
        for attempt in range(1, MAX_ATTEMPTS + 1):
            self.assertEqual(self.answer()["attempt"], attempt)
            self.apply()
            last = self.apply(**REWORK)
        self.assertEqual((last["status"], last["stop_kind"], last["step_id"]), ("stopped", "attempts_exhausted", None))
        self.assert_refused(lambda: self.store.next_prompt("proj-a"), "нет активной миссии", StateError)
        self.store.new_mission("proj-a", "Другая цель", BASE, "mission-2")
        self.assertEqual(self.stage(), "mission_proposal")


class TestClarification(StoreTestCase):
    def test_reviewer_and_auditor_get_question_and_answer(self):
        self.start([card(criteria=("Приветствие верное",))])
        checked = self.answer()["sha"]
        audited_step = self.answer()["step_id"]
        self.apply()
        self.apply(**QUESTION, remarks=["Проверить регистр букв"])
        prompt = self.store.next_prompt("proj-a")
        for text in ("Нужна ли точка в конце?", "Описание card-1", "Приветствие верное", "Проверить регистр букв",
                     f"Проверяемый SHA: {checked}", f"Базовый SHA: {BASE}", "ТОЛЬКО ЧТЕНИЕ"):
            self.assertIn(text, prompt)
        self.assertEqual(self.apply(answer="Точка не нужна.")["stage"], "awaiting_auditor")
        prompt = self.store.next_prompt("proj-a")
        for text in ("Нужна ли точка в конце?", "Точка не нужна.", f"Проверяемый SHA: {checked}",
                     f"результат шага: {audited_step}", "remark-1 (попытка 1): Проверить регистр букв"):
            self.assertIn(text, prompt)
        self.apply(**REWORK)  # исправление — только через явный rework
        prompt = self.store.next_prompt("proj-a")
        for text in ("Точка не нужна.", "Проверить регистр букв", "Нет теста на пустое имя", "Попытка: 2 из 3"):
            self.assertIn(text, prompt)

    def test_clarifications_and_attempts_are_counted_separately(self):
        self.start([card("one"), card("two")])
        self.apply()
        for _ in range(MAX_CLARIFICATIONS):
            self.assertEqual(self.apply(**QUESTION)["stage"], "awaiting_clarification")
            self.assertEqual(self.answer()["attempt"], 1)
            self.apply()
        self.assertEqual(self.apply(**REWORK)["stage"], "awaiting_executor")
        self.assertEqual(self.apply()["stage"], "awaiting_auditor")
        progress = self.store.status("proj-a")["mission"]["current_card"]
        self.assertEqual((progress["attempt"], progress["clarifications"]), ("2 из 3", "3 из 3"))
        stopped = self.apply(**QUESTION)  # новая попытка не вернула разъяснения
        self.assertEqual((stopped["status"], stopped["stop_kind"]), ("stopped", "clarifications_exhausted"))
        self.assertEqual(self.store.history("proj-a")[0]["answer"]["clarification_question"],
                         QUESTION["clarification_question"])

    def test_next_card_has_its_own_clarifications(self):
        self.start([card("one"), card("two")])
        self.apply()
        for _ in range(MAX_CLARIFICATIONS):
            self.apply(**QUESTION)
            self.apply()
        self.apply()
        self.apply()
        self.assertEqual(self.apply(**QUESTION)["stage"], "awaiting_clarification")

    def test_all_clarifications_of_the_card_are_kept(self):
        self.start()
        self.apply()
        for number in (1, 2):
            self.apply(verdict="clarification", clarification_question=f"Вопрос номер {number}?")
            self.apply(answer=f"Ответ номер {number}.")
        for_auditor = self.store.next_prompt("proj-a")
        self.apply(**REWORK)
        for prompt in (for_auditor, self.store.next_prompt("proj-a")):
            for text in ("Вопрос номер 1?", "Ответ номер 1.", "Вопрос номер 2?", "Ответ номер 2."):
                self.assertIn(text, prompt)

    def test_question_and_answer_cannot_be_empty(self):
        self.start()
        self.apply()
        self.assert_answer_refused(self.answer(verdict="clarification"), "clarification_question")
        self.assert_answer_refused(self.answer(**REWORK, clarification_question="Вопрос?"), "clarification_question")
        self.apply(**QUESTION)
        self.assert_answer_refused(self.answer(answer="  "), "answer")


class TestSecurityIssues(StoreTestCase):
    def test_issue_blocks_pass_until_audit_confirms_closure(self):
        for verdict in (REWORK, QUESTION):
            project = verdict["verdict"]
            with self.subTest(verdict=project):
                self.start(project=project, mission=f"m-{project}")
                found_on = self.answer(project)["sha"]
                self.apply(project)
                opened = self.apply(project, **verdict, critical_security_issues=[LEAK])
                self.assertEqual(opened["opened_security_issues"], ["sec-1"])
                self.assertIn(LEAK, self.store.next_prompt(project))
                fixed = self.answer(project).get("sha", found_on)
                self.apply(project)
                self.assertIn(LEAK, self.store.next_prompt(project))
                good = self.answer(project)
                self.assert_answer_refused({**good, "resolved_security_issues": []},
                                           "(sec-1). Аудитору нужно вернуть валидный rework или clarification",
                                           ValidationError)
                self.assert_answer_refused(
                    {**good, "resolved_security_issues": [{"id": "sec-1", "basis": " "}]}, "basis", ValidationError)
                self.assertEqual(self.issues(project), {"sec-1": "open"})
                good["resolved_security_issues"] = [{"id": "sec-1", "basis": "grep по логам пуст"}]
                closed = self.store.apply_result(good)
                self.assertEqual(closed["closed_security_issues"], ["sec-1"])
                issue = self.store.status(project)["security_issues"][0]
                self.assertEqual((issue["status"], issue["opened_sha"], issue["closed_sha"], issue["closed_basis"],
                                  issue["closed_step_id"]),
                                 ("closed", found_on, fixed, "grep по логам пуст", good["step_id"]))
                final = self.store.next_prompt(project)
                self.assertIn(LEAK, final)
                self.assertIn("grep по логам пуст", final)
                self.assertEqual(self.apply(project)["stage"], "completed")

    def test_refused_pass_saves_nothing_and_says_what_to_return(self):
        self.start()
        self.apply()
        self.assert_answer_refused(self.answer(critical_security_issues=[LEAK]), "rework или clarification",
                                   ValidationError)
        self.assertEqual(self.issues(), {})
        self.apply(verdict="rework", critical_security_issues=[LEAK])  # отдельное замечание не требуется
        self.assertEqual(self.issues(), {"sec-1": "open"})

    def test_closure_is_recorded_only_with_pass_and_only_for_open_issues(self):
        self.start()
        self.apply()
        self.apply(**REWORK, critical_security_issues=[LEAK])
        self.apply()
        closure = [{"id": "sec-1", "basis": "Проверено"}]
        for verdict in (REWORK, QUESTION):
            self.assert_answer_refused(self.answer(**verdict, resolved_security_issues=closure), "только вместе с pass")
        for wrong in ([*closure, {"id": "sec-2", "basis": "x"}], closure * 2):
            self.assert_answer_refused(self.answer(resolved_security_issues=wrong), "resolved_security_issues")
        self.assertEqual(self.issues(), {"sec-1": "open"})

    def test_open_issue_survives_stop_and_blocks_next_mission(self):
        self.start()
        self.apply()
        self.apply(**REWORK, critical_security_issues=[LEAK])
        self.store.stop_mission("proj-a", "Меняем план")
        self.store.new_mission("proj-a", "Исправить утечку", BASE, "mission-2")
        self.assertIn(LEAK, self.store.next_prompt("proj-a"))
        self.apply()
        self.assertIn(LEAK, self.store.next_prompt("proj-a"))
        self.apply()
        self.assert_answer_refused(self.answer(resolved_security_issues=[]), "sec-1", ValidationError)
        self.apply()
        self.assertEqual(self.issues(), {"sec-1": "closed"})

    def test_issues_of_different_projects_are_independent(self):
        self.start()
        self.start(project="proj-b", mission="mission-b")
        self.start(project="proj-c", mission="mission-c")
        for project in ("proj-a", "proj-b"):
            self.apply(project)
            self.apply(project, **REWORK, critical_security_issues=[LEAK])
        self.apply("proj-b")
        self.apply("proj-b")
        self.assertEqual((self.issues("proj-a"), self.issues("proj-b")), ({"sec-1": "open"}, {"sec-1": "closed"}))
        self.apply("proj-c")
        self.assertNotIn(LEAK, self.store.next_prompt("proj-c"))
        self.assertEqual(self.apply("proj-c")["stage"], "awaiting_final_acceptance")

    def test_issue_closed_on_first_card_stays_visible_until_the_end(self):
        self.start([card("one"), card("two")])
        self.apply()
        self.apply(**REWORK, critical_security_issues=[LEAK])
        self.apply()
        self.assertEqual(self.apply()["closed_security_issues"], ["sec-1"])
        self.assertEqual(self.issues(), {"sec-1": "closed"})
        self.assertNotIn(LEAK, self.store.next_prompt("proj-a"))
        self.apply()
        self.assertIn(LEAK, self.store.next_prompt("proj-a"))  # аудитор следит, чтобы она не вернулась
        self.apply()
        self.assertIn(LEAK, self.store.next_prompt("proj-a"))

    def test_issue_from_the_answer_that_stops_the_mission_is_saved(self):
        for verdict, limit, kind in ((REWORK, MAX_ATTEMPTS - 1, "attempts_exhausted"),
                                     (QUESTION, MAX_CLARIFICATIONS, "clarifications_exhausted")):
            project = verdict["verdict"]
            with self.subTest(verdict=project):
                self.start(project=project, mission=f"m-{project}")
                self.apply(project)
                for _ in range(limit):
                    self.apply(project, **verdict)
                    self.apply(project)
                stopped = self.apply(project, **verdict, critical_security_issues=[LEAK])
                self.assertEqual((stopped["stop_kind"], stopped["opened_security_issues"]), (kind, ["sec-1"]))
                self.assertEqual(self.issues(project), {"sec-1": "open"})

    def test_accept_is_refused_while_any_issue_is_open(self):
        self.start()
        self.apply()
        audit = self.answer()["step_id"]
        self.apply()
        # Обычным путём сюда с открытой проблемой не попасть: pass её не пропустит.
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("INSERT INTO security_issues (project_id, number, mission_id, description, opened_step_id,"
                         " opened_at) VALUES ('proj-a', 1, 'mission-a', ?, ?, '')", (LEAK, audit))
        self.assertIn(LEAK, self.store.next_prompt("proj-a"))
        self.assert_answer_refused(self.answer(), "accept невозможен", ValidationError)
        self.assertEqual(self.apply(decision="reject", remarks=["Утечка"])["status"], "stopped")
        self.assertEqual(self.issues(), {"sec-1": "open"})

    def test_final_reject_saves_new_issue_for_next_mission(self):
        self.start()
        self.apply()
        self.apply()
        self.assert_answer_refused(self.answer(critical_security_issues=[LEAK]), "accept невозможен", ValidationError)
        rejected = self.apply(decision="reject", critical_security_issues=[LEAK])
        self.assertEqual((rejected["status"], rejected["stop_kind"]), ("stopped", "final_rejected"))
        self.store.new_mission("proj-a", "Исправить утечку", BASE)
        self.assertIn(LEAK, self.store.next_prompt("proj-a"))

    def test_code_issue_on_card_without_code_warns_owner(self):
        self.start([card(code_change=False)])
        self.apply()
        self.assertIn("stop", self.apply(**REWORK, critical_security_issues=[LEAK])["warning"])
        self.assertIn("сообщи владельцу", self.store.next_prompt("proj-a"))


class TestHistoryStopAndPause(StoreTestCase):
    def test_every_accepted_answer_is_kept_in_full(self):
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.new_mission("proj-a", "Исходный запрос", BASE, "mission-a")
        sent = []
        for changes in ({}, {"summary": "Подробный рассказ"}, {**REWORK, "critical_security_issues": [LEAK]}, {},
                        QUESTION, {"answer": "Пояснение"}, {"remarks": ["Можно короче"]}, {}):
            sent.append(self.answer(**changes))
            self.store.apply_result(sent[-1])
        events = self.store.history("proj-a")[::-1]
        self.assertEqual([event["answer"] for event in events if event["answer"]], sent)
        self.assertEqual([event["event_type"] for event in events], [
            "project_created", "mission_started", "mission_proposal_applied", "executor_result_applied",
            "auditor_rework", "executor_result_applied", "auditor_clarification", "clarification_answer_applied",
            "auditor_pass", "final_acceptance_applied"])
        self.assertEqual(events[1]["details"]["goal"], "Исходный запрос")
        self.assertEqual(events[4]["details"]["opened_security_issues"], ["sec-1"])
        self.assertEqual(events[8]["details"]["closed_security_issues"], ["sec-1"])
        self.assertEqual(events[4]["stage_to"], "awaiting_executor")

    def test_owner_stops_mission_and_starts_another(self):
        self.start()
        unused = self.answer()
        for reason in ("", "   ", None):
            self.assert_refused(lambda: self.store.stop_mission("proj-a", reason), "reason", ValidationError)
        self.store.pause("proj-a")
        before = self.store.history("proj-a")
        stopped = self.store.stop_mission("proj-a", "Задача больше не нужна")
        self.assertEqual((stopped["status"], stopped["stop_kind"], stopped["paused"]), ("stopped", "owner", False))
        event, *rest = self.store.history("proj-a")
        self.assertEqual(rest, before)
        self.assertEqual((event["event_type"], event["details"]["reason"], event["details"]["cancelled_step_id"]),
                         ("stopped_by_owner", "Задача больше не нужна", unused["step_id"]))
        self.assert_answer_refused(unused, "отменён остановкой", StateError)
        self.assert_refused(lambda: self.store.stop_mission("proj-a", "Ещё раз"), "нет активной миссии", StateError)
        self.store.new_mission("proj-a", "Новая цель", BASE, "mission-2")
        self.assertEqual(self.store.history("proj-a")[1:], [event, *before])
        self.assert_answer_refused(unused, "отменён остановкой", StateError)
        self.assertEqual(self.stage(), "mission_proposal")

    def test_pause_keeps_the_step(self):
        self.start()
        self.apply()
        self.apply(**QUESTION)
        answer = self.answer()
        paused = self.store.pause("proj-a")
        self.assertEqual((paused["step_id"], paused["stage"]), (answer["step_id"], "awaiting_clarification"))
        self.assert_answer_refused(answer, "приостановлен", StateError)
        self.assert_refused(lambda: self.store.next_prompt("proj-a"), "приостановлен", StateError)
        self.assert_refused(lambda: self.store.pause("proj-a"), "уже приостановлена", StateError)
        resumed = Store(self.db).resume("proj-a")
        self.assertEqual((resumed["step_id"], resumed["paused"]), (answer["step_id"], False))
        self.assert_refused(lambda: self.store.resume("proj-a"), "не приостановлена", StateError)
        self.assertTrue(self.store.apply_result(answer)["applied"])

    def test_final_reject_needs_remarks_and_stops(self):
        self.start()
        self.apply()
        self.apply()
        self.assert_answer_refused(self.answer(decision="reject"), "reject требует", ValidationError)
        self.assert_answer_refused(self.answer(card_reviews=[]), "нет для: card-1", ValidationError)
        review = {"card_id": "card-1", "result": "not_confirmed", "basis": "Нет теста"}
        self.assert_answer_refused(self.answer(card_reviews=[review]), "нет для: card-1", ValidationError)
        rejected = self.apply(decision="reject", card_reviews=[review], remarks=["Нет теста"])
        self.assertEqual(rejected["status"], "stopped")

    def test_only_one_active_mission_with_explicit_goal_and_base(self):
        self.store.create_project("Проект", REPO, "proj-a")
        for goal, base, text in (("", BASE, "goal"), ("Цель", "", "base-sha"), ("Цель", BASE[:-1], "base-sha")):
            self.assert_refused(lambda: self.store.new_mission("proj-a", goal, base), text, ValidationError)
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        self.assert_refused(lambda: self.store.new_mission("proj-a", "Цель", BASE), "уже есть активная", StateError)

    def test_projects_are_independent(self):
        self.start()
        second = self.store.create_project("Тот же репозиторий", f"{REPO}-proj-a.git/", "proj-b")
        self.assertIn("proj-a", second["warning"])
        self.assertIsNone(self.store.status("proj-b")["mission"])
        self.assert_refused(lambda: self.store.next_prompt("proj-b"), "нет активной миссии", StateError)
        self.assertEqual([event["event_type"] for event in self.store.history("proj-b")], ["project_created"])
        self.assertEqual(self.stage(), "awaiting_executor")


class TestCardsWithoutCode(StoreTestCase):
    def test_auditor_gets_the_whole_text(self):
        self.start([card(code_change=False)])
        self.apply(result_text="Первая строка\n\n  Третья строка")
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("(строк: 3, символов: 30):\n| Первая строка\n|\n|   Третья строка\n", prompt)
        self.assertNotIn("sha", self.answer())
        self.assert_answer_refused(self.answer(sha=BASE), "sha", ValidationError)
        self.assertEqual(self.apply()["stage"], "awaiting_final_acceptance")
        self.assertIn("|   Третья строка", self.store.next_prompt("proj-a"))

    def test_rework_returns_the_last_rejected_text_to_the_executor(self):
        self.start([card(code_change=False)])
        self.apply(result_text="Верный абзац\nПервая ошибка")
        self.apply(**REWORK)
        self.assertIn("(попытка 1) — исправь его и верни целиком:\n| Верный абзац\n| Первая ошибка\n",
                      self.store.next_prompt("proj-a"))
        self.apply(result_text="Верный абзац\nВторая ошибка")
        self.assertNotIn("текст не изменился", self.store.next_prompt("proj-a"))
        self.apply(**REWORK)
        self.assertIn("(попытка 2) — исправь", self.store.next_prompt("proj-a"))
        self.assertNotIn("Первая ошибка", self.store.next_prompt("proj-a"))
        self.apply(result_text="Верный абзац\nВторая ошибка")
        self.assertIn("текст не изменился", self.store.next_prompt("proj-a"))

    def test_code_fields_are_refused(self):
        self.start([card(code_change=False)])
        for changes, text in (({"sha": BASE}, "sha"), ({"branch": "work"}, "branch"), ({"pushed": False}, "pushed"),
                              ({"files_changed": ["widget.py"]}, "files_changed"),
                              ({"result_text": " "}, "result_text")):
            with self.subTest(text=text):
                self.assert_answer_refused(self.answer(**changes), text, ValidationError)

    def test_code_card_needs_commit_branch_and_files(self):
        self.start()
        for changes, text in (({"sha": None}, "sha"), ({"branch": "a b"}, "branch"), ({"branch": "$(id)"}, "branch"),
                              ({"pushed": "да"}, "pushed"), ({"files_changed": []}, "files_changed"),
                              ({"result_text": "текст"}, "result_text")):
            with self.subTest(text=text):
                self.assert_answer_refused(self.answer(**changes), text, ValidationError)
        self.assertIn("не отправил ветку", self.apply(pushed=False)["warning"])
        self.assertIn("отправлена: НЕТ", self.store.next_prompt("proj-a"))


if __name__ == "__main__":
    unittest.main()
