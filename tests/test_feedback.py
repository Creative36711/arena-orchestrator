"""Локальный feedback об инструментах: формат, разбор, безопасность и сбои.

Все имена и тексты вымышленные. Тесты не читают чужие файлы, не содержат
реальных секретов и не используют сеть, Supabase или Drive.
"""

from __future__ import annotations

import json
import sqlite3
import time
import unittest
from contextlib import closing

from arena_orchestrator import database
from arena_orchestrator.errors import DatabaseFileError, StateError, ValidationError
from arena_orchestrator.store import Store
from support import (BASE, PREVIOUS_SQL, REPO, SAME_SCHEMA_SQL, StoreTestCase, TempDirTestCase, card, dump, fill,
                     finish, start_cli)


def observation(severity="wish", **changes):
    value = {
        "tool": "file-bridge",
        "version": "1.2.3",
        "expected": "передаёт вымышленный файл",
        "actual": "отчёт показывает другую версию",
        "basis": "вымышленный локальный пример, без секретов",
        "severity": severity,
    }
    value.update(changes)
    return value


class FeedbackTestCase(StoreTestCase):
    def with_feedback(self, answer, *items):
        answer["tool_feedback"] = list(items)
        return answer

    def critical_on_proposal(self, project="proj-a", mission="mission-a"):
        self.store.create_project("Проект", f"{REPO}-{project}", project)
        self.store.new_mission(project, "Цель", BASE, mission)
        answer = self.answer(project)
        self.store.apply_result(self.with_feedback(answer, observation("critical", concerns="code")))
        return self.list(project)[0]["id"]

    def list(self, project="proj-a", **options):
        return self.store.list_feedback(project, **options)["items"]

    def text_mission_with_feedback(self, concerns, project="proj-a", mission="mission-a"):
        """Чистая текстовая миссия; агентское critical observation на executor result."""
        self.store.create_project("Проект", f"{REPO}-{project}", project)
        self.store.new_mission(project, "Только текст", BASE, mission)
        self.store.apply_result(fill(self.store.next_prompt(project),
                                     cards=[card("report", code_change=False)]))
        answer = self.with_feedback(self.answer(project, result_text="Вымышленный текст отчёта"),
                                    observation("critical", concerns=concerns))
        identifier = self.store.apply_result(answer)["tool_feedback"][0]
        return identifier, answer


class TestFeedbackFormatAndCompatibility(FeedbackTestCase):
    def test_old_answer_without_feedback_is_still_accepted(self):
        self.start()
        answer = self.answer()
        del answer["tool_feedback"]
        self.assertTrue(self.store.apply_result(answer)["applied"])
        self.assertEqual(self.list(), [])
        self.assertNotIn("tool_feedback", self.store.status("proj-a"))

    def test_null_feedback_is_also_empty(self):
        self.start()
        answer = self.answer()
        answer["tool_feedback"] = None
        self.assertTrue(self.store.apply_result(answer)["applied"])
        self.assertEqual(self.list(), [])

    def test_bad_observations_are_refused_without_writing(self):
        self.start()
        answer = self.answer()
        bad = [
            [observation() | {"severity": "urgent"}],
            [observation() | {"concerns": "code"}],
            [observation() | {"concerns": None}],
            [observation("critical") | {"concerns": "unknown"}],
            [{"tool": "file-bridge"}],
            [observation(), observation()],
        ]
        for items in bad:
            with self.subTest(items=items):
                self.assert_answer_refused(self.with_feedback(self.answer(), *items), "tool_feedback",
                                           ValidationError)
        self.assertEqual(self.list(), [])

    def test_schema_030_migrates_without_inventing_feedback(self):
        # Схема 0.3.x — прежняя для текущей программы: migrate с копией, feedback не выдумывается.
        legacy = self.dir / "legacy.db"
        with closing(sqlite3.connect(legacy)) as conn:
            conn.executescript(SAME_SCHEMA_SQL)
        before = dump(legacy)
        self.assertEqual(database.inspect(legacy), database.PREVIOUS3)
        report = database.migrate(legacy)
        self.assertTrue(report["migrated"])
        self.assertEqual(dump(report["backup"]), before)
        self.assertEqual(database.inspect(legacy), database.CURRENT)
        self.assertEqual(database.migrate(legacy), {"migrated": False, "database": str(legacy)})
        self.assertEqual(Store(legacy).list_feedback("named-text")["items"], [])

    def test_previous_database_migrates_without_inventing_feedback(self):
        legacy = self.dir / "previous.db"
        with closing(sqlite3.connect(legacy)) as conn:
            conn.executescript(PREVIOUS_SQL)
        report = database.migrate(legacy)
        self.assertTrue(report["migrated"])
        self.assertEqual(Store(legacy).list_feedback("formal")["items"], [])
        self.assertEqual(Store(legacy).list_feedback("mixed")["items"], [])

    def test_old_databases_keep_critical_feedback_unconfirmed(self):
        for name, sql, project, migrate in (
                ("v030", SAME_SCHEMA_SQL, "named-code", True),
                ("v021", PREVIOUS_SQL, "open", True)):
            with self.subTest(database=name):
                legacy = self.dir / f"critical-{name}.db"
                with closing(sqlite3.connect(legacy)) as conn:
                    conn.executescript(sql)
                if migrate:
                    self.assertTrue(database.migrate(legacy)["migrated"])
                store = Store(legacy)
                answer = fill(store.next_prompt(project))
                answer["tool_feedback"] = [observation("critical", concerns="unclear")]
                if answer["type"] == "auditor_result":
                    answer.update(verdict="rework", remarks=["Старая миссия требует доработки"],
                                  blocking_findings=[{"id": "finding-1", "file": "widget.py",
                                                      "symptom": "Дефект в старой миссии",
                                                      "failing_check": "аудиторская проверка",
                                                      "required_fix": "Исправить дефект"}],
                                  resolved_remarks=[], resolved_security_issues=[])
                identifier = store.apply_result(answer)["tool_feedback"][0]
                record = store.feedback_record(project, identifier)
                self.assertFalse(record["scope_classified"])
                self.assertEqual(record["status"], "open")
                before = dump(legacy)
                with self.assertRaises(StateError):
                    store.triage_feedback(project, identifier, "resolved", "основа", "влияние")
                self.assertEqual(dump(legacy), before)
                self.assertFalse(database.migrate(legacy)["migrated"])

    def previous_resolved_triage(self, project="proj-a"):
        """Записать ``resolved`` так, как это позволяла версия 0.3.6.

        Статус отзыва не хранится: он вычисляется из принятых ответов и событий.
        Поэтому база, где critical feedback уже был ``resolved`` при области,
        названной агентом, воспроизводится записью того же события
        ``tool_feedback_triaged``, которое писала 0.3.6: owner decision тогда не
        требовался. Формат события берётся из решения ``reviewed``, записанного
        текущей программой, — поля те же.
        """
        with closing(sqlite3.connect(self.db)) as conn:
            row = conn.execute("SELECT mission_id, details_json, created_at FROM events"
                               " WHERE project_id = ? AND event_type = 'tool_feedback_triaged'"
                               " ORDER BY id DESC LIMIT 1", (project,)).fetchone()
            details = {**json.loads(row[1]), "decision": "resolved"}
            conn.execute("INSERT INTO events (project_id, mission_id, event_type, details_json, created_at)"
                         " VALUES (?, ?, 'tool_feedback_triaged', ?, ?)",
                         (project, row[0], json.dumps(details, ensure_ascii=False), row[2]))
            conn.commit()

    def test_previously_resolved_agent_scope_requires_new_owner_confirmation(self):
        """Ранее resolved critical feedback: область назвал агент, решения владельца нет."""
        identifier = self.critical_on_proposal()
        self.store.triage_feedback("proj-a", identifier, "reviewed", "старое основание", "старое влияние")
        self.store.apply_result(self.answer())  # результат карточки
        self.store.apply_result(self.answer())  # audit кода закрывает sec-1
        self.assertEqual(self.issues()["sec-1"], "closed")

        # Так выглядела база после 0.3.6: запись считалась resolved без owner decision.
        self.previous_resolved_triage()
        self.assertEqual(database.inspect(self.db), database.CURRENT)
        self.assertEqual(database.migrate(self.db), {"migrated": False, "database": str(self.db)})

        record = self.store.feedback_record("proj-a", identifier)
        self.assertEqual(record["triage"]["decision"], "resolved")  # история сохранена
        self.assertFalse(record["scope_classified"])
        self.assertEqual(record["scope_confirmation_required"], [{"issue": "sec-1", "concerns": "code"}])
        self.assertEqual(record["status"], "awaiting_owner")
        self.assertEqual(self.list(status="resolved"), [])
        self.assertEqual([item["id"] for item in self.list(status="awaiting_owner")], [identifier])
        self.assertIn("--confirm", record["next_action"])
        self.assertIn(identifier, self.store.status("proj-a")["next_action"])

        final = self.answer()
        self.assert_answer_refused(final, "accept невозможен", ValidationError)
        self.assert_refused(
            lambda: self.store.triage_feedback("proj-a", identifier, "resolved", "повтор прежнего решения",
                                               "влияние проверено"),
            "--confirm", StateError)

        # Владелец сам подтверждает область. Прежнее resolved не засчитывается:
        # решение владельца новее, поэтому нужно новое ручное решение.
        self.store.set_issue_type("proj-a", "sec-1", "code", "Владелец подтвердил область", confirm=True)
        self.assertEqual(self.store.feedback_record("proj-a", identifier)["status"], "awaiting_owner")
        resolved = self.store.triage_feedback("proj-a", identifier, "resolved", "аудит проверен",
                                              "влияние на миссию проверено")
        self.assertEqual(resolved["status"], "resolved")
        self.assertEqual(self.store.apply_result(final)["status"], "completed")

    def test_critical_concern_must_match_what_this_step_can_see(self):
        self.start()
        answer = self.with_feedback(self.answer(), observation("critical", concerns="text"))
        self.assert_answer_refused(answer, "tool_feedback[0].concerns", ValidationError)
        self.assertEqual(self.list(), [])


class TestFeedbackReview(FeedbackTestCase):
    def test_group_filter_show_and_repeat_do_not_duplicate(self):
        self.start()
        first = self.with_feedback(self.answer(), observation(), observation(tool="other-tool", version="2"))
        self.store.apply_result(first)
        self.assertEqual(len(self.list()), 2)
        repeated = self.store.apply_result(first)
        self.assertTrue(repeated["duplicate"])
        self.assertEqual(len(self.list()), 2)

        grouped = self.store.list_feedback("proj-a", group_by="tool")
        self.assertEqual({group["key"] for group in grouped["groups"]}, {"file-bridge", "other-tool"})
        by_mission = self.store.list_feedback("proj-a", group_by="mission")
        self.assertEqual({group["key"] for group in by_mission["groups"]}, {"mission-a"})
        self.assertEqual(len(self.store.list_feedback("proj-a", status="open")["items"]), 2)
        filtered = self.store.list_feedback("proj-a", tool="other-tool", version="2", severity="wish")
        self.assertEqual(len(filtered["items"]), 1)
        identifier = filtered["items"][0]["id"]
        shown = self.store.feedback_record("proj-a", identifier)
        self.assertEqual(shown["tool"], "other-tool")
        self.assertEqual(shown["triage_history"], [])

    def test_wish_does_not_block_an_ordinary_mission(self):
        self.start([card(code_change=False)])
        answer = self.with_feedback(self.answer(), observation())
        self.store.apply_result(answer)
        self.store.apply_result(self.answer())  # auditor pass
        final = self.answer()
        self.assertEqual(final["decision"], "accept")
        self.assertEqual(self.store.apply_result(final)["status"], "completed")
        self.assertEqual(self.list()[0]["status"], "open")  # желание ещё не разобрано, но миссия не заблокирована
        updated = self.store.triage_feedback("proj-a", self.list()[0]["id"], "resolved", "вымышленное решение")
        self.assertEqual(updated["status"], "resolved")
        self.assertIn("не блокируются", updated["next_action"])

    def test_critical_requires_basis_impact_and_normal_audit(self):
        identifier = self.critical_on_proposal()
        record = self.store.feedback_record("proj-a", identifier)
        self.assertEqual(record["security_issue"], "sec-1")
        self.assertEqual(record["status"], "open")
        self.assertIn(identifier, self.store.next_prompt("proj-a"))
        self.assertIn("file-bridge", self.store.next_prompt("proj-a"))

        self.assert_refused(lambda: self.store.triage_feedback("proj-a", identifier, "resolved", "основа"),
                            "impact-check", ValidationError)
        self.assert_refused(lambda: self.store.triage_feedback("proj-a", identifier, "dismissed", "основа",
                                                               "влияние"), "critical", StateError)
        self.assert_refused(lambda: self.store.triage_feedback("proj-a", identifier, "resolved", "основа",
                                                               "влияние"), "resolved", StateError)
        reviewed = self.store.triage_feedback("proj-a", identifier, "reviewed", "основа", "проверил миссию")
        self.assertEqual(reviewed["status"], "reviewed")

        self.store.apply_result(self.answer())  # executor
        audit = self.answer()
        self.assertEqual(audit["resolved_security_issues"][0]["id"], "sec-1")
        self.store.apply_result(audit)
        self.assertEqual(self.store.feedback_record("proj-a", identifier)["status"], "awaiting_owner")
        final = self.answer()
        self.assert_answer_refused(final, "accept невозможен", ValidationError)
        self.store.set_issue_type("proj-a", "sec-1", "code", "Владелец подтвердил область", confirm=True)
        resolved = self.store.triage_feedback("proj-a", identifier, "resolved", "аудит проверил", "миссия проверена")
        self.assertEqual(resolved["status"], "resolved")
        self.assertEqual(self.store.apply_result(final)["status"], "completed")

    def test_same_observation_on_a_new_step_is_a_new_case(self):
        self.start()
        first = self.with_feedback(self.answer(), observation(actual="одинаковое вымышленное наблюдение"))
        self.store.apply_result(first)
        self.store.apply_result(self.answer())  # auditor pass
        second = self.with_feedback(self.answer(), observation(actual="одинаковое вымышленное наблюдение"))
        self.store.apply_result(second)  # final accept; wish не блокирует

        records = self.list()
        self.assertEqual(len(records), 2)
        self.assertNotEqual(records[0]["id"], records[1]["id"])
        self.assertNotEqual(records[0]["step_id"], records[1]["step_id"])
        self.assertTrue(self.store.apply_result(first)["duplicate"])
        self.assertTrue(self.store.apply_result(second)["duplicate"])
        self.assertEqual(len(self.list()), 2)

    def test_unclear_text_feedback_requires_owner_scope_and_text_audit(self):
        self.store.create_project("Проект", f"{REPO}-mixed", "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        proposal = self.with_feedback(self.answer(), observation("critical"))  # concerns по умолчанию unclear
        proposal["cards"] = [card("code", code_change=True), card("text", code_change=False)]
        identifier = self.store.apply_result(proposal)["tool_feedback"][0]
        self.store.apply_result(self.answer())  # результат карточки с кодом
        code_audit = self.answer()
        self.assertEqual(code_audit["resolved_security_issues"][0]["id"], "sec-1")
        self.store.apply_result(code_audit)

        # Кодовый audit закрыл sec-1, но не классифицировал неясную область
        # и не снял ручную блокировку feedback.
        record = self.store.feedback_record("proj-a", identifier)
        self.assertEqual((record["security_issue_status"], record["status"]), ("closed", "awaiting_owner"))
        self.assertFalse(record["scope_classified"])
        self.assert_refused(
            lambda: self.store.triage_feedback("proj-a", identifier, "resolved", "основа", "влияние"),
            "issue-type", StateError)
        exported = self.store.export_feedback("proj-a", confirm_reviewed=True)
        self.assertEqual(exported["items"][0]["status"], "awaiting_owner")

        # Владелец сам решает, что проблема только в тексте. Прежнее закрытие
        # кодом больше не засчитывается, поэтому нужен audit текстовой карточки.
        self.store.set_issue_type("proj-a", "sec-1", "text", "Владелец проверил описание и текст")
        self.assertEqual(self.issues()["sec-1"], "open")
        self.store.apply_result(self.answer())  # текстовый executor
        text_audit = self.answer()
        self.assertEqual(text_audit["resolved_security_issues"][0]["id"], "sec-1")
        self.store.apply_result(text_audit)
        self.assertEqual(self.stage(), "awaiting_final_acceptance")
        final = self.answer()
        self.assert_answer_refused(final, "accept невозможен", ValidationError)
        resolved = self.store.triage_feedback("proj-a", identifier, "resolved", "аудит текста проверен",
                                               "влияние на обе карточки проверено")
        self.assertEqual(resolved["status"], "resolved")
        self.assertEqual(self.store.apply_result(final)["status"], "completed")

    def test_both_feedback_waits_for_both_audits(self):
        self.store.create_project("Проект", f"{REPO}-both", "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        proposal = self.with_feedback(self.answer(), observation("critical"))
        proposal["cards"] = [card("code", code_change=True), card("text", code_change=False)]
        identifier = self.store.apply_result(proposal)["tool_feedback"][0]
        self.store.set_issue_type("proj-a", "sec-1", "both", "Владелец подтвердил обе области")
        self.store.apply_result(self.answer())  # code executor
        self.store.apply_result(self.answer())  # code audit closes sec-1
        record = self.store.feedback_record("proj-a", identifier)
        self.assertEqual(record["related_security_issues"], ["sec-1", "sec-2"])
        self.assertFalse(record["related_issues_closed"])
        self.assert_refused(
            lambda: self.store.triage_feedback("proj-a", identifier, "resolved", "основа", "влияние"),
            "все связанные", StateError)
        self.store.apply_result(self.answer())  # text executor
        self.store.apply_result(self.answer())  # text audit closes sec-2
        self.assertEqual(self.store.feedback_record("proj-a", identifier)["status"], "awaiting_owner")
        self.assertEqual(self.store.triage_feedback(
            "proj-a", identifier, "resolved", "обе области проверены", "обе миссии проверены")["status"], "resolved")
        self.assertEqual(self.store.apply_result(self.answer())["status"], "completed")

    def test_agent_text_requires_owner_confirm_after_previous_audit(self):
        identifier, answer = self.text_mission_with_feedback("text")
        record = self.store.feedback_record("proj-a", identifier)
        self.assertFalse(record["scope_classified"])
        self.assertEqual(record["scope_confirmation_required"], [{"issue": "sec-1", "concerns": "text"}])
        self.assert_refused(
            lambda: self.store.triage_feedback("proj-a", identifier, "resolved", "основа", "влияние"),
            "--confirm", StateError)

        self.store.apply_result(self.answer())  # text audit closes sec-1
        self.assertEqual(self.issues()["sec-1"], "closed")
        self.assertEqual(self.store.feedback_record("proj-a", identifier)["status"], "awaiting_owner")
        self.assert_refused(
            lambda: self.store.triage_feedback("proj-a", identifier, "resolved", "основа", "влияние"),
            "--confirm", StateError)
        self.assertTrue(self.store.apply_result(answer)["duplicate"])
        self.assertEqual(len(self.list()), 1)

        self.store.set_issue_type("proj-a", "sec-1", "text", "Владелец подтвердил текст", confirm=True)
        self.assertEqual(self.store.triage_feedback(
            "proj-a", identifier, "resolved", "аудит подтверждён", "влияние проверено")["status"], "resolved")
        self.assertEqual(self.store.apply_result(self.answer())["status"], "completed")

    def test_unclear_in_pure_text_mission_requires_owner_choice(self):
        identifier, _ = self.text_mission_with_feedback("unclear")
        self.assertFalse(self.store.feedback_record("proj-a", identifier)["scope_classified"])
        self.assertNotIn("code_change=true", self.store.feedback_record("proj-a", identifier)["next_action"])
        self.assert_refused(
            lambda: self.store.triage_feedback("proj-a", identifier, "resolved", "основа", "влияние"),
            "issue-type", StateError)
        self.store.set_issue_type("proj-a", "sec-1", "text", "Владелец установил текстовую область")
        self.store.apply_result(self.answer())  # fresh text audit closes sec-1
        self.assertEqual(self.issues()["sec-1"], "closed")
        self.assertEqual(self.store.triage_feedback(
            "proj-a", identifier, "resolved", "текст проверен", "влияние проверено")["status"], "resolved")
        self.assertEqual(self.store.apply_result(self.answer())["status"], "completed")

    def test_code_and_both_in_text_only_mission_require_code_mission(self):
        for owner_choice in ("code", "both"):
            with self.subTest(owner_choice=owner_choice):
                project = f"proj-{owner_choice}"
                mission = f"mission-{owner_choice}"
                initial = "code" if owner_choice == "code" else "unclear"
                identifier, _ = self.text_mission_with_feedback(initial, project, mission)
                self.assert_refused(
                    lambda: self.store.triage_feedback(project, identifier, "resolved", "основа", "влияние"),
                    "--confirm" if initial == "code" else "issue-type", StateError)
                if owner_choice == "code":
                    self.store.set_issue_type(project, "sec-1", "code", "Владелец подтвердил code", confirm=True)
                    self.assert_refused(
                        lambda: self.store.set_issue_type(project, "sec-1", "text", "Нежелательное сужение"),
                        "отнести её к тексту нельзя", StateError)
                else:
                    self.store.set_issue_type(project, "sec-1", "both", "Владелец сохранил обе области")

                self.store.apply_result(self.answer(project))  # text audit; code remains open
                self.assertEqual(self.issues(project)["sec-1"], "open")
                self.assertEqual([issue["concerns"] for issue in self.store.status(project)["security_issues"]],
                                 ["code", "text"] if owner_choice == "both" else ["code"])
                if owner_choice == "both":
                    self.assertEqual(self.issues(project)["sec-2"], "closed")
                    self.assertEqual(self.store.feedback_record(project, identifier)["related_security_issues"],
                                     ["sec-1", "sec-2"])
                self.assertTrue(self.store.feedback_record(project, identifier)["code_issue_open"])
                self.assertIn("code_change=true", self.store.feedback_record(project, identifier)["next_action"])
                self.assertIn("new-mission", self.store.feedback_record(project, identifier)["next_action"])
                self.assertIn("code_change=true", self.store.status(project)["next_action"])
                self.assert_answer_refused(self.answer(project), "accept невозможен", ValidationError)
                self.assert_refused(
                    lambda: self.store.triage_feedback(project, identifier, "resolved", "основа", "влияние"),
                    "все связанные", StateError)

                # Safe exit: a separate mission with a code card, without changing the scope.
                self.store.stop_mission(project, "Нужна проверка кода")
                self.store.new_mission(project, "Кодовая проверка", BASE, mission + "-code")
                self.store.apply_result(fill(self.store.next_prompt(project), cards=[card("fix")]))
                self.store.apply_result(self.answer(project))  # code executor
                self.store.apply_result(self.answer(project))  # code audit closes sec-1
                if owner_choice == "both":
                    self.assertEqual(self.issues(project)["sec-2"], "closed")
                self.assertEqual(self.store.triage_feedback(
                    project, identifier, "resolved", "обе области проверены", "влияние проверено")["status"], "resolved")
                self.assertEqual(self.store.apply_result(self.answer(project))["status"], "completed")

    def test_agent_code_expanded_to_both_keeps_code_audit_required(self):
        identifier, _ = self.text_mission_with_feedback("code", "proj-code-both", "mission-code-both")
        self.store.set_issue_type("proj-code-both", "sec-1", "both",
                                  "Владелец явно сохранил код и текст")
        record = self.store.feedback_record("proj-code-both", identifier)
        self.assertEqual(record["related_concerns"], ["code", "text"])
        self.assertTrue(record["scope_classified"])
        self.store.apply_result(self.answer("proj-code-both"))  # только text audit
        self.assertEqual(self.issues("proj-code-both"), {"sec-1": "open", "sec-2": "closed"})
        self.assertFalse(self.store.feedback_record("proj-code-both", identifier)["related_issues_closed"])
        self.assert_refused(
            lambda: self.store.triage_feedback("proj-code-both", identifier, "resolved", "основа", "влияние"),
            "все связанные", StateError)

    def test_unclear_code_audit_cannot_bypass_final_accept_gate(self):
        self.store.create_project("Проект", f"{REPO}-unclear", "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        proposal = self.with_feedback(self.answer(), observation("critical"))
        identifier = self.store.apply_result(proposal)["tool_feedback"][0]
        self.store.apply_result(self.answer())  # executor
        self.store.apply_result(self.answer())  # code audit закрывает sec-1
        self.assertEqual(self.stage(), "awaiting_final_acceptance")
        final = self.answer()
        self.assert_answer_refused(final, "accept невозможен", ValidationError)
        self.assert_refused(
            lambda: self.store.triage_feedback("proj-a", identifier, "resolved", "основа", "влияние"),
            "issue-type", StateError)

    def test_critical_on_executor_result_is_linked_and_reconstructed(self):
        self.start()
        answer = self.with_feedback(self.answer(), observation("critical", concerns="code"))
        applied = self.store.apply_result(answer)
        identifier = applied["tool_feedback"][0]
        self.assertEqual(self.store.feedback_record("proj-a", identifier)["security_issue"], "sec-1")
        self.assertIn(identifier, self.store.next_prompt("proj-a"))
        audit = self.answer()
        audit["resolved_security_issues"] = [{"id": "sec-1", "basis": "вымышленный аудит кода"}]
        self.store.apply_result(audit)
        self.assertEqual(self.store.feedback_record("proj-a", identifier)["status"], "awaiting_owner")
        self.store.set_issue_type("proj-a", "sec-1", "code", "Владелец подтвердил область", confirm=True)
        self.store.triage_feedback("proj-a", identifier, "resolved", "вымышленное решение", "миссия проверена")
        self.assertEqual(self.store.apply_result(self.answer())["status"], "completed")

    def test_critical_on_clarification_answer_is_linked_and_reconstructed(self):
        self.start()
        self.apply()
        self.apply(verdict="clarification", remarks=["Уточнить вымышленный результат"],
                   clarification_question="Вымышленный вопрос")
        answer = self.with_feedback(self.answer(), observation("critical", concerns="code"))
        applied = self.store.apply_result(answer)
        identifier = applied["tool_feedback"][0]
        self.assertEqual(self.store.feedback_record("proj-a", identifier)["security_issue"], "sec-1")
        audit = self.answer()
        audit["resolved_security_issues"] = [{"id": "sec-1", "basis": "вымышленный аудит после разъяснения"}]
        self.store.apply_result(audit)
        self.store.set_issue_type("proj-a", "sec-1", "code", "Владелец подтвердил область", confirm=True)
        self.store.triage_feedback("proj-a", identifier, "resolved", "вымышленное решение", "миссия проверена")
        self.assertEqual(self.store.apply_result(self.answer())["status"], "completed")

    def test_old_critical_feedback_cannot_be_ignored_by_next_mission(self):
        identifier = self.critical_on_proposal()
        self.store.stop_mission("proj-a", "вымышленная остановка")
        self.store.new_mission("proj-a", "Следующая цель", BASE, "mission-b")
        self.apply()  # план следующей миссии с уже открытой sec-1
        self.apply()  # результат следующей миссии
        audit = self.answer()
        audit["resolved_security_issues"] = [{"id": "sec-1", "basis": "вымышленный аудит следующей миссии"}]
        self.store.apply_result(audit)
        final = self.answer()
        self.assert_answer_refused(final, "accept невозможен", ValidationError)
        self.store.set_issue_type("proj-a", "sec-1", "code", "Владелец подтвердил область", confirm=True)
        self.store.triage_feedback("proj-a", identifier, "resolved", "вымышленное решение", "обе миссии проверены")
        self.assertEqual(self.store.apply_result(final)["status"], "completed")

    def test_critical_cannot_be_attached_to_pass_or_accept(self):
        self.start()
        self.store.apply_result(self.answer())  # executor, без feedback
        audit = self.with_feedback(self.answer(), observation("critical"))
        self.assert_answer_refused(audit, "pass", ValidationError)
        self.assertEqual(self.list(), [])
        rework = self.with_feedback(self.answer(verdict="rework", remarks=["Нужна доработка"]),
                                    observation("critical"))
        self.store.apply_result(rework)
        self.assertEqual(len(self.list()), 1)

        # Отдельный проект: critical на итоговой accept тоже не сохраняется,
        # а reject с тем же наблюдением сохраняет его как критичную проблему.
        self.start([card(code_change=False)], "proj-b", "mission-b")
        self.store.apply_result(self.answer("proj-b"))
        self.store.apply_result(self.answer("proj-b"))
        final = self.with_feedback(self.answer("proj-b"), observation("critical"))
        before = dump(self.db)
        with self.assertRaises(ValidationError):
            self.store.apply_result(final)
        self.assertEqual(dump(self.db), before)
        rejected = self.with_feedback(self.answer("proj-b", decision="reject", remarks=["Есть замечание"]),
                                      observation("critical"))
        self.store.apply_result(rejected)
        self.assertEqual(self.store.status("proj-b")["mission"]["status"], "stopped")
        self.assertEqual(len(self.list("proj-b")), 1)

    def test_other_projects_are_not_blocked(self):
        self.critical_on_proposal()
        self.start([card(code_change=False)], "proj-b", "mission-b")
        self.store.apply_result(self.answer("proj-b"))
        self.store.apply_result(self.answer("proj-b"))
        self.assertEqual(self.store.apply_result(self.answer("proj-b"))["status"], "completed")
        self.assertEqual(self.store.status("proj-b")["security_issues"], [])


class TestFeedbackExport(FeedbackTestCase):
    def test_export_is_explicit_local_and_does_not_resolve_critical(self):
        identifier = self.critical_on_proposal()
        before = dump(self.db)
        with self.assertRaises(ValidationError):
            self.store.export_feedback("proj-a")
        self.assertEqual(dump(self.db), before)
        exported = self.store.export_feedback("proj-a", confirm_reviewed=True)
        self.assertFalse(exported["publication_performed"])
        self.assertTrue(exported["manual_review_required"])
        self.assertIn("manual", exported["secret_scan"])
        self.assertEqual(exported["items"][0]["id"], identifier)
        self.assertEqual(exported["items"][0]["status"], "open")
        self.assertEqual(self.store.feedback_record("proj-a", identifier)["security_issue_status"], "open")
        self.assertEqual(dump(self.db), before)


class TestFeedbackAtomicityAndRaces(FeedbackTestCase):
    def test_label_and_feedback_are_atomic_and_repeatable(self):
        self.start()
        step_id = self.store.status("proj-a")["mission"]["step_id"]
        self.store.set_session_label("proj-a", "executor", label="ORC-EXE-02")
        answer = self.with_feedback(self.answer(), observation("critical", concerns="code"))
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("CREATE TRIGGER joint_failure BEFORE INSERT ON security_issues "
                         "BEGIN SELECT RAISE(ABORT, 'вымышленный сбой joint'); END")
        with self.assertRaises(DatabaseFileError):
            self.store.apply_result(answer)
        self.assertEqual(self.list(), [])
        self.assertEqual(self.store.status("proj-a")["mission"]["step_id"], step_id)
        self.assertEqual(self.store.status("proj-a")["mission"]["session_label"]["label"], "ORC-EXE-02")
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("DROP TRIGGER joint_failure")

        self.store.apply_result(answer)
        self.assertEqual(len(self.list()), 1)
        self.assertTrue(self.store.apply_result(answer)["duplicate"])
        self.assertEqual(len(self.list()), 1)
        self.assertEqual(self.store.step_history("proj-a", step_id)["session_label"]["label"], "ORC-EXE-02")

    def test_failure_rolls_back_answer_feedback_and_security_issue(self):
        self.start()
        answer = self.with_feedback(self.answer(), observation("critical"))
        for table, moment in (("security_issues", "INSERT"), ("events", "INSERT")):
            with self.subTest(table=table):
                with closing(sqlite3.connect(self.db)) as conn, conn:
                    conn.execute(f"CREATE TRIGGER feedback_failure BEFORE {moment} ON {table} "
                                 "BEGIN SELECT RAISE(ABORT, 'вымышленный сбой feedback'); END")
                self.assert_refused(lambda: self.store.apply_result(answer), "вымышленный сбой feedback",
                                    DatabaseFileError)
                self.assertEqual(self.list(), [])
                with closing(sqlite3.connect(self.db)) as conn, conn:
                    conn.execute("DROP TRIGGER feedback_failure")
        self.assertTrue(self.store.apply_result(answer)["applied"])
        self.assertEqual(len(self.list()), 1)
        self.assertTrue(self.store.apply_result(answer)["duplicate"])
        self.assertEqual(len(self.list()), 1)

    def test_competing_answers_leave_only_the_winners_feedback(self):
        self.start()
        first = self.with_feedback(self.answer(), observation(actual="первый вымышленный ответ"))
        second = self.with_feedback(self.answer(), observation(actual="второй вымышленный ответ"))
        for number, answer in enumerate((first, second)):
            (self.dir / f"answer-{number}.json").write_text(json.dumps(answer), encoding="utf-8")
        with closing(sqlite3.connect(self.db, isolation_level=None)) as holder:
            holder.execute("BEGIN IMMEDIATE")
            running = [start_cli(self.db, "apply", "--file", self.dir / f"answer-{number}.json")
                       for number in range(2)]
            time.sleep(1.5)
            holder.execute("COMMIT")
        results = [finish(process) for process in running]
        self.assertEqual(sorted(result.returncode for result in results), [0, 2],
                         [result.stderr for result in results])
        self.assertEqual(len(self.list()), 1)
        self.assertEqual(self.stage(), "awaiting_auditor")

    def test_same_feedback_from_competing_processes_makes_one_record(self):
        self.start()
        answer = self.with_feedback(self.answer(), observation())
        answer_file = self.dir / "same-feedback.json"
        answer_file.write_text(json.dumps(answer), encoding="utf-8")
        with closing(sqlite3.connect(self.db, isolation_level=None)) as holder:
            holder.execute("BEGIN IMMEDIATE")
            running = [start_cli(self.db, "apply", "--file", answer_file) for _ in range(2)]
            time.sleep(1.5)
            holder.execute("COMMIT")
        results = [finish(process) for process in running]
        self.assertEqual([result.returncode for result in results], [0, 0],
                         [result.stderr for result in results])
        self.assertEqual(sorted(json.loads(result.stdout)["duplicate"] for result in results), [False, True])
        self.assertEqual(len(self.list()), 1)


class TestFeedbackCli(TempDirTestCase):
    def test_label_and_feedback_cli_workflow_and_repeat(self):
        from support import run_cli

        self.assertEqual(run_cli(self.db, "init").returncode, 0)
        self.assertEqual(run_cli(self.db, "project-create", "--id", "p", "--name", "P", "--repo", REPO).returncode, 0)
        self.assertEqual(run_cli(self.db, "new-mission", "--project", "p", "--goal", "Цель", "--base-sha", BASE).returncode, 0)
        labelled = run_cli(self.db, "label-set", "--project", "p", "--role", "reviewer", "--label", "ORC-REV-01")
        self.assertEqual(labelled.returncode, 0, labelled.stderr)
        prompt = run_cli(self.db, "prompt", "--project", "p")
        self.assertIn("Session label: ORC-REV-01", prompt.stdout)
        answer = fill(prompt.stdout, cards=[card()])
        answer["tool_feedback"] = [observation()]
        answer_file = self.dir / "joint-answer.json"
        answer_file.write_text(json.dumps(answer), encoding="utf-8")
        self.assertEqual(run_cli(self.db, "apply", "--file", answer_file).returncode, 0)
        repeated = run_cli(self.db, "apply", "--file", answer_file)
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        self.assertTrue(json.loads(repeated.stdout)["duplicate"])
        listed = run_cli(self.db, "feedback-list", "--project", "p")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(len(json.loads(listed.stdout)["items"]), 1)
        labels = run_cli(self.db, "label-show", "--project", "p")
        self.assertEqual(labels.returncode, 0, labels.stderr)
        self.assertEqual(json.loads(labels.stdout)["session_labels"][0]["label"], "ORC-REV-01")

    def test_export_requires_confirmation_and_never_overwrites(self):
        from support import run_cli

        self.assertEqual(run_cli(self.db, "init").returncode, 0)
        self.assertEqual(run_cli(self.db, "project-create", "--id", "p", "--name", "P", "--repo", REPO).returncode, 0)
        self.assertEqual(run_cli(self.db, "new-mission", "--project", "p", "--goal", "Цель", "--base-sha", BASE).returncode, 0)
        prompt = run_cli(self.db, "prompt", "--project", "p")
        answer = fill(prompt.stdout, cards=[card()])
        answer["tool_feedback"] = [observation()]
        answer_file = self.dir / "answer.json"
        answer_file.write_text(json.dumps(answer), encoding="utf-8")
        self.assertEqual(run_cli(self.db, "apply", "--file", answer_file).returncode, 0)
        listed = run_cli(self.db, "feedback-list", "--project", "p", "--tool", "file-bridge")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        identifier = json.loads(listed.stdout)["items"][0]["id"]
        shown = run_cli(self.db, "feedback-show", "--project", "p", "--feedback", identifier)
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertEqual(json.loads(shown.stdout)["tool"], "file-bridge")
        triaged = run_cli(self.db, "feedback-triage", "--project", "p", "--feedback", identifier,
                          "--decision", "resolved", "--basis", "вымышленное решение")
        self.assertEqual(triaged.returncode, 0, triaged.stderr)
        self.assertEqual(json.loads(triaged.stdout)["status"], "resolved")
        warning = json.loads(triaged.stdout)["warning"]
        self.assertIn("Недоверенный текст:", warning)
        self.assertIn("Executor, Reviewer и Auditor", warning)
        self.assertIn("быть виден владельцу", warning)
        target = self.dir / "public.json"
        refused = run_cli(self.db, "feedback-export", "--project", "p", "--out", target)
        self.assertEqual(refused.returncode, 2)
        self.assertFalse(target.exists())
        saved = run_cli(self.db, "feedback-export", "--project", "p", "--out", target, "--confirm-reviewed")
        self.assertEqual(saved.returncode, 0, saved.stderr)
        self.assertTrue(json.loads(saved.stdout)["manual_review_required"])
        self.assertTrue(target.exists())
        self.assertEqual(run_cli(self.db, "feedback-export", "--project", "p", "--out", target,
                                 "--confirm-reviewed").returncode, 2)


if __name__ == "__main__":
    unittest.main()
