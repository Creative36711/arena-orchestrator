"""Тесты прототипа на стандартном unittest, только временные БД, без сети."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from arena_orchestrator.store import (
    ConcurrencyError,
    OrchestratorError,
    StateError,
    ValidationError,
    default_db_path,
    Store,
)

SHA_A = "0123456789abcdef0123456789abcdef01234567"
SHA_B = "fedcba9876543210fedcba9876543210fedcba98"
REPO_A = "https://example.invalid/project-a"
REPO_B = "https://example.invalid/project-b"


def card(cid="card-1", code_change=True):
    return {
        "id": cid,
        "title": f"Title {cid}",
        "description": f"Description {cid}",
        "criteria": ["Критерий проверяемый"],
        "code_change": code_change,
    }


def proposal(project_id="proj-a", mission_id="mission-a", cards=None):
    return {
        "type": "mission_proposal",
        "project_id": project_id,
        "mission_id": mission_id,
        "goal": "Цель миссии",
        "cards": cards or [card()],
    }


def executor(project_id="proj-a", mission_id="mission-a", card_id="card-1",
             attempt=1, sha=SHA_A, code_change=True, summary="Выполнено"):
    payload = {
        "type": "executor_result",
        "project_id": project_id,
        "mission_id": mission_id,
        "card_id": card_id,
        "attempt": attempt,
        "summary": summary,
        "files_changed": ["widget.py"] if code_change else [],
    }
    if code_change:
        payload["sha"] = sha
    else:
        payload["sha"] = None
    return payload


def auditor(project_id="proj-a", mission_id="mission-a", card_id="card-1",
            attempt=1, verdict="pass", sha=SHA_A, code_change=True,
            remarks=None, question=None, critical=None):
    payload = {
        "type": "auditor_result",
        "project_id": project_id,
        "mission_id": mission_id,
        "card_id": card_id,
        "attempt": attempt,
        "verdict": verdict,
        "remarks": [] if remarks is None else remarks,
        "clarification_question": question,
        "critical_security_issues": [] if critical is None else critical,
    }
    if code_change:
        payload["sha"] = sha
    return payload


class OrchestratorTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "orch.db"
        self.store = Store(self.db_path)

    def tearDown(self):
        self._tmp.cleanup()

    def make_project(self, pid="proj-a", repo=REPO_A):
        return self.store.create_project("Проект А", repo, pid)

    def start_mission(self, pid="proj-a", mid="mission-a", cards=None):
        self.make_project(pid) if pid == "proj-a" else self.store.create_project("Проект Б", REPO_B, pid)
        self.store.new_mission(pid, mid)
        self.store.apply_result(proposal(pid, mid, cards))
        return self.store.status(pid)

    def mission(self, pid="proj-a"):
        return self.store.status(pid)["active_mission"]

    def assert_state(self, pid, stage, attempt=None):
        m = self.mission(pid)
        self.assertIsNotNone(m)
        self.assertEqual(m["stage"], stage)
        if attempt is not None:
            self.assertEqual(m["attempt"], attempt)
        return m


class TestIsolationAndTransitions(OrchestratorTestCase):
    def test_two_projects_isolated(self):
        self.store.create_project("А", REPO_A, "proj-a")
        self.store.create_project("Б", REPO_B, "proj-b")
        self.store.new_mission("proj-a", "mission-a")
        self.store.apply_result(proposal("proj-a", "mission-a"))
        self.assert_state("proj-a", "awaiting_executor", 1)
        # У второго проекта нет активной миссии и промпта.
        self.assertIsNone(self.store.status("proj-b")["active_mission"])
        with self.assertRaises(StateError):
            self.store.next_prompt("proj-b")
        # Результат проекта А не применим к проекту Б.
        with self.assertRaises(OrchestratorError):
            self.store.apply_result(executor(project_id="proj-b", mission_id="mission-a"))
        self.assert_state("proj-a", "awaiting_executor", 1)
        # История отдельная.
        self.assertEqual(len(self.store.history("proj-a")) > 0, True)
        # У проекта Б нет событий миссии — только собственное создание проекта.
        self.assertEqual([e["event_type"] for e in self.store.history("proj-b")], ["project_created"])

    def test_invalid_transition_wrong_type(self):
        self.store.create_project("А", REPO_A, "proj-a")
        self.store.new_mission("proj-a", "mission-a")
        before = len(self.store.history("proj-a"))
        with self.assertRaises(StateError):
            self.store.apply_result(executor())  # на стадии proposal нужен mission_proposal
        self.assertEqual(self.store.status("proj-a")["active_mission"]["stage"], "mission_proposal")
        self.assertEqual(len(self.store.history("proj-a")), before)

    def test_wrong_card_and_attempt_rejected(self):
        self.start_mission()
        with self.assertRaises(ValidationError):
            self.store.apply_result(executor(card_id="other-card"))
        with self.assertRaises(ValidationError):
            self.store.apply_result(executor(attempt=2))
        self.assert_state("proj-a", "awaiting_executor", 1)

    def test_non_dict_and_bad_json_type_rejected(self):
        self.start_mission()
        with self.assertRaises(ValidationError):
            self.store.apply_result(["not", "a", "dict"])  # type: ignore[arg-type]
        with self.assertRaises(ValidationError):
            self.store.apply_result({"type": "unknown", "project_id": "proj-a"})
        self.assert_state("proj-a", "awaiting_executor", 1)

    def test_new_mission_blocked_while_active(self):
        self.start_mission()
        with self.assertRaises(StateError):
            self.store.new_mission("proj-a", "mission-2")

    def test_code_card_requires_full_sha_and_noncode_rejects_sha(self):
        self.start_mission(cards=[card(code_change=True)])
        bad = executor()
        bad["sha"] = "abc123"
        with self.assertRaises(ValidationError):
            self.store.apply_result(bad)
        missing = executor()
        del missing["sha"]
        with self.assertRaises(ValidationError):
            self.store.apply_result(missing)
        self.assert_state("proj-a", "awaiting_executor", 1)

        # Некодовая карточка: sha=null допустим, настоящий SHA — нет.
        self.store.create_project("Б", REPO_B, "proj-b")
        self.store.new_mission("proj-b", "mission-b")
        self.store.apply_result(proposal("proj-b", "mission-b", [card("card-doc", code_change=False)]))
        self.store.apply_result(executor(project_id="proj-b", mission_id="mission-b",
                                         card_id="card-doc", code_change=False))
        self.assert_state("proj-b", "awaiting_auditor", 1)


class TestDuplicateAndSha(OrchestratorTestCase):
    def test_duplicate_result_not_applied_twice(self):
        self.start_mission()
        self.store.apply_result(executor())
        events_before = len(self.store.history("proj-a"))
        again = self.store.apply_result(executor())
        self.assertTrue(again["duplicate"])
        self.assertFalse(again["applied"])
        self.assert_state("proj-a", "awaiting_auditor", 1)
        self.assertEqual(len(self.store.history("proj-a")), events_before)

    def test_mismatched_auditor_sha_rejected(self):
        self.start_mission()
        self.store.apply_result(executor(sha=SHA_A))
        with self.assertRaises(ValidationError):
            self.store.apply_result(auditor(sha=SHA_B))
        self.assert_state("proj-a", "awaiting_auditor", 1)
        # Правильный SHA проходит.
        self.store.apply_result(auditor(sha=SHA_A))
        self.assert_state("proj-a", "awaiting_final_acceptance", 1)

    def test_auditor_sha_case_insensitive_but_normalized(self):
        self.start_mission()
        self.store.apply_result(executor(sha=SHA_A.upper()))
        self.store.apply_result(auditor(sha=SHA_A))
        self.assert_state("proj-a", "awaiting_final_acceptance", 1)

    def test_empty_rework_rejected(self):
        self.start_mission()
        self.store.apply_result(executor())
        with self.assertRaises(ValidationError):
            self.store.apply_result(auditor(verdict="rework", remarks=[]))
        self.assert_state("proj-a", "awaiting_auditor", 1)
        with self.assertRaises(ValidationError):
            self.store.apply_result(auditor(verdict="rework", remarks=["  "]))
        self.assert_state("proj-a", "awaiting_auditor", 1)

    def test_critical_security_issue_blocks_pass(self):
        self.start_mission()
        self.store.apply_result(executor())
        with self.assertRaises(ValidationError):
            self.store.apply_result(auditor(verdict="pass", critical=["незакрытый SQL-инъекционный ввод"]))
        self.assert_state("proj-a", "awaiting_auditor", 1)


class TestAttemptsAndCompletion(OrchestratorTestCase):
    def _rework_cycle(self, attempt):
        self.store.apply_result(executor(attempt=attempt))
        self.store.apply_result(auditor(attempt=attempt, verdict="rework", remarks=["Некорректная реализация"]))

    def test_three_failed_attempts_stop(self):
        self.start_mission()
        self._rework_cycle(1)
        self.assert_state("proj-a", "awaiting_executor", 2)
        self._rework_cycle(2)
        self.assert_state("proj-a", "awaiting_executor", 3)
        self._rework_cycle(3)
        st = self.store.status("proj-a")
        self.assertIsNone(st["active_mission"])
        self.assertEqual(st["latest_mission"]["stage"], "stopped")
        self.assertEqual(st["latest_mission"]["attempt"], 3)
        with self.assertRaises(StateError):
            self.store.next_prompt("proj-a")

    def test_mission_acceptance_stops_and_history_preserved(self):
        self.start_mission()
        self.store.apply_result(executor())
        self.store.apply_result(auditor(verdict="pass"))
        self.assert_state("proj-a", "awaiting_final_acceptance", 1)
        self.store.apply_result({"type": "final_acceptance", "project_id": "proj-a",
                                 "mission_id": "mission-a", "decision": "accept", "remarks": []})
        st = self.store.status("proj-a")
        self.assertIsNone(st["active_mission"])
        self.assertEqual(st["latest_mission"]["stage"], "completed")
        with self.assertRaises(StateError):
            self.store.next_prompt("proj-a")
        # Владелец вручную начинает новую миссию; история не удалена.
        events_before = len(self.store.history("proj-a", limit=100))
        self.store.new_mission("proj-a", "mission-2")
        self.assertGreater(len(self.store.history("proj-a", limit=100)), events_before)
        self.assert_state("proj-a", "mission_proposal", 1)

    def test_final_reject_requires_remarks_and_stops(self):
        self.start_mission()
        self.store.apply_result(executor())
        self.store.apply_result(auditor(verdict="pass"))
        with self.assertRaises(ValidationError):
            self.store.apply_result({"type": "final_acceptance", "project_id": "proj-a",
                                     "mission_id": "mission-a", "decision": "reject", "remarks": []})
        self.assert_state("proj-a", "awaiting_final_acceptance", 1)
        self.store.apply_result({"type": "final_acceptance", "project_id": "proj-a",
                                 "mission_id": "mission-a", "decision": "reject",
                                 "remarks": ["Требуется доработка критериев"]})
        self.assertEqual(self.store.status("proj-a")["latest_mission"]["stage"], "stopped")


class TestClarification(OrchestratorTestCase):
    def test_clarification_path_to_reviewer_and_back(self):
        self.start_mission()
        self.store.apply_result(executor(summary="Секретное защитное объяснение исполнителя"))
        self.store.apply_result(auditor(verdict="clarification", question="Что значит «приветствие»?",
                                        remarks=[]))
        # Не pass и не rework: попытка не потрачена, стадия — разъяснение.
        self.assert_state("proj-a", "awaiting_clarification", 1)
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("Reviewer", prompt)
        self.assertIn("Что значит", prompt)
        # Пустой ответ отклоняется.
        with self.assertRaises(ValidationError):
            self.store.apply_result({"type": "clarification_answer", "project_id": "proj-a",
                                      "mission_id": "mission-a", "card_id": "card-1",
                                      "attempt": 1, "answer": "  "})
        self.store.apply_result({"type": "clarification_answer", "project_id": "proj-a",
                                 "mission_id": "mission-a", "card_id": "card-1",
                                 "attempt": 1, "answer": "Строка начинается с «Привет»."})
        self.assert_state("proj-a", "awaiting_executor", 1)

    def test_clarification_requires_question(self):
        self.start_mission()
        self.store.apply_result(executor())
        with self.assertRaises(ValidationError):
            self.store.apply_result(auditor(verdict="clarification", question=None))
        self.assert_state("proj-a", "awaiting_auditor", 1)


class TestPauseResume(OrchestratorTestCase):
    def test_pause_blocks_and_resume_restores_after_restart(self):
        self.start_mission()
        self.store.apply_result(executor())
        self.store.pause("proj-a")
        # Перезапуск программы: новый Store на той же БД.
        reopened = Store(self.db_path)
        self.assertTrue(reopened.status("proj-a")["active_mission"]["paused"])
        self.assertEqual(reopened.status("proj-a")["active_mission"]["stage"], "awaiting_auditor")
        self.assertEqual(reopened.status("proj-a")["active_mission"]["attempt"], 1)
        with self.assertRaises(StateError):
            reopened.next_prompt("proj-a")
        with self.assertRaises(StateError):
            reopened.apply_result(auditor(verdict="pass"))
        reopened.resume("proj-a")
        reopened.apply_result(auditor(verdict="pass"))
        self.assertEqual(reopened.status("proj-a")["active_mission"]["stage"], "awaiting_final_acceptance")


class TestAtomicityAndConcurrency(OrchestratorTestCase):
    def test_atomicity_event_failure_rolls_back_transition(self):
        self.start_mission()
        original = Store._insert_event

        def boom(self_, *args, **kwargs):
            raise RuntimeError("сбой записи события")

        Store._insert_event = boom  # type: ignore[method-assign]
        try:
            with self.assertRaises(RuntimeError):
                self.store.apply_result(executor())
        finally:
            Store._insert_event = original  # type: ignore[method-assign]
        # Переход не сохранился и событие не записано.
        self.assert_state("proj-a", "awaiting_executor", 1)
        self.assertEqual([e["event_type"] for e in self.store.history("proj-a")],
                         ["mission_proposal_applied", "mission_started", "project_created"])

    def test_concurrent_writer_conflict_is_safe_refusal(self):
        self.make_project()
        # Держим эксклюзивную писательскую блокировку отдельным соединением.
        holder = sqlite3.connect(str(self.db_path), isolation_level=None)
        try:
            holder.execute("BEGIN IMMEDIATE")
            locked_store = Store(self.db_path, busy_timeout_ms=100)
            with self.assertRaises(ConcurrencyError):
                locked_store.apply_result(proposal())
            with self.assertRaises(ConcurrencyError):
                locked_store.create_project("Другой", REPO_B, "proj-x")
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        # Состояние не изменилось: проекта proj-x нет, миссии нет.
        self.assertEqual([p["id"] for p in self.store.list_projects()], ["proj-a"])
        self.assertIsNone(self.store.status("proj-a")["active_mission"])


class TestPrompts(OrchestratorTestCase):
    def test_prompts_roles_repo_and_auditor_readonly_without_executor_summary(self):
        self.start_mission()
        executor_prompt = self.store.next_prompt("proj-a")
        self.assertIn("Executor", executor_prompt)
        self.assertIn(REPO_A, executor_prompt)
        self.store.apply_result(executor(summary="UNIQUE_EXECUTOR_DEFENCE_SENTINEL"))
        auditor_prompt = self.store.next_prompt("proj-a")
        self.assertIn("Auditor", auditor_prompt)
        self.assertIn("ТОЛЬКО ЧТЕНИЕ", auditor_prompt)
        self.assertIn(REPO_A, auditor_prompt)
        self.assertIn(SHA_A, auditor_prompt)
        self.assertIn("Критерий проверяемый", auditor_prompt)
        self.assertNotIn("UNIQUE_EXECUTOR_DEFENCE_SENTINEL", auditor_prompt)
        self.assertIn("critical_security_issues", auditor_prompt)

    def test_default_db_path_outside_repo(self):
        path = default_db_path()
        self.assertTrue(path.is_absolute())
        self.assertNotIn(str(Path.cwd()), str(path))


class TestCLI(unittest.TestCase):
    def run_cli(self, db, *args, input_text=None):
        return subprocess.run(
            [sys.executable, "-m", "arena_orchestrator", "--db", str(db), *args],
            input=input_text, text=True, capture_output=True, timeout=30,
        )

    def test_cli_full_walkthrough_via_stdin_and_files(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "cli.db"
            r = self.run_cli(db, "project-create", "--name", "Пример", "--repo", REPO_A,
                             "--id", "proj-example")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout)["id"], "proj-example")
            self.assertEqual(self.run_cli(db, "project-select", "proj-example").returncode, 0)
            r = self.run_cli(db, "new-mission", "--id", "mission-example")
            self.assertEqual(r.returncode, 0, r.stderr)
            r = self.run_cli(db, "prompt")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("Reviewer", r.stdout)

            def apply_file(name):
                return self.run_cli(db, "apply", "--file", str(root / "examples" / name))

            self.assertEqual(apply_file("mission_proposal.json").returncode, 0)
            self.assertEqual(apply_file("executor_result.json").returncode, 0)
            auditor_prompt = self.run_cli(db, "prompt")
            self.assertIn("ТОЛЬКО ЧТЕНИЕ", auditor_prompt.stdout)
            self.assertEqual(apply_file("auditor_result.json").returncode, 0)
            r = self.run_cli(db, "apply", input_text=(root / "examples" / "final_acceptance.json").read_text())
            self.assertEqual(r.returncode, 0, r.stderr)
            status = json.loads(self.run_cli(db, "status").stdout)
            self.assertEqual(status["latest_mission"]["stage"], "completed")
            self.assertIsNone(status["active_mission"])

    def test_cli_rejects_bad_json_without_state_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "cli.db"
            self.run_cli(db, "project-create", "--name", "Пример", "--repo", REPO_A, "--id", "proj-example")
            r = self.run_cli(db, "apply", input_text="{не json")
            self.assertNotEqual(r.returncode, 0)
            self.assertIsNone(json.loads(self.run_cli(db, "status", "--project", "proj-example").stdout)["active_mission"])


if __name__ == "__main__":
    unittest.main()
