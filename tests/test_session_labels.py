"""Метки агентских сессий: привязка к проекту, роли и шагу/попытке, CLI, совместимость БД."""

from __future__ import annotations

import json
import sqlite3
import time
import unittest
from contextlib import closing

from arena_orchestrator import database
from arena_orchestrator.errors import DatabaseFileError, StateError, ValidationError
from arena_orchestrator.process import SESSION_LABEL_NOTE
from arena_orchestrator.store import Store
from arena_orchestrator.validation import MAX_LABEL_CHARS, require_session_label
from support import (BASE, EXPLAINED_SQL, LEGACY_SQL, PREVIOUS_SQL, REPO, SAME_SCHEMA_SQL, StoreTestCase,
                     TempDirTestCase, card, dump, fill, finish, new_issue, run_cli, start_cli, template_of)

REWORK = {"verdict": "rework", "remarks": ["Нет теста"]}
QUESTION = {"verdict": "clarification", "clarification_question": "Нужна ли точка?"}


class TestLabelLifecycle(StoreTestCase):
    def test_existing_scenario_without_labels_is_unchanged(self):
        self.store.create_project("Проект", f"{REPO}-proj-a", "proj-a")
        created = self.store.new_mission("proj-a", "Добавить приветствие", BASE, "mission-a")
        self.assertEqual((created["role"], created["session_label"]), ("reviewer", None))
        prompt = self.store.next_prompt("proj-a")
        self.assertNotIn("Session label", prompt)
        self.assertNotIn("Arena chats", prompt)
        status = self.store.status("proj-a")
        self.assertEqual((status["mission"]["session_label"], status["session_labels"]), (None, []))
        self.assertEqual(status["next_action"], "Передайте Reviewer промпт из команды prompt.")
        while self.store.status("proj-a")["mission"]["status"] == "active":
            self.assertNotIn("Session label", self.store.next_prompt("proj-a"))
            applied = self.apply()
            if applied["status"] != "completed":
                self.assertIsNone(applied["session_label"])
        history = self.store.history("proj-a")
        self.assertFalse(any(event["event_type"].startswith("session_label_") for event in history))
        self.assertEqual(self.store.status("proj-a")["session_labels"], [])

    def test_label_is_explicitly_bound_to_project_role_step_and_attempt(self):
        self.store.create_project("Проект", f"{REPO}-proj-a", "proj-a")
        plan_pos = self.store.new_mission("proj-a", "Добавить приветствие", BASE, "mission-a")
        plan_id = plan_pos["step_id"]

        # 1. Планирование миссии: роль reviewer, без карточки и попытки.
        rev = self.store.set_session_label("proj-a", "reviewer", label="ORC-REV-01")
        self.assertEqual((rev["label"], rev["project_id"], rev["mission_id"], rev["role"], rev["stage"],
                          rev["step_id"], rev["step_number"], rev["card_id"], rev["attempt"], rev["step_status"]),
                         ("ORC-REV-01", "proj-a", "mission-a", "reviewer", "mission_proposal",
                          plan_id, 1, None, None, "open"))
        self.assertIn("не подтверждает личность, независимость аудитора или выполнение работы", rev["note"])
        self.assertIn("не заменяет step_id", rev["note"])
        self.assertIn("не создаёт и не переименовывает чаты Arena", rev["next_action"])
        plan_prompt = self.store.next_prompt("proj-a")
        self.assertIn("Session label: ORC-REV-01 (reference only: project proj-a, role reviewer, step 1)\n", plan_prompt)

        # 2. Executor, карточка card-1, попытка 1.
        exe1_pos = self.apply(cards=[card("card-1"), card("card-2", code_change=False)])
        exe1_id = exe1_pos["step_id"]
        self.assertEqual((exe1_pos["role"], exe1_pos["session_label"]), ("executor", None))
        exe1 = self.store.set_session_label("proj-a", "executor", label="ORC-EXE-01", attempt=1)
        self.assertEqual((exe1["label"], exe1["role"], exe1["step_id"], exe1["step_number"],
                          exe1["card_id"], exe1["attempt"]),
                         ("ORC-EXE-01", "executor", exe1_id, 2, "card-1", 1))
        exe1_prompt = self.store.next_prompt("proj-a")
        self.assertIn(f"Session label: ORC-EXE-01 (reference only: project proj-a, role executor, step 2, card card-1, attempt 1)\n",
                      exe1_prompt)
        self.assertIn(f"Step (step_id): {exe1_id}\n", exe1_prompt)
        self.assertIn("Arena chats are created and named by the owner.", exe1_prompt)

        # 3. Auditor, карточка card-1, попытка 1.
        aud1_pos = self.apply(summary="ОПРАВДАНИЕ")
        aud1_id = aud1_pos["step_id"]
        self.assertEqual((aud1_pos["role"], aud1_pos["session_label"]), ("auditor", None))
        aud1 = self.store.set_session_label("proj-a", "auditor", label="ORC-AUD-01", attempt=1)
        self.assertEqual((aud1["label"], aud1["role"], aud1["step_id"], aud1["card_id"], aud1["attempt"]),
                         ("ORC-AUD-01", "auditor", aud1_id, "card-1", 1))
        aud1_prompt = self.store.next_prompt("proj-a")
        self.assertIn("Session label: ORC-AUD-01 (reference only: project proj-a, role auditor, step 3, card card-1, attempt 1)\n",
                      aud1_prompt)
        self.assertIn("it does not confirm identity, auditor independence or that the work was done, "
                      "and it never replaces step_id",
                      " ".join(aud1_prompt.split()))
        self.assertNotIn("ОПРАВДАНИЕ", aud1_prompt)

        # 4. Rework -> Executor, карточка card-1, попытка 2.
        exe2_pos = self.apply(**REWORK)
        exe2_id = exe2_pos["step_id"]
        exe2 = self.store.set_session_label("proj-a", "executor", label="ORC-EXE-02", attempt=2)
        self.assertEqual((exe2["label"], exe2["step_id"], exe2["attempt"], exe2["card_id"]),
                         ("ORC-EXE-02", exe2_id, 2, "card-1"))
        self.assertIn("attempt 2)\n", self.store.next_prompt("proj-a"))

        # 5. Clarification -> Reviewer, карточка card-1, попытка 2 -> снова Auditor, карточка card-1, попытка 2.
        aud2_pos = self.apply()
        clar_pos = self.apply(**QUESTION)
        self.store.set_session_label("proj-a", "reviewer", label="ORC-REV-Q1", attempt=2)
        self.assertIn("role reviewer, step 6, card card-1, attempt 2)",
                      self.store.next_prompt("proj-a"))
        reaud_pos = self.apply()
        self.assertNotEqual(reaud_pos["step_id"], aud2_pos["step_id"])
        self.store.set_session_label("proj-a", "auditor", label="ORC-AUD-02", attempt=2)

        # 6. Вторая карточка (текст) -> Executor, попытка 1 -> Auditor, попытка 1 -> Final acceptance.
        self.apply()  # pass card-1 -> awaiting_executor card-2
        self.store.set_session_label("proj-a", "executor", label="ORC-EXE-C2", attempt=1)
        self.apply(result_text="Готовый текст")
        self.store.set_session_label("proj-a", "auditor", label="ORC-AUD-C2", attempt=1)
        fin_pos = self.apply()
        fin = self.store.set_session_label("proj-a", "reviewer", label="ORC-REV-FIN")
        self.assertEqual((fin["role"], fin["card_id"], fin["attempt"]), ("reviewer", None, None))
        self.assertIn("role reviewer, step 10)", self.store.next_prompt("proj-a"))

        # 7. Завершение миссии: метки сохраняются в состоянии, истории и label-show.
        done = self.apply()
        self.assertEqual((done["status"], done["session_label"], done["role"]), ("completed", None, None))
        status = self.store.status("proj-a")
        self.assertIsNone(status["mission"]["session_label"])
        self.assertEqual([item["label"] for item in status["session_labels"]],
                         ["ORC-REV-01", "ORC-EXE-01", "ORC-AUD-01", "ORC-EXE-02",
                          "ORC-REV-Q1", "ORC-AUD-02", "ORC-EXE-C2", "ORC-AUD-C2", "ORC-REV-FIN"])
        self.assertEqual(status["mission"]["session_labels"], status["session_labels"])
        self.assertEqual([item["label"] for item in self.store.session_labels("proj-a")["session_labels"]],
                         [item["label"] for item in status["session_labels"]])
        found = self.store.session_labels("proj-a", label="orc-exe-02")["session_label"]
        self.assertEqual((found["label"], found["step_id"], found["role"], found["attempt"], found["step_status"]),
                         ("ORC-EXE-02", exe2_id, "executor", 2, "answered"))
        self.assertIn(SESSION_LABEL_NOTE, json.dumps(found, ensure_ascii=False))
        self.assertEqual(self.store.step_history("proj-a", fin_pos["step_id"])["session_label"]["label"],
                         "ORC-REV-FIN")

    def test_label_visible_in_status_apply_step_history_and_survives_issue_updates(self):
        self.start()
        pos = self.store.status("proj-a")
        step_id = pos["mission"]["step_id"]
        assigned = self.store.set_session_label("proj-a", "executor", label="ORC-EXE-02")
        self.assertEqual(assigned["step_id"], step_id)

        # status показывает метку, role и справочный характер.
        status = self.store.status("proj-a")
        self.assertEqual(status["mission"]["role"], "executor")
        self.assertEqual(status["mission"]["session_label"]["label"], "ORC-EXE-02")
        self.assertIn("ORC-EXE-02", status["next_action"])
        self.assertIn("справочная", status["next_action"])

        # Повторный prompt стабилен и содержит метку.
        p1, p2 = self.store.next_prompt("proj-a"), self.store.next_prompt("proj-a")
        self.assertEqual(p1, p2)
        self.assertIn("Session label: ORC-EXE-02", p1)

        # Применённый ответ переходит к новому шагу без наследования метки; старый шаг хранит метку в history.
        applied = self.apply(summary="Секрет объяснения")
        self.assertEqual((applied["stage"], applied["role"], applied["session_label"]),
                         ("awaiting_auditor", "auditor", None))
        step_full = self.store.step_history("proj-a", step_id)
        step_safe = self.store.step_history("proj-a", step_id, for_auditor=True)
        self.assertEqual(step_full["session_label"]["label"], "ORC-EXE-02")
        self.assertEqual(step_safe["session_label"]["label"], "ORC-EXE-02")
        self.assertEqual(len(step_full["events"]), 1)
        self.assertNotIn("Секрет объяснения", json.dumps(step_safe, ensure_ascii=False))

        # issue-type и issue-explain не теряют метку текущего открытого шага.
        self.apply(**REWORK, critical_security_issues=[new_issue("Токен в логе", "unclear")])
        exec2 = self.store.status("proj-a")["mission"]
        self.store.set_session_label("proj-a", "executor", label="ORC-EXE-02b")
        self.store.set_issue_type("proj-a", "sec-1", "code", "В коде")
        self.store.explain_issue("proj-a", "sec-1", "Отозван")
        self.assertEqual(self.store.status("proj-a")["mission"]["session_label"]["label"], "ORC-EXE-02b")
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("Session label: ORC-EXE-02b", prompt)
        self.assertIn("Токен в логе", prompt)
        self.assertIn("Отозван", prompt)
        self.assertEqual(self.store.status("proj-a")["mission"]["step_id"], exec2["step_id"])

    def test_owner_confirmation_works_with_labels_and_cli_confirm(self):
        self.start([card(code_change=False)])
        self.store.set_session_label("proj-a", "executor", label="ORC-EXE-H1")
        answer = self.answer(result_text="Только текстовый результат")
        answer["tool_feedback"] = [{
            "tool": "file-bridge", "version": "1", "expected": "ожидание",
            "actual": "факт", "basis": "вымышленный пример", "severity": "critical", "concerns": "text",
        }]
        identifier = self.store.apply_result(answer)["tool_feedback"][0]
        self.store.set_session_label("proj-a", "auditor", label="ORC-AUD-H1")
        self.assert_refused(
            lambda: self.store.triage_feedback("proj-a", identifier, "resolved", "основа", "влияние"),
            "--confirm", StateError)
        self.apply()  # text audit closes sec-1, but does not confirm the owner scope
        self.assertEqual(self.issues()["sec-1"], "closed")
        words = ("--project", "proj-a", "--issue", "sec-1", "--concerns", "text",
                 "--reason", "Владелец сверил описание")
        refused = run_cli(self.db, "issue-type", *words)
        self.assertEqual(refused.returncode, 2)
        self.assertIn("--confirm", refused.stderr)
        confirmed = run_cli(self.db, "issue-type", *words, "--confirm")
        self.assertEqual(confirmed.returncode, 0, confirmed.stderr)
        self.assertTrue(json.loads(confirmed.stdout)["concerns_set_by"].startswith("владелец"))
        resolved = self.store.triage_feedback("proj-a", identifier, "resolved", "аудит проверен", "влияние проверено")
        self.assertEqual(resolved["status"], "resolved")
        self.store.set_session_label("proj-a", "reviewer", label="ORC-REV-H1")
        final = self.answer()
        self.assertEqual(self.store.apply_result(final)["status"], "completed")
        labels = self.store.status("proj-a")["session_labels"]
        self.assertEqual({item["label"] for item in labels},
                         {"ORC-EXE-H1", "ORC-AUD-H1", "ORC-REV-H1"})
        self.assertTrue(all("не подтверждает личность" in item["note"] for item in labels))
        self.store.create_project("Другой проект", f"{REPO}-other", "proj-other")
        self.assertEqual(self.store.status("proj-other")["session_labels"], [])

    def test_owner_can_rename_and_clear_label_without_losing_history(self):
        self.start()
        step_id = self.store.status("proj-a")["mission"]["step_id"]
        first = self.store.set_session_label("proj-a", "executor", label="ORC-EXE-01")
        self.assertIsNone(first["previous_label"])
        self.assertIn("ORC-EXE-01", self.store.next_prompt("proj-a"))

        renamed = self.store.set_session_label("proj-a", "executor", label="ORC-EXE-02")
        self.assertEqual((renamed["label"], renamed["previous_label"]), ("ORC-EXE-02", "ORC-EXE-01"))
        self.assertIn("изменена с ORC-EXE-01 на ORC-EXE-02", renamed["next_action"])
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("Session label: ORC-EXE-02", prompt)
        self.assertNotIn("ORC-EXE-01", prompt)

        cleared = self.store.set_session_label("proj-a", "executor", clear=True)
        self.assertEqual((cleared["label"], cleared["previous_label"]), (None, "ORC-EXE-02"))
        self.assertIn("ORC-EXE-02 снята", cleared["next_action"])
        self.assertNotIn("Session label", self.store.next_prompt("proj-a"))
        self.assertIsNone(self.store.status("proj-a")["mission"]["session_label"])
        self.assertEqual(self.store.status("proj-a")["session_labels"], [])
        self.assertIsNone(self.store.step_history("proj-a", step_id)["session_label"])

        events = [event for event in self.store.history("proj-a")
                  if event["event_type"].startswith("session_label_")]
        self.assertEqual([(event["event_type"], event["details"]["label"], event["details"]["previous_label"])
                          for event in events], [
            ("session_label_cleared", None, "ORC-EXE-02"),
            ("session_label_set", "ORC-EXE-02", "ORC-EXE-01"),
            ("session_label_set", "ORC-EXE-01", None),
        ])

        # После снятия метку можно назначить другому шагу.
        next_step_id = self.apply()["step_id"]
        reassigned = self.store.set_session_label("proj-a", "auditor", label="ORC-EXE-02")
        self.assertEqual((reassigned["step_id"], reassigned["label"]), (next_step_id, "ORC-EXE-02"))

    def test_label_on_closed_and_cancelled_steps_and_pause_resume_stop(self):
        self.start()
        exec_id = self.store.status("proj-a")["mission"]["step_id"]
        self.store.set_session_label("proj-a", "executor", label="ORC-EXE-01")
        self.apply()

        # Назначение метки на уже закрытый шаг через явный step_id.
        closed_step = self.store.step_history("proj-a", exec_id)
        self.assertEqual(closed_step["status"], "answered")
        self.assertEqual(closed_step["session_label"]["label"], "ORC-EXE-01")
        extra = self.store.set_session_label("proj-a", "executor", step_id=exec_id, label="ORC-EXE-01-done", attempt=1)
        self.assertEqual((extra["step_status"], extra["label"], extra["previous_label"]),
                         ("answered", "ORC-EXE-01-done", "ORC-EXE-01"))
        self.assertIn("закрытого шага", extra["next_action"])
        # Текущий открытый шаг аудитора не получил чужую метку.
        self.assertIsNone(self.store.status("proj-a")["mission"]["session_label"])
        self.assertEqual([item["label"] for item in self.store.status("proj-a")["session_labels"]],
                         ["ORC-EXE-01-done"])
        # Метку ORC-EXE-01 снова можно назначить текущему открытому шагу.
        self.store.set_session_label("proj-a", "auditor", label="ORC-AUD-01")
        self.assertEqual(self.store.status("proj-a")["mission"]["session_label"]["label"], "ORC-AUD-01")
        self.assertEqual(len(self.store.status("proj-a")["session_labels"]), 2)

        # Пауза: назначение и просмотр метки доступны, но prompt по-прежнему отказывает до resume.
        self.store.pause("proj-a")
        self.assert_refused(lambda: self.store.next_prompt("proj-a"), "приостановлен", StateError)
        paused_set = self.store.set_session_label("proj-a", "auditor", label="ORC-AUD-01-p")
        self.assertIn("приостановлена", paused_set["next_action"])
        self.assertTrue(self.store.status("proj-a")["mission"]["paused"])
        self.assertEqual(self.store.status("proj-a")["mission"]["session_label"]["label"], "ORC-AUD-01-p")
        self.assert_refused(lambda: self.store.next_prompt("proj-a"), "приостановлен", StateError)
        resumed = self.store.resume("proj-a")
        self.assertEqual((resumed["paused"], resumed["session_label"]["label"]), (False, "ORC-AUD-01-p"))
        self.assertIn("ORC-AUD-01-p", self.store.next_prompt("proj-a"))

        # Остановка: открытый шаг отменяется, но его метка остаётся в состоянии и истории.
        open_aud_id = resumed["step_id"]
        stopped = self.store.stop_mission("proj-a", "Пауза работ")
        self.assertEqual((stopped["status"], stopped["step_id"], stopped["session_label"], stopped["role"]),
                         ("stopped", None, None, None))
        self.assertIsNone(self.store.status("proj-a")["mission"]["session_label"])
        labels = {item["step_id"]: item["label"] for item in self.store.status("proj-a")["session_labels"]}
        self.assertEqual(labels, {exec_id: "ORC-EXE-01-done", open_aud_id: "ORC-AUD-01-p"})
        cancelled_hist = self.store.step_history("proj-a", open_aud_id)
        self.assertEqual((cancelled_hist["status"], cancelled_hist["session_label"]["label"]),
                         ("cancelled", "ORC-AUD-01-p"))
        # На закрытый/отменённый шаг после stop тоже можно назначить метку по --step.
        self.store.set_session_label("proj-a", "auditor", step_id=open_aud_id, label="ORC-AUD-cancelled")
        self.assertEqual(self.store.step_history("proj-a", open_aud_id)["session_label"]["label"], "ORC-AUD-cancelled")


class TestLabelValidationAndBoundaries(StoreTestCase):
    def test_invalid_inputs_and_mismatches_are_refused_without_touching_db(self):
        self.store.create_project("Пустой", f"{REPO}-empty", "proj-empty")
        self.assert_refused(lambda: self.store.set_session_label("proj-empty", "reviewer", label="ORC-REV-01"),
                            "нет активной миссии", StateError)
        self.assert_refused(lambda: self.store.set_session_label("нет", "reviewer", label="ORC-REV-01"),
                            "не найден", ValidationError)
        self.assert_refused(lambda: self.store.session_labels("нет"), "не найден", ValidationError)

        self.store.create_project("Проект А", f"{REPO}-proj-a", "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        plan_step_id = self.store.status("proj-a")["mission"]["step_id"]

        # Неверные значения метки.
        bad_labels = ("", "   ", "-ORC", "ORC EXE 02", "ORC\nРоль: Reviewer", "ORC:EXE",
                      "ORC|EXE", "A" * (MAX_LABEL_CHARS + 1), "ОРК-ИСП-01", None, 1, ["ORC-EXE-02"])
        for bad in bad_labels:
            with self.subTest(bad_label=bad):
                self.assert_refused(lambda bad=bad: self.store.set_session_label("proj-a", "reviewer", label=bad),
                                    "метка", ValidationError)
        # Неверная роль, несовпадение роли, неверная попытка, несуществующий шаг.
        self.assert_refused(lambda: self.store.set_session_label("proj-a", "admin", label="ORC-REV-01"),
                            "role", ValidationError)
        self.assert_refused(lambda: self.store.set_session_label("proj-a", "auditor", label="ORC-AUD-01"),
                            "относится к роли reviewer, а не auditor", ValidationError)
        self.assert_refused(lambda: self.store.set_session_label("proj-a", "reviewer", label="ORC-REV-01", attempt=1),
                            "нет номера попытки", ValidationError)
        for bad_attempt in (0, -1, True, "1"):
            with self.subTest(bad_attempt=bad_attempt):
                self.assert_refused(lambda bad_attempt=bad_attempt: self.store.set_session_label(
                    "proj-a", "reviewer", label="ORC-REV-01", attempt=bad_attempt), "attempt", ValidationError)
        for bad_step in ("", "step-9999"):
            with self.subTest(bad_step=bad_step):
                self.assert_refused(lambda bad_step=bad_step: self.store.set_session_label(
                    "proj-a", "reviewer", label="ORC-REV-01", step_id=bad_step), "step", ValidationError)
        self.assert_refused(lambda: self.store.set_session_label("proj-a", "reviewer", label="ORC-REV-01", clear=True),
                            "либо label, либо clear", ValidationError)
        self.assert_refused(lambda: self.store.set_session_label("proj-a", "reviewer"),
                            "укажите значение label или clear", ValidationError)
        self.assert_refused(lambda: self.store.set_session_label("proj-a", "reviewer", clear=True),
                            "нет назначенной метки", StateError)
        self.assert_refused(lambda: self.store.session_labels("proj-a", step_id="", label=None),
                            "step", ValidationError)
        self.assert_refused(lambda: self.store.session_labels("proj-a", step_id=plan_step_id, label="ORC-REV-01"),
                            "только один параметр", ValidationError)
        self.assert_refused(lambda: self.store.session_labels("proj-a", label="ORC-REV-01"),
                            "сейчас не назначена", ValidationError)
        self.assert_refused(lambda: self.store.session_labels("proj-a", label="плохая метка"),
                            "метка", ValidationError)

        # Назначение, дубликат того же шага, коллизия с другим шагом того же проекта.
        self.store.set_session_label("proj-a", "reviewer", label="ORC-REV-01")
        self.assert_refused(lambda: self.store.set_session_label("proj-a", "reviewer", label="ORC-REV-01"),
                            "уже назначена метка ORC-REV-01", StateError)
        self.assert_refused(lambda: self.store.set_session_label("proj-a", "reviewer", label="orc-rev-01"),
                            "уже назначена метка ORC-REV-01", StateError)
        self.assert_refused(lambda: self.store.set_session_label("proj-a", "auditor", clear=True),
                            "относится к роли reviewer", ValidationError)

        exec_pos = self.apply(cards=[card("card-1")])
        self.assert_refused(lambda: self.store.set_session_label("proj-a", "executor", label="orc-rev-01", attempt=1),
                            "уже назначена шагу", StateError)
        self.assert_refused(lambda: self.store.set_session_label("proj-a", "executor", label="ORC-EXE-01", attempt=2),
                            "попытка 1, а не 2", ValidationError)
        self.assert_refused(lambda: self.store.set_session_label("proj-a", "executor", label="ORC-EXE-01", attempt=0),
                            "attempt", ValidationError)
        self.store.set_session_label("proj-a", "executor", label="ORC-EXE-01", attempt=1)
        self.assertEqual(self.store.session_labels("proj-a", step_id=exec_pos["step_id"])["session_label"]["label"],
                         "ORC-EXE-01")

        # В завершённой миссии без --step назначить нельзя, а с --step можно.
        while self.stage() != "completed":
            self.apply()
        self.assert_refused(lambda: self.store.set_session_label("proj-a", "reviewer", label="ORC-REV-END"),
                            "нет активной миссии", StateError)

    def test_projects_are_independent_for_labels(self):
        self.start(project="proj-a", mission="mission-a")
        self.start(project="proj-b", mission="mission-b")
        step_a = self.store.status("proj-a")["mission"]["step_id"]
        step_b = self.store.status("proj-b")["mission"]["step_id"]
        self.store.set_session_label("proj-a", "executor", label="EXE-01")
        self.store.set_session_label("proj-b", "executor", label="EXE-01")
        self.assertEqual([item["label"] for item in self.store.session_labels("proj-a")["session_labels"]], ["EXE-01"])
        self.assertEqual([item["label"] for item in self.store.session_labels("proj-b")["session_labels"]], ["EXE-01"])
        self.assertEqual(self.store.session_labels("proj-a", label="EXE-01")["session_label"]["step_id"], step_a)
        self.assertEqual(self.store.session_labels("proj-b", label="EXE-01")["session_label"]["step_id"], step_b)
        self.assert_refused(lambda: self.store.set_session_label("proj-a", "executor", step_id=step_b, label="OTHER"),
                            "в этом проекте нет", ValidationError)

    def test_reference_only_label_does_not_replace_step_id_or_bypass_checks(self):
        self.start()
        first_step = self.store.status("proj-a")["mission"]["step_id"]
        self.store.set_session_label("proj-a", "executor", label="ORC-EXE-02")
        prompt_before = self.store.next_prompt("proj-a")
        answer_before = fill(prompt_before)

        # Метка не заменяет step_id и не принимается в JSON-ответе.
        no_step = {key: value for key, value in answer_before.items() if key != "step_id"}
        self.assert_answer_refused(no_step, "step_id: обязательное поле", ValidationError)
        by_label = {**answer_before, "step_id": "ORC-EXE-02"}
        self.assert_answer_refused(by_label, "такого шага", StateError)
        with_label_field = {**answer_before, "session_label": "ORC-EXE-02"}
        self.assert_answer_refused(with_label_field, "неизвестные поля: session_label", ValidationError)

        # Смена и снятие метки не меняют step_id и не ломают ответ, составленный по прежнему промпту.
        self.store.set_session_label("proj-a", "executor", label="ORC-EXE-02b")
        self.assertEqual(self.store.status("proj-a")["mission"]["step_id"], first_step)
        self.store.set_session_label("proj-a", "executor", clear=True)
        self.assertEqual(self.store.status("proj-a")["mission"]["step_id"], first_step)
        self.assertTrue(self.store.apply_result(answer_before)["applied"])

        # Устаревший и повторный ответы работают как прежде.
        self.store.set_session_label("proj-a", "auditor", label="ORC-AUD-01")
        self.assert_answer_refused({**answer_before, "summary": "Другой ответ"}, "устарел", StateError)
        repeat = self.store.apply_result(answer_before)
        self.assertEqual((repeat["applied"], repeat["duplicate"]), (False, True))

        # Метка на шаге аудитора не освобождает от проверки точного SHA, замечаний и проблем.
        self.apply(**REWORK, critical_security_issues=[new_issue("Утечка")])
        self.apply()
        self.store.set_session_label("proj-a", "auditor", label="ORC-AUD-02")
        good = self.answer()
        self.assert_answer_refused({**good, "resolved_remarks": []}, "remark-1", ValidationError)
        self.assert_answer_refused({**good, "resolved_security_issues": []}, "sec-1", ValidationError)
        self.assert_answer_refused({**good, "sha": BASE}, "sha", ValidationError)
        good["resolved_remarks"][0]["basis"] = "Исправлено"
        good["resolved_security_issues"][0]["basis"] = "Проверено"
        self.assertEqual(self.store.apply_result(good)["closed_security_issues"], ["sec-1"])


class TestExistingDatabasesAndHistoryPreservation(TempDirTestCase):
    def load_sql(self, filename: str, target_name: str):
        path = self.dir / f"{target_name}.db"
        with closing(sqlite3.connect(path)) as conn:
            conn.executescript(filename)
        return path

    def table_rows(self, path, table):
        with closing(sqlite3.connect(path)) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]

    def test_existing_databases_support_joint_labels_and_feedback(self):
        for name, sql, project, role, migrate in (
                ("v030", SAME_SCHEMA_SQL, "named-code", "auditor", True),
                ("v021", PREVIOUS_SQL, "open", "auditor", True)):
            with self.subTest(database=name):
                db = self.load_sql(sql, f"joint-{name}")
                if migrate:
                    self.assertTrue(database.migrate(db)["migrated"])
                store = Store(db)
                answer = fill(store.next_prompt(project))
                answer["tool_feedback"] = [{
                    "tool": "old-bridge", "version": "1", "expected": "ожидалось",
                    "actual": "фактически", "basis": "вымышленное основание", "severity": "wish",
                }]
                label = f"JOINT-{name.upper()}"
                store.set_session_label(project, role, label=label)
                self.assertTrue(store.apply_result(answer)["applied"])
                records = store.list_feedback(project)["items"]
                self.assertEqual(len(records), 1)
                self.assertEqual(records[0]["tool"], "old-bridge")
                self.assertTrue(store.apply_result(answer)["duplicate"])
                self.assertEqual(len(store.list_feedback(project)["items"]), 1)
                self.assertEqual(store.session_labels(project, label=label)["session_label"]["label"], label)

    def test_existing_0_3_0_and_0_3_1_databases_keep_all_data_and_support_labels_after_migration(self):
        for name, sql, project, role, label in (
                ("v030", SAME_SCHEMA_SQL, "named-code", "auditor", "NC-AUD-01"),
                ("v031", EXPLAINED_SQL, "lost", "auditor", "LOST-AUD-01")):
            with self.subTest(database=name):
                db = self.load_sql(sql, name)
                before_dump = dump(db)
                before_tables = {table: self.table_rows(db, table)
                                 for table in ("projects", "missions", "steps", "answers", "events", "security_issues")}

                # Штатная миграция с копией: данные прежних строк не меняются,
                # у миссий появляется только execution_mode='sequential'.
                report = database.migrate(db)
                self.assertTrue(report["migrated"])
                self.assertEqual(dump(report["backup"]), before_dump)
                before_tables["missions"] = [{**row, "execution_mode": "sequential", "phase_id": None}
                                             for row in before_tables["missions"]]
                before_tables["projects"] = [{**row, "repo_folder": None, "host_name": None,
                                               "access_mode": None, "operator_note": None}
                                              for row in before_tables["projects"]]

                store = Store(db)
                before_status = store.status(project)
                before_prompt = store.next_prompt(project)
                self.assertIsNone(before_status["mission"]["session_label"])
                self.assertEqual(before_status["session_labels"], [])
                self.assertNotIn("Session label", before_prompt)

                # Назначение метки добавляет только событие в events и сохраняет все прежние строки.
                old_step_id = before_status["mission"]["step_id"]
                stale_answer = fill(before_prompt)
                assigned = store.set_session_label(project, role, label=label)
                self.assertEqual((assigned["label"], assigned["step_id"]), (label, old_step_id))
                self.assertIn(f"Session label: {label}", store.next_prompt(project))
                for table, old_rows in before_tables.items():
                    if table == "events":
                        self.assertEqual(self.table_rows(db, "events")[len(old_rows):][0]["event_type"],
                                         "session_label_set")
                        self.assertEqual(self.table_rows(db, "events")[:len(old_rows)], old_rows)
                    else:
                        self.assertEqual(self.table_rows(db, table), old_rows)

                # Устаревший ответ и актуальный ответ на прежний step_id работают без изменений.
                store.set_session_label(project, role, clear=True)
                accepted = store.apply_result(stale_answer)
                self.assertTrue(accepted["applied"])
                store.set_session_label(project, "reviewer", label=f"{name.upper()}-REV")
                # Повтор того же ответа распознаётся как дубликат, а отличающийся — как устаревший.
                self.assertTrue(store.apply_result(stale_answer)["duplicate"])
                if stale_answer["type"] == "auditor_result":
                    different = {**stale_answer, "criteria_results": []}
                else:
                    different = {**stale_answer, "remarks": ["Другое замечание"]}
                with self.assertRaisesRegex(StateError, "устарел"):
                    store.apply_result(different)

    def test_migrated_0_1_0_and_0_2_1_databases_preserve_data_and_support_labels(self):
        for name, sql, project, role, label in (
                ("v010", LEGACY_SQL, "legacy-active", "reviewer", "LEG-REV-01"),
                ("v021", PREVIOUS_SQL, "open", "auditor", "OPEN-AUD-01")):
            with self.subTest(database=name):
                db = self.load_sql(sql, name)
                before_dump = dump(db)
                before_files = {p.name: p.read_bytes() for p in self.dir.iterdir() if p.is_file()}
                with self.assertRaisesRegex(DatabaseFileError, "migrate"):
                    Store(db).set_session_label(project, role, label=label)
                with self.assertRaisesRegex(DatabaseFileError, "migrate"):
                    Store(db).session_labels(project)
                self.assertEqual({p.name: p.read_bytes() for p in self.dir.iterdir() if p.is_file()}, before_files)

                tables = (("projects", "settings", "missions", "events") if name == "v010"
                          else ("projects", "settings", "missions", "steps", "answers", "events", "security_issues"))
                old_tables = {table: self.table_rows(db, table) for table in tables}
                report = database.migrate(db)
                self.assertTrue(report["migrated"])
                self.assertEqual(dump(report["backup"]), before_dump)

                store = Store(db)
                if name == "v010":
                    store.new_mission(project, "Продолжить", BASE, "m-new")
                assigned = store.set_session_label(project, role, label=label)
                self.assertEqual((assigned["label"], assigned["role"]), (label, role))
                self.assertEqual(store.session_labels(project, label=label)["session_label"]["label"], label)
                prompt = store.next_prompt(project)
                self.assertIn(f"Session label: {label}", prompt)
                if name == "v021":
                    # Метка на шаге аудитора не обходит незакрытую проблему sec-1 типа unclear из 0.2.1.
                    blocked = {**fill(prompt),
                               "resolved_security_issues": [{"id": "sec-1", "basis": "Закрыто"}]}
                    with self.assertRaisesRegex(ValidationError, "sec-1"):
                        store.apply_result(blocked)
                for table, old_rows in old_tables.items():
                    current = self.table_rows(db, table)[:len(old_rows)]
                    if table == "missions" and name == "v010":
                        self.assertEqual(len(current), len(old_rows))
                    elif table == "events" and name == "v010":
                        self.assertEqual([{k: v for k, v in row.items() if k != "answer_step_id"}
                                          for row in current], old_rows)
                    elif table == "security_issues" and name == "v021":
                        self.assertEqual([{k: v for k, v in row.items() if k not in ("concerns", "concerns_reason")}
                                          for row in current], old_rows)
                    elif table == "missions":
                        self.assertEqual([{k: v for k, v in row.items()
                                           if k not in ("execution_mode", "phase_id")}
                                          for row in current], old_rows)
                    elif table == "projects":
                        # Контекст ПК (схема 5) и примечание оператора пусты у прежних проектов.
                        self.assertEqual([{k: v for k, v in row.items()
                                           if k not in ("repo_folder", "host_name", "access_mode", "operator_note")}
                                          for row in current], old_rows)
                    else:
                        self.assertEqual(current, old_rows)


class TestSessionLabelsCliAndConcurrency(TempDirTestCase):
    def ok(self, db, *args, **options):
        result = run_cli(db, *args, **options)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return result.stdout

    def ok_json(self, db, *args, **options):
        return json.loads(self.ok(db, *args, **options))

    def refused(self, db, *args, text="", code=2, **options):
        result = run_cli(db, *args, **options)
        self.assertEqual((result.returncode, result.stdout), (code, ""), result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn(text, result.stderr)

    def prepare(self, db):
        self.ok(db, "init")
        self.ok(db, "project-create", "--name", "Żółw и ёж", "--repo", REPO, "--id", "proj-a")
        self.ok(db, "new-mission", "--project", "proj-a", "--goal", "Приветствие", "--base-sha", BASE, "--id", "mission-a")

    def test_cli_owner_workflow_and_project_selection_rules(self):
        db = self.dir / "orch.db"
        self.prepare(db)

        # Без project-select команда label-show отказывает, а label-set требует явный --project.
        self.refused(db, "label-show", text="Проект не выбран")
        self.refused(db, "label-set", "--role", "reviewer", "--label", "ORC-REV-01", text="--project")
        self.ok(db, "project-select", "proj-a")
        self.refused(db, "label-set", "--role", "reviewer", "--label", "ORC-REV-01", text="--project")

        # Назначение и просмотр.
        step_id = self.ok_json(db, "status")["mission"]["step_id"]
        empty_show = self.ok_json(db, "label-show")
        self.assertEqual((empty_show["session_labels"], empty_show["project"]["name"]), ([], "Żółw и ёж"))

        set_out = self.ok_json(db, "label-set", "--project", "proj-a", "--role", "reviewer", "--label", "ORC-REV-01")
        self.assertEqual((set_out["label"], set_out["step_id"], set_out["role"]), ("ORC-REV-01", step_id, "reviewer"))

        shown = self.ok_json(db, "label-show")
        self.assertEqual([item["label"] for item in shown["session_labels"]], ["ORC-REV-01"])
        by_step = self.ok_json(db, "label-show", "--step", step_id)
        self.assertEqual((by_step["role"], by_step["session_label"]["label"]), ("reviewer", "ORC-REV-01"))
        by_label = self.ok_json(db, "label-show", "--label", "orc-rev-01")
        self.assertEqual((by_label["project_id"], by_label["session_label"]["label"]), ("proj-a", "ORC-REV-01"))

        # Промпт в UTF-8, включая сохранение через --out.
        saved = self.dir / "промпт.txt"
        self.assertEqual(self.ok_json(db, "prompt", "--out", saved), {"saved": str(saved)})
        text = saved.read_text(encoding="utf-8-sig")
        self.assertIn("Session label: ORC-REV-01 (reference only: project proj-a, role reviewer, step 1)", text)
        self.assertIn("Żółw и ёж", text)

        # Пустые аргументы и неверный ввод не означают значений по умолчанию.
        before = dump(db)
        self.refused(db, "label-set", "--project", "", "--role", "reviewer", "--label", "X-1", text="не найден")
        self.refused(db, "label-set", "--project", "proj-a", "--role", "reviewer", "--label", "", text="метка")
        self.refused(db, "label-set", "--project", "proj-a", "--role", "reviewer", "--label", "X-1", "--step", "",
                     text="step")
        self.refused(db, "label-show", "--project", "", text="не найден")
        self.refused(db, "label-show", "--project", "proj-a", "--step", "", text="step")
        self.refused(db, "label-show", "--project", "proj-a", "--label", "", text="метка")
        self.assertEqual(dump(db), before)

        # Потерянный вывод (код 4) и безопасный повтор.
        readonly = self.dir / "ro"
        readonly.touch()
        with open(readonly, "rb") as unwritable:
            lost = run_cli(db, "label-set", "--project", "proj-a", "--role", "reviewer", "--clear", stdout=unwritable)
        self.assertEqual(lost.returncode, 4, lost.stderr)
        self.assertIn("изменения записаны", lost.stderr)
        done = dump(db)
        self.refused(db, "label-set", "--project", "proj-a", "--role", "reviewer", "--clear",
                     text="нет назначенной метки")
        self.assertEqual(dump(db), done)

        # Проверка вывода в не-UTF-8 локали Windows.
        for encoding in ("cp1251", "ascii"):
            with self.subTest(encoding=encoding):
                self.ok(db, "label-set", "--project", "proj-a", "--role", "reviewer", "--label", "ORC-REV-02",
                        env={"PYTHONIOENCODING": encoding})
                shown = self.ok_json(db, "label-show", env={"PYTHONIOENCODING": encoding})
                self.assertEqual(shown["session_labels"][0]["label"], "ORC-REV-02")
                self.ok(db, "label-set", "--project", "proj-a", "--role", "reviewer", "--clear",
                        env={"PYTHONIOENCODING": encoding})

    def test_competing_processes_assign_same_label_only_once(self):
        db = self.dir / "race.db"
        self.prepare(db)
        with closing(sqlite3.connect(db, isolation_level=None)) as holder:
            holder.execute("BEGIN IMMEDIATE")
            running = [start_cli(db, "label-set", "--project", "proj-a", "--role", "reviewer", "--label", "ORC-REV-01")
                       for _ in range(3)]
            time.sleep(1.0)
        results = [finish(process) for process in running]
        self.assertEqual(sorted(result.returncode for result in results), [0, 2, 2],
                         [result.stderr for result in results])
        self.assertEqual(sum("уже назначена" in result.stderr for result in results), 2)
        events = [event for event in Store(db).history("proj-a") if event["event_type"] == "session_label_set"]
        self.assertEqual(len(events), 1)

    def test_validation_helper_directly(self):
        self.assertEqual(require_session_label("ORC-EXE-02", "метка"), "ORC-EXE-02")
        self.assertEqual(require_session_label("A", "метка"), "A")
        self.assertEqual(require_session_label("A" * MAX_LABEL_CHARS, "метка"), "A" * MAX_LABEL_CHARS)
        for bad in ("", " A", "A ", "-A", "_A", "A.B", "A/B", "A:B", "A|B", "A" * (MAX_LABEL_CHARS + 1), None, 2):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                require_session_label(bad, "метка")


if __name__ == "__main__":
    unittest.main()
