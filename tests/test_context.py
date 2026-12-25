"""Что получает аудитор и что может поднять владелец: старые шаги, закрытые проблемы, недоступные коммиты."""

from __future__ import annotations

import json
import sqlite3
import unittest
from contextlib import closing

from arena_orchestrator.errors import ValidationError
from arena_orchestrator.process import MAX_ATTEMPTS
from arena_orchestrator.prompts import BRIEF_CHARS, FULL_CLOSED
from support import BASE, REPO, StoreTestCase, card, new_issue

REWORK = {"verdict": "rework", "remarks": ["Нет теста"]}
HIDDEN = {"summary": "ОПРАВДАНИЕ исполнителя", "files_changed": ["ОПРАВДАНИЕ.py"]}


class ContextTestCase(StoreTestCase):
    def send(self, **changes):
        answer = self.answer(**changes)
        self.store.apply_result(answer)
        return answer

    def assert_no_excuses(self, value):
        self.assertNotIn("ОПРАВДАНИЕ", json.dumps(value, ensure_ascii=False))


class TestHistoryOfOneStep(ContextTestCase):
    def test_early_step_is_available_however_long_the_history_is(self):
        self.start()
        sent = self.send(**HIDDEN)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 1200)"
                         " INSERT INTO events (project_id, event_type, created_at)"
                         " SELECT 'proj-a', 'paused', '' FROM n")
        self.assertNotIn(sent["step_id"], json.dumps(self.store.history("proj-a", 1000)))

        for_owner = self.store.step_history("proj-a", sent["step_id"])
        self.assertEqual([event["answer"] for event in for_owner["events"]], [sent])  # исходный ответ целиком
        self.assertEqual((for_owner["card_id"], for_owner["stage"], for_owner["status"]),
                         ("card-1", "awaiting_executor", "answered"))
        for_auditor = self.store.step_history("proj-a", sent["step_id"], for_auditor=True)
        self.assert_no_excuses(for_auditor)
        shown = for_auditor["events"][0]["answer"]
        self.assertEqual(shown.pop("hidden_from_auditor"), list(HIDDEN))  # скрытое названо, а не пропало молча
        self.assertEqual({**shown, **HIDDEN}, sent)

    def test_history_for_auditor_hides_only_explanations(self):
        self.start([card(code_change=False)])
        self.send(result_text="Текст результата", summary=HIDDEN["summary"])
        self.send(**REWORK)
        full, safe = self.store.history("proj-a"), self.store.history("proj-a", for_auditor=True)
        self.assert_no_excuses(safe)
        self.assertEqual(safe[1]["answer"]["result_text"], "Текст результата")
        self.assertEqual([safe[0], *safe[2:]], [full[0], *full[2:]])

    def test_open_cancelled_and_foreign_steps(self):
        self.start()
        self.start(project="proj-b", mission="mission-b")
        step_id = self.answer()["step_id"]
        record = self.store.step_history("proj-a", step_id)
        self.assertEqual((record["status"], record["events"]), ("open", []))
        self.store.stop_mission("proj-a", "Новый план")
        record = self.store.step_history("proj-a", step_id)
        self.assertEqual((record["status"], [event["event_type"] for event in record["events"]]),
                         ("cancelled", ["stopped_by_owner"]))
        for foreign in (self.answer("proj-b")["step_id"], "step-1-0000", ""):
            with self.subTest(step=foreign):
                self.assert_refused(lambda: self.store.step_history("proj-a", foreign), "в этом проекте нет",
                                    ValidationError)

    def test_issue_is_shown_with_every_step_where_it_was_found_and_closed(self):
        self.start([card("text", code_change=False), card("code")])
        text = [self.send(summary=HIDDEN["summary"]),
                self.send(critical_security_issues=[new_issue("Чей-то токен в app.py")])]
        rejected = [self.send(**HIDDEN),
                    self.send(**REWORK, critical_security_issues=[new_issue("Пароль в app.py")])]
        accepted = [self.send(**HIDDEN), self.send()]
        # sec-2 нашли на коммите, но принятый текст аудитор тоже видел: он идёт первым.
        for issue_id, sent in (("sec-1", [*text, *accepted]), ("sec-2", [text[0], *rejected, *accepted])):
            with self.subTest(issue=issue_id):
                full = self.store.issue_history("proj-a", issue_id)
                self.assertEqual([step["events"][0]["answer"] for step in full["steps"]], sent)
                self.assertEqual(full["issue"]["id"], issue_id)
                safe = self.store.issue_history("proj-a", issue_id, for_auditor=True)
                self.assertEqual([step["step_id"] for step in safe["steps"]], [answer["step_id"] for answer in sent])
                self.assert_no_excuses(safe)
        self.assert_refused(lambda: self.store.issue_history("proj-a", "sec-3"), "проблемы sec-3", ValidationError)

    def test_auditor_also_gets_the_task_the_result_was_checked_against(self):
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.new_mission("proj-a", "Запрос владельца", BASE)
        planned = card("text", code_change=False, criteria=["Отчёт полный", "Секретов нет"])
        self.apply(cards=[planned], goal="Как понял Reviewer")
        self.send(summary=HIDDEN["summary"])
        self.send(**REWORK, critical_security_issues=[new_issue("Токен в отчёте", "text")])
        records = [self.store.issue_history("proj-a", "sec-1", for_auditor=flag)["steps"] for flag in (True, False)]
        for step in records[0] + records[1]:
            self.assertEqual((step["owner_goal"], step["goal"], step["card"]),
                             ("Запрос владельца", "Как понял Reviewer", planned))
        self.assert_no_excuses(records[0])
        plan, = (event["answer"]["step_id"] for event in self.store.history("proj-a")
                 if event["event_type"] == "mission_proposal_applied")
        self.assertIsNone(self.store.step_history("proj-a", plan)["card"])  # у шага с планом карточки нет

    def test_issue_from_final_acceptance_leads_to_everything_that_was_checked(self):
        self.start([card("text", code_change=False), card("code")])
        text, _, code, _ = (self.send() for _ in range(4))
        final = self.send(decision="reject", critical_security_issues=[new_issue("Чей-то токен", "unclear")])
        self.store.set_issue_type("proj-a", "sec-1", "code", "Нашёлся в app.py")
        self.store.explain_issue("proj-a", "sec-1", "Токен отозван")
        record = self.store.issue_history("proj-a", "sec-1")
        self.assertEqual([step["events"][0]["answer"] for step in record["steps"]], [text, code, final])
        self.assertEqual([[event["details"]["reason"] for event in record[words]]
                          for words in ("owner_decisions", "owner_explanations")],
                         [["Нашёлся в app.py"], ["Токен отозван"]])


class TestClosedIssues(ContextTestCase):
    def test_every_closed_issue_is_named_and_details_are_within_reach(self):
        total = FULL_CLOSED + 15
        tail = "очень длинное описание " * 10
        self.start()
        self.apply()
        self.apply(**REWORK, critical_security_issues=[new_issue(f"{number}-я проблема, {tail}КОНЕЦ")
                                                       for number in range(1, total + 1)])
        self.apply()
        self.apply()
        prompts = [self.store.next_prompt("proj-a")]
        self.apply()
        self.store.new_mission("proj-a", "Дальше", BASE)
        self.apply()
        self.apply()
        prompts.append(self.store.next_prompt("proj-a"))
        for prompt in prompts:  # итоговой приёмке и аудитору следующей миссии
            self.assertIn(f"(total {total}):\n| sec-1 (affects code — by the agent's word): 1-я проблема", prompt)
            self.assertIn(f"The last {FULL_CLOSED} are shown in full, the other 15 — one line each", prompt)
            self.assertIn("history --issue <id> --for-auditor", prompt)
            lines = {number: next(line for line in prompt.splitlines() if line.startswith(f"| sec-{number} ("))
                     for number in range(1, total + 1)}
            for number, line in lines.items():
                with self.subTest(number=number):
                    self.assertIn(f"{number}-я проблема", line)
                    if number <= 15:  # место сокращения видно, и сказано, сколько всего было
                        self.assertRegex(line, r"… \(shortened, total characters: \d+\)$")
                        self.assertLess(len(line), BRIEF_CHARS + 90)
                    else:
                        self.assertTrue(line.endswith("КОНЕЦ"))
            self.assertEqual(prompt.count("), basis: Проверено запуском"), FULL_CLOSED)

    def test_note_about_a_closing_is_kept_in_the_short_form(self):
        self.start([card("text", code_change=False)])
        self.apply()
        self.apply(**REWORK, critical_security_issues=[new_issue(f"Ключ {number}", "text")
                                                       for number in range(FULL_CLOSED + 1)])
        self.apply()  # тот же текст ещё раз
        self.apply()
        self.assertIn("| sec-1 (affects text — by the agent's word. Closed on the same text where it was found: "
                      "possibly a false alarm, but the fix is not proven): Ключ 0\n", self.store.next_prompt("proj-a"))

    def test_short_list_is_shown_in_full(self):
        self.start()
        self.apply()
        self.apply(**REWORK, critical_security_issues=[new_issue(f"Проблема {number}")
                                                       for number in range(FULL_CLOSED)])
        self.apply()
        self.apply()
        prompt = self.store.next_prompt("proj-a")
        self.assertEqual(prompt.count("), basis: Проверено запуском"), FULL_CLOSED)
        self.assertNotIn("one line each", prompt)


class TestUnavailableCommits(ContextTestCase):
    def test_auditor_must_say_which_rejected_commits_were_not_compared(self):
        self.start([card("one"), card("two", code_change=False), card("three")])
        rejected = self.send()["sha"]
        self.assertNotIn("unavailable_commits", self.store.next_prompt("proj-a"))
        self.assert_answer_refused(self.answer(unavailable_commits=[rejected]), "сравнивать не с чем", ValidationError)
        self.apply(**REWORK)
        self.assertIn("Do not rewrite commits that are already pushed", self.store.next_prompt("proj-a"))
        self.apply()
        prompt = " ".join(self.store.next_prompt("proj-a").split())
        for text in ("If git says «bad object»", "the server is not obliged to serve it",
                     "name that SHA in \"unavailable_commits\""):
            self.assertIn(text, prompt)
        audit = self.answer()
        silent = {name: value for name, value in audit.items() if name != "unavailable_commits"}
        for answer, text in (
                (silent, "получите промпт этого шага заново"),
                ({**audit, "unavailable_commits": None}, "обязательное поле"),
                ({**audit, "unavailable_commits": "нет"}, "unavailable_commits"),
                ({**audit, "unavailable_commits": ["abc"]}, "unavailable_commits[0]"),
                ({**audit, "unavailable_commits": ["9" * 40]}, "не отклоняли"),
                ({**audit, "unavailable_commits": [rejected, rejected.upper()]}, "уникальными")):
            with self.subTest(text=text):
                self.assert_answer_refused(answer, text, ValidationError)

        passed = self.apply(unavailable_commits=[rejected.upper()])
        self.assertIn(f"не получил отклонённые коммиты {rejected}", passed["warning"])
        self.assertEqual(self.store.history("proj-a")[0]["details"]["unavailable_commits"], [rejected])
        self.apply()
        self.assertNotIn("unavailable_commits", self.store.next_prompt("proj-a"))  # тексту сравнение не нужно
        self.apply()
        self.apply()
        compared = self.apply(unavailable_commits=[])
        self.assertNotIn("warning", compared)
        self.assertNotIn("unavailable_commits", self.store.history("proj-a")[0]["details"])
        prompt = self.store.next_prompt("proj-a")
        self.assertEqual(prompt.count(f"Rejected commits the auditor did not receive — no comparison was made with them:\n| - {rejected}\n"), 1)

    def test_owner_is_warned_even_if_the_answer_stops_the_mission(self):
        self.start()
        shas = []
        for _ in range(MAX_ATTEMPTS - 1):
            shas.append(self.send()["sha"])
            self.apply(**REWORK)
        self.apply()
        stopped = self.apply(**REWORK, unavailable_commits=shas)
        self.assertEqual(stopped["stop_kind"], "attempts_exhausted")
        self.assertIn(", ".join(shas), stopped["warning"])


if __name__ == "__main__":
    unittest.main()
