"""Параллельный режим миссии: независимые и зависимые карточки, per-card аудит,
конкурентные ответы, критичные проблемы, явная интеграция и миграция схем.

Последовательный режим здесь только для сравнения: он остаётся режимом по умолчанию
и своим тестам в test_orchestrator.py не мешает.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest import mock

from arena_orchestrator import answers, database, store as store_module
from arena_orchestrator.errors import ConcurrencyError, DatabaseFileError, StateError, ValidationError
from arena_orchestrator.store import Store
from support import (BASE, EXPLAINED_SQL, LEGACY_SQL, PREVIOUS_SQL, REPO, ROOT, SAME_SCHEMA_SQL, StoreTestCase,
                     TempDirTestCase, card, dump, fill, finish, new_issue, run_cli, start_cli)


def pcard(card_id, deps=None, code=True):
    parsed = card(card_id, code_change=code)
    if deps is not None:
        parsed["depends_on"] = list(deps)
    return parsed


def v2card(card_id, deps=None, allowed=(), covers=("c1",)):
    """Карточка proposal v2 для параллельных проверок слоя 1 (D-014)."""
    parsed = pcard(card_id, deps)
    parsed.update({
        "covers": list(covers),
        "negative_case": "Негатив: путь за пределами allowed_paths отклоняется",
        "allowed_paths": list(allowed),
        "context_files": [],
        "commands": ["python3 -m unittest tests.test_parallel"],
        "role_id": "executor",
    })
    return parsed


MISSION_CRITERIA = [{"id": "c1", "text": "Критерий миссии"}]


def observation(severity="critical", concerns="code"):
    item = {"tool": "bridge", "version": "1", "expected": "ожидалось", "actual": "фактически",
            "basis": "наблюдение", "severity": severity}
    if severity == "critical":
        item["concerns"] = concerns
    return item


class ParallelCase(StoreTestCase):
    def start_parallel(self, cards, project="proj-a", mission="mission-a"):
        self.store.create_project("Проект", f"{REPO}-{project}", project)
        self.store.new_mission(project, "Цель", BASE, mission, parallel=True)
        return self.apply(project, cards=cards)

    def prompt_for(self, card_id, project="proj-a"):
        return self.store.next_prompt(project, card_id=card_id)

    def answer_for(self, card_id, project="proj-a", **changes):
        return fill(self.prompt_for(card_id, project), **changes)

    def apply_for(self, card_id, project="proj-a", **changes):
        return self.store.apply_result(self.answer_for(card_id, project, **changes))

    def accept_card(self, card_id, project="proj-a"):
        self.apply_for(card_id, project)
        return self.apply_for(card_id, project)

    def open_steps(self, project="proj-a"):
        return self.store.status(project)["mission"]["open_steps"]

    def cards_status(self, project="proj-a"):
        return {entry["id"]: entry for entry in self.store.status(project)["mission"]["cards"]}

    def run_concurrently(self, answers):
        barrier = threading.Barrier(len(answers))

        def worker(answer):
            barrier.wait(timeout=15)
            try:
                return ("ok", Store(self.db).apply_result(answer))
            except Exception as exc:  # исход представителя потока нужен тесту целиком
                return ("err", exc)

        with ThreadPoolExecutor(max_workers=len(answers)) as pool:
            return list(pool.map(worker, answers))


class TestParallelPlanning(ParallelCase):
    def test_two_independent_cards_run_together(self):
        applied = self.start_parallel([pcard("a"), pcard("b")])
        self.assertEqual(len(applied["open_steps"]), 2)
        self.assertEqual({step["card_id"] for step in applied["open_steps"]}, {"a", "b"})
        self.assertEqual({step["stage"] for step in applied["open_steps"]}, {"awaiting_executor"})
        # Без выбора программа промпт не угадывает, а перечисляет готовые шаги.
        with self.assertRaisesRegex(StateError, "--card"):
            self.store.next_prompt("proj-a")
        prompt_a, prompt_b = self.prompt_for("a"), self.prompt_for("b")
        self.assertNotEqual(fill(prompt_a)["step_id"], fill(prompt_b)["step_id"])
        statuses = self.cards_status()
        self.assertEqual((statuses["a"]["status"], statuses["b"]["status"]), ("in_progress", "in_progress"))

        # b идёт первым и получает rework: у a от этого ничего не меняется.
        step_a = fill(prompt_a)["step_id"]
        self.apply_for("b")
        self.apply_for("b", verdict="rework", remarks=["Не работает"])
        self.assertEqual(fill(self.prompt_for("a"))["step_id"], step_a)
        retry_b = fill(self.prompt_for("b"))
        self.assertEqual(retry_b["attempt"], 2)

        passed = self.accept_card("a")
        self.assertTrue(all(step["card_id"] == "b" for step in passed["open_steps"]))
        self.assertTrue(self.cards_status()["a"]["accepted"])
        self.assertFalse(self.cards_status()["b"]["accepted"])

    def test_dependent_card_waits_for_all_dependencies(self):
        self.start_parallel([pcard("a"), pcard("d"), pcard("b", ["a"]), pcard("c", ["a", "b"])])
        self.assertEqual({step["card_id"] for step in self.open_steps()}, {"a", "d"})
        with self.assertRaisesRegex(StateError, "не приняты зависимости a"):
            self.prompt_for("b")
        with self.assertRaisesRegex(StateError, "a, b"):
            self.prompt_for("c")

        self.accept_card("a")
        self.assertEqual({step["card_id"] for step in self.open_steps()}, {"b", "d"})
        with self.assertRaisesRegex(StateError, "не приняты зависимости b"):
            self.prompt_for("c")
        prompt_b = self.prompt_for("b")
        self.assertIn("Dependencies of this card: a", prompt_b)

        self.accept_card("b")
        self.assertIn("c", {step["card_id"] for step in self.open_steps()})
        self.accept_card("d")
        self.accept_card("c")
        self.assertEqual(self.stage(), "awaiting_final_acceptance")

    def test_explicit_empty_and_missing_depends_on_both_mean_independent(self):
        applied = self.start_parallel([pcard("a", []), pcard("b")])
        self.assertEqual({step["card_id"] for step in applied["open_steps"]}, {"a", "b"})

    def test_invalid_dependency_plans_are_refused_atomically(self):
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a", parallel=True)
        bad_plans = {
            "цикл": ([pcard("a", ["b"]), pcard("b", ["a"])], "цикл"),
            "неизвестная": ([pcard("a", ["ghost"])], "отсутствующих"),
            "сама на себя": ([pcard("a", ["a"])], "самой себя"),
            "дубль": ([pcard("a"), pcard("b", ["a", "a"])], "уникальными"),
        }
        for name, (cards, text) in bad_plans.items():
            with self.subTest(plan=name):
                self.assert_answer_refused(fill(self.store.next_prompt("proj-a"), cards=cards), text)
        # Шаг планирования по-прежнему открыт: валидный план принимается после отказов.
        applied = self.apply(cards=[pcard("a")])
        self.assertEqual(len(applied["open_steps"]), 1)

    def test_sequential_mission_rejects_dependencies_and_stays_default(self):
        self.store.create_project("Проект", REPO, "proj-a")
        position = self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        self.assertNotIn("execution_mode", position)
        self.assertNotIn("open_steps", position)
        self.assert_answer_refused(self.answer(cards=[pcard("a", ["b"]), pcard("b")]), "не параллельная")
        applied = self.apply(cards=[pcard("a"), pcard("b")])
        self.assertNotIn("open_steps", applied)
        self.assertEqual(self.stage(), "awaiting_executor")


class TestParallelDagValidation(ParallelCase):
    """D-014 критерий 1: DAG валидируется на proposal — цикл, покрытие, allowed_paths."""

    def _parallel_open(self):
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a", parallel=True)

    def _proposal(self, cards, criteria=MISSION_CRITERIA):
        return fill(self.store.next_prompt("proj-a"), cards=cards, criteria=criteria)

    def test_overlap_of_simultaneously_ready_cards_is_refused_naming_pair(self):
        self._parallel_open()
        cards = [v2card("a", allowed=["src/shared.py"]), v2card("b", allowed=["src/shared.py"])]
        self.assert_answer_refused(self._proposal(cards), "карточек a и b пересекаются", ValidationError)
        self.assertEqual(self.stage(), "mission_proposal")  # план не принят, шаг планирования открыт

    def test_overlap_by_directory_prefix_is_refused(self):
        self._parallel_open()
        cards = [v2card("a", allowed=["tests"]), v2card("b", allowed=["tests/test_x.py"])]
        self.assert_answer_refused(self._proposal(cards), "пересекаются (tests / tests/test_x.py)",
                                   ValidationError)

    def test_overlap_is_allowed_for_comparable_cards(self):
        self._parallel_open()
        cards = [v2card("a", allowed=["src/shared.py"]), v2card("b", ["a"], allowed=["src/shared.py"])]
        applied = self.store.apply_result(self._proposal(cards))
        self.assertTrue(applied["applied"])
        self.assertEqual({step["card_id"] for step in applied["open_steps"]}, {"a"})  # b ждёт a

    def test_disjoint_allowed_paths_are_accepted(self):
        self._parallel_open()
        cards = [v2card("a", allowed=["src/a.py"]), v2card("b", allowed=["src/b.py"]),
                 v2card("c", ["a"], allowed=["src/c.py"])]
        applied = self.store.apply_result(self._proposal(cards))
        self.assertTrue(applied["applied"])
        self.assertEqual({step["card_id"] for step in applied["open_steps"]}, {"a", "b"})

    def test_uncovered_criterion_is_refused_in_parallel_proposal(self):
        self._parallel_open()
        cards = [v2card("a", allowed=["src/a.py"], covers=("c1",))]
        criteria = [*MISSION_CRITERIA, {"id": "c2", "text": "Второй критерий"}]
        self.assert_answer_refused(self._proposal(cards, criteria), "без покрытия карточками (covers): c2",
                                   ValidationError)

    def test_integrated_sha_is_recorded_on_each_accepted_card(self):
        self.start_parallel([pcard("a"), pcard("b")])
        self.accept_card("a")
        self.accept_card("b")
        self.assertIsNone(self.cards_status()["a"]["integrated_sha"])
        integrated = hashlib.sha1(b"integrated-d014").hexdigest()
        applied = self.store.apply_result(fill(
            self.store.next_prompt("proj-a"), integrated_sha=integrated,
            integration_basis="merge веток a и b, конфликтов не было, проверки на интегрированном запуске прошли"))
        self.assertEqual(applied["status"], "completed")
        statuses = self.cards_status()
        self.assertEqual(statuses["a"]["integrated_sha"], integrated)
        self.assertEqual(statuses["b"]["integrated_sha"], integrated)
        self.assertIsNotNone(statuses["a"]["branch"])


@unittest.skipUnless(shutil.which("git"), "нужен git для проверки грязного дерева")
class TestParallelDirtyTree(ParallelCase):
    """D-014 критерий 3: старт и синхронизация отказывают при непустом git status --porcelain."""

    def setUp(self):
        super().setUp()
        self.repo = self.dir / "repo"
        self.repo.mkdir()
        for args in (["init", "-q", str(self.repo)],
                     ["-C", str(self.repo), "config", "user.email", "t@example.invalid"],
                     ["-C", str(self.repo), "config", "user.name", "Тест"],
                     ["-C", str(self.repo), "config", "commit.gpgsign", "false"]):
            subprocess.run(["git", *args], check=True, capture_output=True, timeout=30)
        (self.repo / "tracked.txt").write_text("база\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True, capture_output=True, timeout=30)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "init"],
                       check=True, capture_output=True, timeout=30)

    def _start(self, cards):
        self.store.create_project("Проект", REPO, "proj-a", repo_folder=str(self.repo))
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a", parallel=True)
        return self.apply(cards=cards)

    def _dirty(self):
        (self.repo / "dirty.txt").write_text("грязно\n", encoding="utf-8")

    def _clean(self):
        (self.repo / "dirty.txt").unlink(missing_ok=True)

    def test_proposal_start_is_refused_on_dirty_tree_naming_file(self):
        self.store.create_project("Проект", REPO, "proj-a", repo_folder=str(self.repo))
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a", parallel=True)
        self._dirty()
        payload = fill(self.store.next_prompt("proj-a"), cards=[pcard("a"), pcard("b")])
        self.assert_answer_refused(payload, "dirty.txt", ValidationError)
        self.assertEqual(self.stage(), "mission_proposal")
        self._clean()
        applied = self.store.apply_result(payload)  # тот же ответ принимается после очистки дерева
        self.assertTrue(applied["applied"])
        self.assertEqual({step["card_id"] for step in applied["open_steps"]}, {"a", "b"})

    def test_executor_prompt_start_is_refused_on_dirty_tree(self):
        self._start([pcard("a"), pcard("b")])
        self._dirty()
        for action in (lambda: self.store.issue_prompt("proj-a", card_id="a"),
                       lambda: self.store.handoff_prompt("proj-a", card_id="a")):
            with self.assertRaisesRegex(ValidationError, "dirty\\.txt"):
                action()
        self._clean()
        self.assertEqual(fill(self.store.issue_prompt("proj-a", card_id="a"))["card_id"], "a")

    def test_dependent_sync_is_refused_on_dirty_tree_then_retries(self):
        self._start([pcard("a"), pcard("b"), pcard("c", ["a", "b"])])
        self.accept_card("a")
        self.apply_for("b")  # executor b готов, его аудит — синхронизация c
        auditor_b = self.answer_for("b")
        self._dirty()
        self.assert_answer_refused(auditor_b, "dirty.txt", ValidationError)
        self._clean()
        applied = self.store.apply_result(auditor_b)  # откат был полным: тот же ответ принят после очистки
        self.assertTrue(applied["applied"])
        self.assertIn("c", {step["card_id"] for step in self.open_steps()})


class TestParallelAttempts(ParallelCase):
    def test_rework_retries_only_its_own_card(self):
        self.start_parallel([pcard("a"), pcard("b")])
        step_b = fill(self.prompt_for("b"))["step_id"]
        self.apply_for("a")
        self.apply_for("a", verdict="rework", remarks=["Исправь"])
        self.assertEqual(fill(self.prompt_for("a"))["attempt"], 2)
        self.assertEqual(fill(self.prompt_for("b"))["step_id"], step_b)
        self.assertEqual(self.cards_status()["a"]["rejected_attempts"], 1)
        self.assertEqual(self.cards_status()["b"]["rejected_attempts"], 0)

    def test_attempts_exhausted_stops_mission_and_cancels_other_steps(self):
        self.start_parallel([pcard("a"), pcard("b")])
        stale_b = self.answer_for("b")
        for _ in range(3):
            self.apply_for("a")
            self.apply_for("a", verdict="rework", remarks=["Всё ещё не то"])
        mission = self.store.status("proj-a")["mission"]
        self.assertEqual((mission["status"], mission["stop_kind"]), ("stopped", "attempts_exhausted"))
        self.assertEqual(mission["open_steps"], [])
        record = self.store.step_history("proj-a", stale_b["step_id"])
        self.assertEqual(record["status"], "cancelled")
        self.assertEqual(record["events"][0]["event_type"], "auditor_rework")
        self.assertIn(stale_b["step_id"], record["events"][0]["details"]["cancelled_step_ids"])
        with self.assertRaisesRegex(StateError, "устарел"):
            self.store.apply_result(stale_b)

    def test_clarification_belongs_to_its_own_card(self):
        self.start_parallel([pcard("a"), pcard("b")])
        step_b = fill(self.prompt_for("b"))["step_id"]
        executor_answer = self.answer_for("a")
        self.store.apply_result(executor_answer)
        executor_step = executor_answer["step_id"]
        self.apply_for("a", verdict="clarification", clarification_question="Что значит «быстро»?")
        clarification = fill(self.prompt_for("a"))
        self.assertEqual(clarification["type"], "clarification_answer")
        self.assertEqual(fill(self.prompt_for("b"))["step_id"], step_b)
        self.assertEqual(self.cards_status()["a"]["clarifications_used"], 1)
        self.assertEqual(self.cards_status()["b"]["clarifications_used"], 0)
        self.apply_for("a")
        again = fill(self.prompt_for("a"))
        self.assertEqual(again["type"], "auditor_result")
        record = self.store.step_history("proj-a", again["step_id"])
        self.assertEqual(record["audited_step_id"], executor_step)

    def test_clarifications_exhausted_blocks_by_its_own_card(self):
        self.start_parallel([pcard("a"), pcard("b")])
        self.apply_for("a")
        for _ in range(3):
            self.apply_for("a", verdict="clarification", clarification_question="Вопрос?")
            self.apply_for("a")
        self.apply_for("a", verdict="clarification", clarification_question="Ещё вопрос?")
        mission = self.store.status("proj-a")["mission"]
        # D-7: исчерпание лимита вопросов — blocked всей миссии, а не stop;
        # шаги заморожены открытыми, карточка b свой шаг не теряет.
        self.assertEqual((mission["status"], mission["stop_kind"]), ("blocked", "clarifications_exhausted"))
        self.assertTrue(mission["blocked"])
        open_cards = {entry["card_id"]: entry["stage"] for entry in mission["open_steps"]}
        self.assertEqual(open_cards, {"a": "awaiting_clarification", "b": "awaiting_executor"})
        with self.assertRaises(StateError):
            self.prompt_for("b")
        resumed = self.store.resume("proj-a")
        self.assertEqual(resumed["status"], "active")
        self.assertTrue(self.apply_for("a")["applied"])  # ответ на последний вопрос
        # В параллельном режиме счётчик — число вопросов карточки (3 закрытых + последний).
        self.assertEqual(self.cards_status()["a"]["clarifications_used"], 4)


class TestParallelAnswerIntegrity(ParallelCase):
    def test_repeat_is_duplicate_and_other_answer_is_stale_without_overwrite(self):
        self.start_parallel([pcard("a"), pcard("b")])
        answer = self.answer_for("a")
        self.assertTrue(self.store.apply_result(answer)["applied"])
        before = dump(self.db)
        repeated = self.store.apply_result(answer)
        self.assertEqual((repeated["applied"], repeated["duplicate"]), (False, True))
        self.assertEqual(dump(self.db), before)
        with self.assertRaisesRegex(StateError, "устарел"):
            self.store.apply_result({**answer, "summary": "Другой ответ"})
        self.assertEqual(dump(self.db), before)
        with closing(sqlite3.connect(self.db)) as conn:
            saved = conn.execute("SELECT payload_json FROM answers WHERE step_id = ?",
                                 (answer["step_id"],)).fetchone()[0]
        self.assertEqual(json.loads(saved)["summary"], answer["summary"])

    def test_answer_naming_another_card_or_attempt_is_refused(self):
        self.start_parallel([pcard("a"), pcard("b")])
        self.assert_answer_refused({**self.answer_for("a"), "card_id": "b"}, "текущая карточка")
        self.assert_answer_refused({**self.answer_for("a"), "attempt": 99}, "attempt")

    def test_executor_cannot_resubmit_accepted_sha_of_parallel_card(self):
        self.start_parallel([pcard("a"), pcard("b")])
        self.accept_card("a")
        accepted_sha = self.cards_status()["a"]["accepted_sha"]
        self.assert_answer_refused({**self.answer_for("b"), "sha": accepted_sha}, "уже принятый")

    def test_failed_apply_rolls_back_and_retry_succeeds(self):
        self.start_parallel([pcard("a"), pcard("b")])
        answer = self.answer_for("a")
        before = dump(self.db)
        with mock.patch.object(store_module, "_open_step", side_effect=RuntimeError("сбой записи")):
            with self.assertRaises(RuntimeError):
                self.store.apply_result(answer)
        self.assertEqual(dump(self.db), before)  # ни ответа, ни события, ни перехода
        self.assertTrue(self.store.apply_result(answer)["applied"])

    def test_locked_database_serializes_competing_apply(self):
        self.start_parallel([pcard("a"), pcard("b")])
        answer = self.answer_for("a")
        impatient = Store(self.db, busy_timeout_ms=50)
        with closing(sqlite3.connect(self.db, isolation_level=None)) as other:
            other.execute("BEGIN IMMEDIATE")
            other.execute("SELECT * FROM projects").fetchall()
            with self.assertRaises(ConcurrencyError):
                impatient.apply_result(answer)
        self.assertTrue(impatient.apply_result(answer)["applied"])

    def test_concurrent_answers_to_different_cards_both_apply(self):
        self.start_parallel([pcard("a"), pcard("b")])
        answers = [self.answer_for("a"), self.answer_for("b")]
        outcomes = self.run_concurrently(answers)
        self.assertEqual([kind for kind, _ in outcomes], ["ok", "ok"])
        self.assertTrue(all(result["applied"] for _, result in outcomes))
        with closing(sqlite3.connect(self.db)) as conn:
            rows = conn.execute(
                "SELECT steps.card_index, steps.audited_step_id FROM steps WHERE mission_id = 'mission-a'"
                " AND stage = 'awaiting_auditor' AND status = 'open' ORDER BY card_index").fetchall()
        self.assertEqual({row[1] for row in rows}, {answers[0]["step_id"], answers[1]["step_id"]})
        self.assertEqual(len(self.open_steps()), 2)

    def test_concurrent_identical_answers_apply_exactly_once(self):
        self.start_parallel([pcard("a"), pcard("b")])
        answer = self.answer_for("a")
        outcomes = self.run_concurrently([answer, dict(answer)])
        kinds = sorted(kind for kind, _ in outcomes)
        self.assertEqual(kinds, ["ok", "ok"])
        results = [result for _, result in outcomes]
        self.assertEqual(sorted(result["applied"] for result in results), [False, True])
        self.assertEqual(sorted(result["duplicate"] for result in results), [False, True])
        with closing(sqlite3.connect(self.db)) as conn:
            saved = conn.execute("SELECT COUNT(*) FROM answers WHERE step_id = ?",
                                 (answer["step_id"],)).fetchone()[0]
        self.assertEqual(saved, 1)

    def test_concurrent_competing_answers_apply_exactly_once(self):
        self.start_parallel([pcard("a"), pcard("b")])
        first = self.answer_for("a")
        second = {**first, "summary": "Конкурирующий ответ"}
        outcomes = self.run_concurrently([first, second])
        applied = [result for kind, result in outcomes if kind == "ok"]
        refused = [exc for kind, exc in outcomes if kind == "err"]
        self.assertEqual(len(applied), 1)
        self.assertTrue(applied[0]["applied"])
        self.assertEqual(len(refused), 1)
        self.assertIsInstance(refused[0], StateError)
        self.assertIn("устарел", str(refused[0]))

    def test_pause_blocks_every_parallel_step_and_resume_reopens(self):
        self.start_parallel([pcard("a"), pcard("b")])
        answer_a = self.answer_for("a")
        self.store.pause("proj-a")
        with self.assertRaisesRegex(StateError, "приостановлен"):
            self.prompt_for("a")
        self.assert_refused(lambda: self.store.apply_result(answer_a), "приостановлен")
        self.store.resume("proj-a")
        self.assertTrue(self.store.apply_result(answer_a)["applied"])
        self.assertTrue(self.apply_for("b")["applied"])


class TestParallelSecurity(ParallelCase):
    def test_critical_issue_is_not_bypassed_by_stale_parallel_prompt(self):
        self.start_parallel([pcard("a"), pcard("b")])
        answer_a = self.answer_for("a")
        self.store.apply_result(answer_a)
        self.apply_for("b")
        # Промпт выдан до находки; отклонённый sibling-SHA учтён явно, чтобы гейт
        # именно критичной проблемы, а не unavailable_commits, решил исход.
        stale_b_pass = {**self.answer_for("b"), "unavailable_commits": [answer_a["sha"]]}
        self.assertEqual(stale_b_pass["resolved_security_issues"], [])
        self.apply_for("a", verdict="rework", remarks=[], critical_security_issues=[new_issue("Утечка в коде")])
        self.assertEqual(self.issues(), {"sec-1": "open"})
        self.assert_answer_refused(stale_b_pass, "(sec-1)")
        self.assertEqual(self.issues(), {"sec-1": "open"})  # не потеряна и не закрыта молча
        closed = self.apply_for("b")
        self.assertEqual(closed["closed_security_issues"], ["sec-1"])
        self.assertEqual(self.issues(), {"sec-1": "closed"})
        self.assertFalse(self.cards_status()["a"]["accepted"])  # a всё ещё на своей попытке

    def test_pass_with_critical_feedback_is_refused_and_nothing_saved(self):
        self.start_parallel([pcard("a")])
        self.apply_for("a")
        bad = {**self.answer_for("a"), "tool_feedback": [observation()]}
        self.assert_answer_refused(bad, "critical tool_feedback нельзя объединять с pass")
        self.assertEqual(self.issues(), {})

    def test_wish_feedback_does_not_block_parallel_cards(self):
        self.start_parallel([pcard("a"), pcard("b")])
        answer = {**self.answer_for("a"), "tool_feedback": [observation("wish")]}
        self.assertTrue(self.store.apply_result(answer)["applied"])
        self.assertEqual(len(self.store.list_feedback("proj-a")["items"]), 1)
        self.assertTrue(self.apply_for("b")["applied"])

    def test_critical_in_one_project_does_not_block_another_project(self):
        self.start_parallel([pcard("a")])
        self.apply_for("a")
        self.apply_for("a", verdict="rework", remarks=[], critical_security_issues=[new_issue("Утечка")])
        self.store.create_project("Другой", f"{REPO}-proj-b", "proj-b")
        self.store.new_mission("proj-b", "Цель", BASE, "mission-b")
        self.apply("proj-b")
        self.apply("proj-b")
        self.apply("proj-b")
        self.assertEqual(self.store.apply_result(fill(self.store.next_prompt("proj-b")))["status"], "completed")
        self.assertEqual(self.issues("proj-a"), {"sec-1": "open"})

    def test_critical_feedback_blocks_parallel_final_until_owner_triage(self):
        self.start_parallel([pcard("a"), pcard("b")])
        self.accept_card("b")
        self.apply_for("a")
        rework = {**self.answer_for("a", verdict="rework", remarks=["Доработка"]),
                  "tool_feedback": [observation()]}
        self.store.apply_result(rework)
        self.assertEqual(self.issues(), {"sec-1": "open"})
        self.accept_card("a")  # аудит кода закрывает sec-1 на второй попытке
        self.assertEqual(self.issues(), {"sec-1": "closed"})
        integrated = hashlib.sha1(b"integrated").hexdigest()
        final = self.answer_for_final(integrated)
        self.assert_answer_refused(final, "accept невозможен")
        record = self.store.list_feedback("proj-a")["items"][0]
        self.assertEqual(record["status"], "awaiting_owner")
        self.store.set_issue_type("proj-a", "sec-1", "code", "Сверил с описанием: это код", confirm=True)
        self.store.triage_feedback("proj-a", record["id"], "resolved", "Разобрано", "Влияние проверено")
        self.assertTrue(self.store.apply_result(final)["applied"])

    def answer_for_final(self, integrated_sha):
        prompt = self.store.next_prompt("proj-a")
        return fill(prompt, integrated_sha=integrated_sha,
                    integration_basis="Ветки слиты вручную, конфликтов нет, тесты на интегрированном коммите прошли")

    def test_final_reject_keeps_new_critical_issue_open(self):
        self.start_parallel([pcard("a")])
        self.accept_card("a")
        answer = fill(self.store.next_prompt("proj-a"), decision="reject", remarks=["Интеграция не проверена"],
                      integrated_sha=None, integration_basis="Интеграция не выполнялась",
                      critical_security_issues=[new_issue("Секрет в истории")])
        applied = self.store.apply_result(answer)
        self.assertEqual(applied["status"], "stopped")
        self.assertEqual(self.issues(), {"sec-1": "open"})


class TestParallelFinalIntegration(ParallelCase):
    def finish_two_code_cards(self):
        self.start_parallel([pcard("a"), pcard("b")])
        sha_a = self.answer_for("a")["sha"]
        self.store.apply_result(self.answer_for("a"))
        self.store.apply_result(self.answer_for("a"))
        self.accept_card("b")
        return sha_a

    def test_final_requires_a_distinct_integrated_commit(self):
        sha_a = self.finish_two_code_cards()
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("the program did not assemble the accepted SHAs", prompt)
        self.assert_answer_refused(
            fill(prompt, integrated_sha=sha_a, integration_basis="слияние выполнено"), "отдельной карточки")
        self.assert_answer_refused(
            fill(prompt, integrated_sha=BASE, integration_basis="слияние выполнено"), "базовый SHA")
        self.assert_answer_refused(
            fill(prompt, integrated_sha=hashlib.sha1(b"i").hexdigest(), integration_basis=""),
            "integration_basis")
        integrated = hashlib.sha1(b"integrated").hexdigest()
        applied = self.store.apply_result(fill(
            prompt, integrated_sha=integrated,
            integration_basis="merge веток a и b, конфликтов не было, тесты на интегрированном запуске прошли"))
        self.assertEqual(applied["status"], "completed")
        status = self.store.status("proj-a")
        self.assertEqual(status["mission"]["result_sha"], integrated)
        self.assertEqual(status["mission"]["integration"], "accepted")

    def test_single_code_card_may_reuse_its_sha_when_basis_says_so(self):
        self.start_parallel([pcard("a"), pcard("t", ["a"], code=False)])
        accepted = self.accept_card("a")
        sha_a = self.cards_status()["a"]["accepted_sha"]
        self.accept_card("t")
        applied = self.store.apply_result(fill(
            self.store.next_prompt("proj-a"), integrated_sha=sha_a,
            integration_basis="Кодовая карточка одна: интеграция слиянием не требуется, "
                              "коммит проверен целиком, принятый текст t приложен к результату"))
        self.assertEqual(applied["status"], "completed")

    def test_text_only_final_requires_null_integrated_sha(self):
        self.start_parallel([pcard("x", code=False), pcard("y", ["x"], code=False)])
        self.accept_card("x")
        self.accept_card("y")
        prompt = self.store.next_prompt("proj-a")
        self.assert_answer_refused(
            fill(prompt, integrated_sha=hashlib.sha1(b"i").hexdigest(), integration_basis="тексты объединены"),
            "укажите null")
        applied = self.store.apply_result(fill(
            prompt, integrated_sha=None,
            integration_basis="Тексты x и y объединены в итоговый документ, сверены построчно"))
        self.assertEqual(applied["status"], "completed")


class TestParallelLabelsAndStatus(ParallelCase):
    def test_session_labels_bind_to_each_parallel_step(self):
        self.start_parallel([pcard("a"), pcard("b")])
        steps = {step["card_id"]: step["step_id"] for step in self.open_steps()}
        with self.assertRaisesRegex(StateError, "несколько открытых шагов"):
            self.store.set_session_label("proj-a", "executor", label="ORC-EXE-01")
        self.store.set_session_label("proj-a", "executor", label="ORC-A-01", step_id=steps["a"])
        self.store.set_session_label("proj-a", "executor", label="ORC-B-01", step_id=steps["b"])
        self.assertIn("Session label: ORC-A-01", self.prompt_for("a"))
        self.assertNotIn("ORC-B-01", self.prompt_for("a"))
        self.assertIn("Session label: ORC-B-01", self.prompt_for("b"))
        labels = self.store.session_labels("proj-a")["session_labels"]
        self.assertEqual({item["card_id"]: item["label"] for item in labels},
                         {"a": "ORC-A-01", "b": "ORC-B-01"})
        # Ответы с метками в JSON не участвуют: тот же ответ принимается как раньше.
        self.assertTrue(self.apply_for("a")["applied"])
        self.assertTrue(self.apply_for("b")["applied"])

    def test_status_reports_per_card_progress_and_dependencies(self):
        self.start_parallel([pcard("a"), pcard("b", ["a"])])
        statuses = self.cards_status()
        self.assertEqual((statuses["a"]["status"], statuses["b"]["status"]), ("in_progress", "blocked"))
        self.assertEqual(statuses["b"]["depends_on"], ["a"])
        self.accept_card("a")
        # Зависимости выполнены — и executor-шаг b открыт в том же переходе.
        self.assertEqual(self.cards_status()["b"]["status"], "in_progress")
        entries = {step["card_id"]: step for step in self.open_steps()}
        self.assertEqual(entries["b"]["role"], "executor")


class TestParallelCli(ParallelCase):
    def test_cli_parallel_mission_and_prompt_selection(self):
        db = self.db
        for args in (("init",), ("project-create", "--name", "Проект", "--repo", REPO, "--id", "proj-a"),
                     ("new-mission", "--project", "proj-a", "--goal", "Цель", "--base-sha", BASE, "--parallel")):
            result = run_cli(db, *args)
            self.assertEqual((result.returncode, result.stderr), (0, ""), args)
        store = Store(db)
        store.apply_result(fill(store.next_prompt("proj-a"), cards=[pcard("a"), pcard("b")]))
        status = json.loads(run_cli(db, "status", "--project", "proj-a").stdout)
        self.assertEqual(status["mission"]["execution_mode"], "parallel")
        self.assertEqual(len(status["mission"]["open_steps"]), 2)

        refused = run_cli(db, "prompt", "--project", "proj-a")
        self.assertEqual(refused.returncode, 2)
        self.assertIn("--card", refused.stderr)
        by_card = run_cli(db, "prompt", "--project", "proj-a", "--card", "b")
        self.assertEqual((by_card.returncode, by_card.stderr), (0, ""))
        self.assertIn("Card: b", by_card.stdout)
        step_a = next(s["step_id"] for s in status["mission"]["open_steps"] if s["card_id"] == "a")
        by_step = run_cli(db, "prompt", "--project", "proj-a", "--step", step_a)
        self.assertIn(f"Step (step_id): {step_a}", by_step.stdout)


class TestParallelMigration(TempDirTestCase):
    def load(self, sql, name):
        path = self.dir / f"{name}.db"
        with closing(sqlite3.connect(path)) as conn:
            conn.executescript(sql)
        return path

    def test_030_and_031_migrate_sequential_then_parallel_works(self):
        for name, sql in (("v030", SAME_SCHEMA_SQL), ("v031", EXPLAINED_SQL)):
            with self.subTest(database=name):
                db = self.load(sql, name)
                before = dump(db)
                self.assertEqual(database.inspect(db), database.PREVIOUS3)
                with self.assertRaisesRegex(DatabaseFileError, "migrate"):
                    Store(db).list_projects()
                report = database.migrate(db)
                self.assertTrue(report["migrated"])
                self.assertEqual(dump(report["backup"]), before)
                self.assertEqual(database.inspect(db), database.CURRENT)
                with closing(sqlite3.connect(db)) as conn:
                    modes = {row[0] for row in conn.execute("SELECT execution_mode FROM missions")}
                    index = conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'"
                                         " AND name = 'one_open_step'").fetchone()
                self.assertEqual(modes, {"sequential"})
                self.assertIsNone(index)
                store = Store(db)
                store.create_project("Новый", f"{REPO}-parallel-{name}", f"parallel-{name}")
                store.new_mission(f"parallel-{name}", "Цель", BASE, f"m-{name}", parallel=True)
                store.apply_result(fill(store.next_prompt(f"parallel-{name}"),
                                        cards=[pcard("a"), pcard("b")]))
                self.assertEqual(len(store.status(f"parallel-{name}")["mission"]["open_steps"]), 2)

    def test_active_sequential_mission_from_031_continues_after_migration(self):
        db = self.load(EXPLAINED_SQL, "active031")
        database.migrate(db)
        accepted = Store(db).apply_result({
            "type": "final_acceptance", "project_id": "explained", "mission_id": "explained-1",
            "step_id": "step-6-aae4547051a74dbb", "decision": "accept",
            "card_reviews": [{"card_id": "report", "result": "confirmed", "basis": "Сверен с кодом"}],
            "remarks": [], "critical_security_issues": []})
        self.assertEqual((accepted["applied"], accepted["status"]), (True, "completed"))

    def test_legacy_and_021_migrations_keep_sequential_default(self):
        for name, sql in (("v010", LEGACY_SQL), ("v021", PREVIOUS_SQL)):
            with self.subTest(database=name):
                db = self.load(sql, name)
                report = database.migrate(db)
                self.assertTrue(report["migrated"])
                with closing(sqlite3.connect(db)) as conn:
                    modes = {row[0] for row in conn.execute("SELECT execution_mode FROM missions")}
                self.assertEqual(modes, {"sequential"})
        db = self.load(LEGACY_SQL, "stopped010")
        report = database.migrate(db)
        self.assertEqual(report["stopped_missions"], ["m-active"])
        mission = Store(db).status("legacy-active")["mission"]
        self.assertEqual((mission["status"], mission["stop_kind"]), ("stopped", "migrated"))



class TestAuditorFixIntegratedRejectedSha(ParallelCase):
    def test_rejected_sha_cannot_be_final_integrated_sha(self):
        self.start_parallel([pcard("bad"), pcard("a")])
        rejected_sha = hashlib.sha1(b"rejected-card-bad").hexdigest()
        self.apply_for("bad", sha=rejected_sha)
        self.apply_for("bad", verdict="rework", remarks=["Не работает"])
        self.apply_for("bad")  # вторая попытка — новый SHA от fill
        self.apply_for("bad", unavailable_commits=[rejected_sha])
        self.accept_card("a")
        self.assertEqual(self.stage(), "awaiting_final_acceptance")
        prompt = self.store.next_prompt("proj-a")
        basis = "Ветки слиты вручную, конфликтов нет, тесты на интегрированном коммите прошли"
        bad_final = fill(prompt, integrated_sha=rejected_sha, integration_basis=basis)
        # assert_answer_refused сам сверяет дамп базы до/после: отказ ничего не меняет.
        self.assert_answer_refused(bad_final, rejected_sha)
        self.assertEqual(self.stage(), "awaiting_final_acceptance")
        self.assertEqual(self.store.status("proj-a")["mission"]["status"], "active")
        integrated = hashlib.sha1(b"integrated-after-rejected").hexdigest()
        applied = self.store.apply_result(fill(prompt, integrated_sha=integrated, integration_basis=basis))
        self.assertEqual(applied["status"], "completed")
        self.assertEqual(self.store.status("proj-a")["mission"]["result_sha"], integrated)


class TestAuditorFixParallelAuditors(ParallelCase):
    def test_second_auditor_reconfirms_issue_shown_in_its_prompt(self):
        self.start_parallel([pcard("a"), pcard("b"), pcard("d")])
        self.apply_for("a")
        self.apply_for("a", verdict="rework", remarks=[], critical_security_issues=[new_issue("Утечка в коде")])
        self.assertEqual(self.issues(), {"sec-1": "open"})
        # Аудиторский шаг b открывается, когда проблема уже открыта: она в его промпте.
        self.apply_for("b")
        answer_b = self.answer_for("b")
        self.assertEqual([item["id"] for item in answer_b["resolved_security_issues"]], ["sec-1"])
        answer_b = {**answer_b, "resolved_security_issues": [
            {**item, "basis": "Второй аудитор: проверил результат лично"}
            for item in answer_b["resolved_security_issues"]]}
        self.apply_for("a")  # вторая попытка a
        answer_a = self.answer_for("a")
        answer_a = {**answer_a, "resolved_security_issues": [
            {**item, "basis": "Первый аудитор: проверил результат лично"}
            for item in answer_a["resolved_security_issues"]]}
        closed = self.store.apply_result(answer_a)
        self.assertEqual(closed["closed_security_issues"], ["sec-1"])

        def closure_row():
            with closing(sqlite3.connect(self.db)) as conn:
                return conn.execute("SELECT closed_step_id, closed_basis, closed_at FROM security_issues"
                                    " WHERE project_id = 'proj-a' AND number = 1").fetchone()
        before = closure_row()
        self.assertEqual(before[0], answer_a["step_id"])
        # Второй аудитор подтверждает ту же уже закрытую проблему: ответ применяется,
        # но запись о первом закрытии не перезаписывается.
        applied_b = self.store.apply_result(answer_b)
        self.assertTrue(applied_b["applied"])
        self.assertTrue(self.cards_status()["b"]["accepted"])
        self.assertEqual(self.issues(), {"sec-1": "closed"})
        self.assertEqual(closure_row(), before)

    def test_arbitrary_already_closed_issue_cannot_be_reconfirmed(self):
        self.start_parallel([pcard("a"), pcard("d")])
        self.apply_for("a")
        self.apply_for("a", verdict="rework", remarks=[], critical_security_issues=[new_issue("Утечка")])
        self.apply_for("a")
        self.apply_for("a")  # pass закрывает sec-1; аудиторский шаг d ещё не открыт
        self.assertEqual(self.issues(), {"sec-1": "closed"})
        self.apply_for("d")
        answer_d = self.answer_for("d")
        self.assertEqual(answer_d["resolved_security_issues"], [])
        forged = {**answer_d, "resolved_security_issues": [{"id": "sec-1", "basis": "Подтверждаю задним числом"}]}
        self.assert_answer_refused(forged, "sec-1")
        self.assertTrue(self.store.apply_result(answer_d)["applied"])


class TestAuditorFixStaleUnavailable(ParallelCase):
    def test_sibling_rejection_after_prompt_requires_explicit_accounting(self):
        self.start_parallel([pcard("a"), pcard("b")])
        executor_a = self.answer_for("a")
        self.store.apply_result(executor_a)
        self.apply_for("b")
        stale_b = self.answer_for("b")  # промпт выдан до отклонения a
        self.apply_for("a", verdict="rework", remarks=["Не работает"])
        # Отказ оставляет базу без изменений (проверяет assert_answer_refused),
        # шаг b открыт, его замечания не потеряны: повтор после обновления prompt безопасен.
        self.assert_answer_refused(stale_b, executor_a["sha"])
        self.assertIn("b", {step["card_id"] for step in self.open_steps()})
        refreshed = self.answer_for("b")  # обновлённый промпт уже знает отклонённый SHA
        incomplete = {**refreshed, "compared_commits": [], "unavailable_commits": []}
        self.assert_answer_refused(incomplete, executor_a["sha"])
        accounted = {**refreshed, "unavailable_commits": [executor_a["sha"]]}
        self.assertTrue(self.store.apply_result(accounted)["applied"])


class TestAuditorFixSameShaPending(ParallelCase):
    def test_pending_sha_of_another_card_cannot_be_reused(self):
        self.start_parallel([pcard("a"), pcard("b")])
        answer_a = self.answer_for("a")
        self.store.apply_result(answer_a)
        self.assert_answer_refused({**self.answer_for("b"), "sha": answer_a["sha"]}, answer_a["sha"])
        self.assertTrue(self.apply_for("b")["applied"])


class TestAuditorFixDeepDag(ParallelCase):
    def chain(self, size, cycle=False):
        cards = [pcard(f"c{number}", [f"c{number - 1}"] if number else []) for number in range(size)]
        if cycle:
            cards[0]["depends_on"] = [f"c{size - 1}"]
        return cards

    def test_deep_chain_and_cycle_do_not_raise_recursion_error(self):
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a", parallel=True)
        size = 1500
        old_limit = sys.getrecursionlimit()
        sys.setrecursionlimit(500)
        try:
            self.assert_answer_refused(
                fill(self.store.next_prompt("proj-a"), cards=self.chain(size, cycle=True)), "цикл")
            applied = self.apply(cards=self.chain(size))
        finally:
            sys.setrecursionlimit(old_limit)
        self.assertEqual(len(applied["open_steps"]), 1)
        self.assertEqual(applied["open_steps"][0]["card_id"], "c0")


class TestAuditorFixVisibility(ParallelCase):
    def test_transitive_dependencies_shown_independent_explanations_not_shown(self):
        marker = "Маркер-объяснение независимой карточки X"
        # Текстовая цепочка: прямые и транзитивные зависимости видны целиком,
        # ровно те тексты, которые программа считает увиденными участником.
        self.start_parallel([pcard("a", code=False), pcard("b", ["a"], code=False),
                             pcard("c", ["b"], code=False), pcard("x", code=False)])
        self.apply_for("x", result_text=marker)
        self.apply_for("x")
        self.apply_for("a", result_text="Текст-результат-A-маркер")
        self.apply_for("a")
        self.apply_for("b", result_text="Текст-результат-B-маркер")
        self.apply_for("b")
        executor_prompt = self.prompt_for("c")
        self.assertIn("Текст-результат-A-маркер", executor_prompt)
        self.assertIn("Текст-результат-B-маркер", executor_prompt)
        self.assertNotIn(marker, executor_prompt)
        self.apply_for("c")
        auditor_prompt = self.prompt_for("c")
        self.assertIn("Текст-результат-A-маркер", auditor_prompt)
        self.assertIn("Текст-результат-B-маркер", auditor_prompt)
        self.assertNotIn(marker, auditor_prompt)  # объяснение исполнителя независимой карточки не показывается
        self.assertNotIn("Описание x", auditor_prompt)
        # Кодовая цепочка: обе зависимости предъявлены по SHA (предки результата).
        self.start_parallel([pcard("a"), pcard("b", ["a"]), pcard("c", ["b"])],
                            project="proj-b", mission="mission-b")
        self.accept_card("a", "proj-b")
        self.accept_card("b", "proj-b")
        statuses = self.cards_status("proj-b")
        code_prompt = self.prompt_for("c", "proj-b")
        self.assertIn(statuses["a"]["accepted_sha"], code_prompt)
        self.assertIn(statuses["b"]["accepted_sha"], code_prompt)


class TestAuditorFixSeparateProcesses(ParallelCase):
    def race_processes(self, answers):
        """Ответы применяются отдельными процессами CLI, отпущенными одновременно."""
        commands = []
        for number, answer in enumerate(answers):
            path = self.dir / f"race{number}.json"
            path.write_text(json.dumps(answer), encoding="utf-8")
            commands.append(("apply", "--file", path))
        with closing(sqlite3.connect(self.db, isolation_level=None)) as holder:
            holder.execute("BEGIN IMMEDIATE")  # все процессы ждут одну блокировку
            running = [start_cli(self.db, *command) for command in commands]
            time.sleep(1.5)
        return [finish(process) for process in running]

    def test_answers_for_different_cards_from_separate_processes_both_apply(self):
        self.start_parallel([pcard("a"), pcard("b")])
        results = self.race_processes([self.answer_for("a"), self.answer_for("b")])
        self.assertEqual(sorted(result.returncode for result in results), [0, 0],
                         [result.stderr for result in results])
        self.assertTrue(all(json.loads(result.stdout)["applied"] for result in results))
        self.assertEqual({step["card_id"] for step in self.open_steps()}, {"a", "b"})
        self.assertEqual({step["stage"] for step in self.open_steps()}, {"awaiting_auditor"})

    def test_identical_answer_from_separate_processes_applies_once(self):
        self.start_parallel([pcard("a")])
        answer = self.answer_for("a")
        results = self.race_processes([answer, dict(answer)])
        self.assertEqual(sorted(result.returncode for result in results), [0, 0],
                         [result.stderr for result in results])
        payloads = [json.loads(result.stdout) for result in results]
        self.assertEqual(sorted(payload["applied"] for payload in payloads), [False, True])
        self.assertEqual(sorted(payload["duplicate"] for payload in payloads), [False, True])
        with closing(sqlite3.connect(self.db)) as conn:
            saved = conn.execute("SELECT COUNT(*) FROM answers WHERE step_id = ?",
                                 (answer["step_id"],)).fetchone()[0]
        self.assertEqual(saved, 1)

    def test_competing_answers_from_separate_processes_apply_once(self):
        self.start_parallel([pcard("a")])
        first = self.answer_for("a")
        second = {**first, "summary": "Конкурирующий ответ"}
        results = self.race_processes([first, second])
        self.assertEqual(sorted(result.returncode for result in results), [0, 2],
                         [result.stderr for result in results])
        refused = next(result for result in results if result.returncode == 2)
        self.assertIn("устарел", refused.stderr)
        winner = json.loads(next(result.stdout for result in results if result.returncode == 0))
        self.assertTrue(winner["applied"])
        with closing(sqlite3.connect(self.db)) as conn:
            saved = json.loads(conn.execute("SELECT payload_json FROM answers WHERE step_id = ?",
                                            (first["step_id"],)).fetchone()[0])
        self.assertIn(saved["summary"], {first["summary"], second["summary"]})


class TestAuditorFixWordingR1(ParallelCase):
    """R-1: формулировки не приписывают программе знание о том, что аудитор видел."""

    def test_out_of_window_refusal_describes_approximation_and_safe_retry(self):
        self.start_parallel([pcard("a"), pcard("d")])
        self.apply_for("a")
        self.apply_for("a", verdict="rework", remarks=[], critical_security_issues=[new_issue("Утечка")])
        self.apply_for("a")
        self.apply_for("a")  # sec-1 закрыта; аудиторский шаг d открывается позже, вне окна
        self.apply_for("d")
        forged = {**self.answer_for("d"), "resolved_security_issues": [{"id": "sec-1", "basis": "Подтверждаю"}]}
        before = dump(self.db)
        with self.assertRaises(ValidationError) as caught:
            self.store.apply_result(forged)
        self.assertEqual(dump(self.db), before)  # отказ ничего не сохраняет
        message = str(caught.exception)
        self.assertIn("sec-1", message)
        self.assertIn("не знает, какая проблема была фактически", message)
        self.assertIn("приближённо определяет это по времени", message)
        self.assertIn("не по журналу выдачи или чтения промпта", message)
        self.assertIn("Получите актуальный prompt этого же шага заново", message)
        self.assertIn("проверьте ответ по нему", message)
        self.assertIn("замечания не потеряны", message)
        self.assertNotIn("выданном промпте", message)
        self.assertNotIn("показали открытой", message)

    def test_stale_unavailable_refusal_describes_snapshot_and_safe_retry(self):
        self.start_parallel([pcard("a"), pcard("b")])
        executor_a = self.answer_for("a")
        self.store.apply_result(executor_a)
        self.apply_for("b")
        stale_b = self.answer_for("b")  # промпт выдан до отклонения a
        self.apply_for("a", verdict="rework", remarks=["Не работает"])
        with self.assertRaises(ValidationError) as caught:
            self.store.apply_result(stale_b)
        message = str(caught.exception)
        self.assertIn(executor_a["sha"], message)
        self.assertIn("а не журнал выдачи промпта", message)
        self.assertIn("замечания не потеряны", message)
        self.assertIn("Получите актуальный prompt этого же шага заново", message)
        self.assertNotIn("В выданном промпте", message)

    def test_readme_describes_window_as_approximation(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("не знает, какая проблема была фактически показана или прочитана аудитором", text)
        self.assertIn("приближённо определяет", text)
        self.assertIn("окну времени создания шага и закрытия проблемы", text)
        self.assertIn("актуальный промпт этого же шага заново", text)
        self.assertNotIn("«Показанной»", text)
        self.assertNotIn("была открыта в промпте этого шага", text)

if __name__ == "__main__":
    unittest.main()
