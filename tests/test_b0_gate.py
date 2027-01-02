"""card-8: гейт-репетиция B0 до первого Executor-промпта.

Критерий карточки: гейт B0 блокирует выдачу первого Executor-промпта до
успешной репетиции. Требования владельца поверх описания:

1. Правило — по README.md: репетиция нужна обычной миссии proposal v2 с
   критериями, bootstrap-миссия от неё свободна (в том числе с критериями;
   store.py поправит card-12, гейт ядра bootstrap освобождает уже здесь).
2. Правило запрета живёт в одном месте (``process.require_rehearsal_state``):
   гейт ядра для первого результата и проверка командной оболочки зовут его,
   а не повторяют условие.
3. Ветка обратной связи целиком и без владельца (D-023/D-024): после чистой
   репетиции Executor присылает scope_request, Reviewer отвечает revise_card,
   второй scope_request закрывает ревизия, где шире стал только
   ``allowed_paths``, и результат с новым файлом принят; вторая ревизия,
   меняющая что-то кроме ``allowed_paths``, отклоняется (бюджеты card-5).
"""

from __future__ import annotations

import json
import sqlite3
import unittest
from contextlib import closing
from unittest import mock

from arena_orchestrator import cli, process
from arena_orchestrator.errors import ValidationError
from arena_orchestrator.process import StartRefused
from support import BASE, REPO, StoreTestCase, card, fill, run_cli, template_of
from test_proposal_v2 import mission_criteria, v2_card

PATH_A = "arena_orchestrator/answers.py"
PATH_B = "arena_orchestrator/prompts.py"
PATH_C = "arena_orchestrator/store.py"
COMMANDS = ["python -m unittest tests.test_b0_gate"]


def bootstrap_plan():
    """План планировочной миссии: фазы с гейтами и первая рабочая миссия."""
    return {"invariants": ["Программа не меняет файлы в планировочной миссии"],
            "variants": ["Один проект — одна активная миссия"],
            "phases": [{"name": "Фаза 1", "gates": ["Целевые тесты зелёные"]}],
            "first_mission": {"goal": "Первая рабочая миссия проекта",
                              "cards": [card("first-1")]}}


def ready_results(*card_ids):
    return [{"card_id": card_id, "status": "ready-now",
             "detail": "oracle запущен на base_sha и зелён; пробная правка "
                       "в allowed_paths зелена"} for card_id in card_ids]


class B0GateCase(StoreTestCase):
    """Обычная v2-миссия с одной карточкой и ходы репетиции/промпта/ответов."""

    def start_ordinary(self, project="proj-a"):
        mission = f"mission-{project}"
        card_obj = v2_card("card-1", covers=("c1",), commands=list(COMMANDS),
                           allowed_paths=[PATH_A])
        self.store.create_project("Проект", f"{REPO}-{project}", project)
        self.store.new_mission(project, "Добавить приветствие", BASE, mission)
        applied = self.store.apply_result(fill(
            self.store.next_prompt(project), cards=[card_obj],
            criteria=mission_criteria()[:1]))
        self.assertTrue(applied["applied"])
        self.assertEqual(self.stage(project), "awaiting_executor")
        return card_obj

    def start_bootstrap(self, project):
        """Bootstrap-миссия с критериями последнего плана (тупиковой случай)."""
        mission = f"mission-{project}"
        text_card = {**v2_card("card-1", covers=("c1",), commands=list(COMMANDS)),
                     "code_change": False}
        self.store.create_project("Проект", f"{REPO}-{project}", project)
        self.store.new_mission(project, "Черновые документы", BASE, mission,
                               bootstrap=True)
        applied = self.store.apply_result(fill(
            self.store.next_prompt(project), cards=[text_card],
            criteria=mission_criteria()[:1], plan=bootstrap_plan()))
        self.assertTrue(applied["applied"])
        return mission

    def rehearse(self, results, *, project="proj-a", mission=None):
        payload = {"type": "rehearsal_result", "project_id": project,
                   "mission_id": mission or f"mission-{project}",
                   "base_sha": BASE, "results": results}
        return run_cli(self.db, "apply", "--json",
                       json.dumps(payload, ensure_ascii=False))

    def rehearse_ready(self, *card_ids, project="proj-a"):
        done = self.rehearse(ready_results(*(card_ids or ("card-1",))), project=project)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done

    def repropose(self, cards, project="proj-a"):
        template = template_of(self.store.next_prompt(project))
        payload = {key: template[key] for key in
                   ("project_id", "mission_id", "step_id")}
        payload.update(type="mission_proposal", goal="Тот же план, новая версия",
                       cards=cards, criteria=mission_criteria()[:1])
        applied = self.store.apply_result(payload)
        self.assertTrue(applied["applied"])
        return applied

    def executor_answer(self, project="proj-a", *, files=None):
        return fill(self.store.next_prompt(project),
                    files_changed=list(files or [PATH_A]))

    def events(self, event_type, mission="mission-proj-a"):
        with closing(sqlite3.connect(self.db)) as conn:
            rows = conn.execute(
                "SELECT COUNT(*) FROM events WHERE mission_id = ? AND event_type = ?",
                (mission, event_type)).fetchone()
        return rows[0]

    def executor_feedback(self, requested_paths, *, project="proj-a"):
        """Блокирующий scope_request исполнителя: открывает шаг Reviewer той же попытки."""
        filled = fill(self.store.next_prompt(project))
        payload = {
            "type": "executor_feedback",
            "project_id": filled["project_id"], "mission_id": filled["mission_id"],
            "step_id": filled["step_id"], "card_id": filled["card_id"],
            "attempt": filled["attempt"], "kind": "scope_request",
            "message": "Для правки нужен файл вне текущего scope карточки",
            "blocking": True, "requested_paths": list(requested_paths),
            "finding_ids": [],
        }
        applied = self.store.apply_result(payload)
        self.assertTrue(applied["applied"])
        return self.store.next_prompt(project)

    def revise_payload(self, revised, project="proj-a"):
        template = template_of(self.store.next_prompt(project))
        return {**template, "resolution": "revise_card",
                "answer": "Карточка пересмотрена", "card": revised}

    def revise(self, revised, project="proj-a"):
        return self.store.apply_result(self.revise_payload(revised, project))


class B0PromptGateTests(B0GateCase):
    """Критерий 1: первый промпт Executor — только после чистой репетиции."""

    def test_missing_rehearsal_blocks_first_prompt_and_result(self):
        self.start_ordinary()

        for command in (("prompt", "--project", "proj-a"),
                        ("handoff", "--project", "proj-a")):
            with self.subTest(command=command[0]):
                refused = run_cli(self.db, *command)
                self.assertEqual(refused.returncode, 2, refused.stdout)
                self.assertIn("Репетиция B0 не записана", refused.stderr)

        # Показ промпта объясняет запрет, но выдачей не считается.
        shown = self.store.next_prompt("proj-a")
        self.assertIn("START BLOCKED", shown)
        self.assertIn("Репетиция B0 не записана", shown)

        # Гейт ядра так же держит первый результат — без карантина и траты попытки.
        answer = self.executor_answer()
        with self.assertRaises(StartRefused):
            self.store.validate_result(answer)
        with self.assertRaises(StartRefused):
            self.store.apply_result(answer)
        self.assertEqual(self.events("prompt_issued"), 0)
        self.assertEqual(self.events("invalid_answer_detected"), 0)
        self.assertEqual(template_of(self.store.next_prompt("proj-a"))["attempt"], 1)

        self.rehearse_ready("card-1")
        prompt = run_cli(self.db, "prompt", "--project", "proj-a")
        self.assertEqual(prompt.returncode, 0, prompt.stderr)
        self.assertIn("card-1", prompt.stdout)
        self.assertEqual(self.events("prompt_issued"), 1)

    def test_blocked_rehearsal_blocks_first_prompt_until_clean_record(self):
        self.start_ordinary()
        recorded = self.rehearse(
            [{"card_id": "card-1", "status": "blocked", "ran": True,
              "detail": "oracle красный после пробной правки в allowed_paths"}])
        self.assertEqual(recorded.returncode, 0, recorded.stderr)
        self.assertEqual(json.loads(recorded.stdout)["blocked"], ["card-1"])

        prompt = run_cli(self.db, "prompt", "--project", "proj-a")
        self.assertEqual(prompt.returncode, 2)
        self.assertIn("запрещает старт", prompt.stderr)
        self.assertIn("card-1", prompt.stderr)
        with self.assertRaises(StartRefused):
            self.store.apply_result(self.executor_answer())

        self.rehearse_ready("card-1")
        prompt = run_cli(self.db, "prompt", "--project", "proj-a")
        self.assertEqual(prompt.returncode, 0, prompt.stderr)

    def test_stale_rehearsal_after_reproposal_blocks_first_prompt(self):
        self.start_ordinary()
        self.rehearse_ready("card-1")
        self.repropose([v2_card("card-x", covers=("c1",), commands=list(COMMANDS),
                                allowed_paths=[PATH_A])])

        prompt = run_cli(self.db, "prompt", "--project", "proj-a")
        self.assertEqual(prompt.returncode, 2)
        self.assertIn("недействительна", prompt.stderr)
        with self.assertRaisesRegex(StartRefused, "недействительна"):
            self.store.apply_result(self.executor_answer())

        self.rehearse_ready("card-x")
        prompt = run_cli(self.db, "prompt", "--project", "proj-a")
        self.assertEqual(prompt.returncode, 0, prompt.stderr)
        self.assertIn("card-x", prompt.stdout)


class B0RulePlacementTests(B0GateCase):
    """Требования 1–2: bootstrap свободна; правило — одно, оболочка его зовёт."""

    @staticmethod
    def gate_view(rehearsal=None, *, bootstrap=False, executor_prompts=0):
        state = {"required": True, "clear": False, "stale": False, "blocked": []}
        state.update(rehearsal or {})
        return {"mission": {"bootstrap": bootstrap}, "rehearsal": state,
                "cards": [], "executor_prompts": executor_prompts,
                "executor_results": []}

    def test_process_gate_matrix_bootstrap_started_clear(self):
        # Обычная миссия без репетиции: отказ с именем карточки.
        with self.assertRaisesRegex(StartRefused, "карточки card-1"):
            process.require_rehearsal_for_start(self.gate_view(), "card-1")
        # Bootstrap-миссия репетицию не требует — даже при required и blocked.
        process.require_rehearsal_for_start(
            self.gate_view({"blocked": ["card-9"]}, bootstrap=True), "card-1")
        # Репетиция не требуется, когда она не обязательна, уже чиста или старт был.
        process.require_rehearsal_for_start(
            self.gate_view({"required": False}), "card-1")
        process.require_rehearsal_for_start(
            self.gate_view({"clear": True}), "card-1")
        process.require_rehearsal_for_start(
            self.gate_view(executor_prompts=1), "card-1")

    def test_bootstrap_mission_with_criteria_needs_no_rehearsal(self):
        # Ядро: первый результат bootstrap-миссии принят без репетиции и без
        # выданного промпта (раньше здесь был тупик: гейт требовал запись,
        # которую оболочка bootstrap-миссии писать отказывалась).
        self.start_bootstrap("proj-a")
        applied = self.store.apply_result(fill(self.store.next_prompt("proj-a")))
        self.assertTrue(applied["applied"])
        self.assertEqual(self.events("rehearsal_result", "mission-proj-a"), 0)

        # Оболочка: первый промпт bootstrap-миссии выдан без репетиции.
        self.start_bootstrap("proj-b")
        prompt = run_cli(self.db, "prompt", "--project", "proj-b")
        self.assertEqual(prompt.returncode, 0, prompt.stderr)
        self.assertIn("card-1", prompt.stdout)
        self.assertEqual(self.events("rehearsal_result", "mission-proj-b"), 0)

    def test_bootstrap_prompt_has_no_start_blocked_while_ordinary_has(self):
        # Требование 5: промпт bootstrap-миссии с критериями не содержит
        # «START BLOCKED» (текст запрещал бы выдачу, которую код разрешает);
        # обычная миссия без репетиции этот блок содержит.
        self.start_bootstrap("proj-a")
        self.assertNotIn("START BLOCKED", self.store.next_prompt("proj-a"))
        self.start_ordinary("proj-b")
        self.assertIn("START BLOCKED", self.store.next_prompt("proj-b"))

    def test_cli_and_core_refuse_first_result_with_the_same_text(self):
        self.start_ordinary()
        answer = self.executor_answer()
        with self.assertRaises(StartRefused) as core:
            self.store.apply_result(answer)

        refused = run_cli(self.db, "apply", "--json",
                          json.dumps(answer, ensure_ascii=False))
        self.assertEqual(refused.returncode, 2, refused.stdout)
        # Тот же текст правила, что у гейта ядра; оболочка лишь добавляет подсказку.
        self.assertIn(str(core.exception), refused.stderr)
        self.assertIn("Запишите результат ответом rehearsal_result", refused.stderr)
        self.assertEqual(self.events("invalid_answer_detected"), 0)
        self.assertEqual(self.stage(), "awaiting_executor")

        self.rehearse_ready("card-1")
        applied = run_cli(self.db, "apply", "--json",
                          json.dumps(answer, ensure_ascii=False))
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertTrue(json.loads(applied.stdout)["applied"])

    def test_issued_prompt_releases_gate_in_cli_and_core(self):
        self.start_ordinary()
        self.store.issue_prompt("proj-a")  # выдан прежним путём, репетиции нет

        answer = self.executor_answer()
        self.assertTrue(self.store.validate_result(answer)["valid"])
        refused = run_cli(self.db, "apply", "--json",
                          json.dumps(answer, ensure_ascii=False))
        self.assertEqual(refused.returncode, 0, refused.stderr)
        self.assertTrue(json.loads(refused.stdout)["applied"])

    def test_feedback_trace_releases_gate_like_core(self):
        # След исполнения по журналу (feedback до выданного промпта) означает
        # старт одинаково в ядре и в оболочке: миссия не застревает.
        card_obj = self.start_ordinary()
        self.executor_feedback([PATH_B])
        widened = {**card_obj, "allowed_paths": [PATH_A, PATH_B]}
        self.assertEqual(process.classify_revision(card_obj, widened), "scope")
        self.assertTrue(self.revise(widened)["applied"])

        answer = self.executor_answer(files=[PATH_B])
        refused = run_cli(self.db, "apply", "--json",
                          json.dumps(answer, ensure_ascii=False))
        self.assertEqual(refused.returncode, 0, refused.stderr)
        self.assertTrue(json.loads(refused.stdout)["applied"])


class B0FeedbackBranchTests(B0GateCase):
    """Требование 3: ветка обратной связи после репетиции, целиком без владельца."""

    def reach_second_scope_request(self):
        """Чистая репетиция -> scope_request -> первая ревизия тратит spec (1/1)."""
        card_obj = self.start_ordinary()

        prompt = run_cli(self.db, "prompt", "--project", "proj-a")
        self.assertEqual(prompt.returncode, 2, prompt.stdout)  # гейт до репетиции
        self.rehearse_ready("card-1")
        prompt = run_cli(self.db, "prompt", "--project", "proj-a")
        self.assertEqual(prompt.returncode, 0, prompt.stderr)

        self.executor_feedback([PATH_B])
        # Первая ревизия: scope расширен до запрошенного пути, но заодно изменено
        # описание — это spec-ревизия, spec-бюджет потрачен (card-5: макс. 1).
        revised = {**card_obj, "allowed_paths": [PATH_A, PATH_B],
                   "description": card_obj["description"] + " Уточнение: вывод одной строкой."}
        self.assertEqual(process.classify_revision(card_obj, revised), "spec")
        self.assertTrue(self.revise(revised)["applied"])

        reviewer_prompt = self.executor_feedback([PATH_C])
        self.assertIn("spec revisions: 1/1", reviewer_prompt)
        self.assertIn("scope revisions: 0/2", reviewer_prompt)
        return revised

    def test_second_scope_request_closed_by_scope_only_revision(self):
        current = self.reach_second_scope_request()

        # Вторая ревизия шире только по allowed_paths: scope, spec не тратит.
        widened = {**current, "allowed_paths": [PATH_A, PATH_B, PATH_C]}
        self.assertEqual(process.classify_revision(current, widened), "scope")
        self.assertTrue(self.revise(widened)["applied"])

        # Результат новым файлом из расширенного scope принят, миссия завершена.
        applied = self.store.apply_result(self.executor_answer(files=[PATH_C]))
        self.assertTrue(applied["applied"])
        self.apply()
        self.apply()
        self.assertEqual(self.store.status("proj-a")["mission"]["status"], "completed")

    def test_second_revision_changing_other_fields_rejected(self):
        current = self.reach_second_scope_request()

        # Та же вторая ревизия, но меняет ещё и описание: это вторая spec —
        # бюджет card-5 исчерпан, ревизия отклоняется без записи.
        hybrid = {**current, "allowed_paths": [PATH_A, PATH_B, PATH_C],
                  "description": current["description"] + " Вторая правка описания."}
        self.assertEqual(process.classify_revision(current, hybrid), "spec")
        self.assert_answer_refused(self.revise_payload(hybrid),
                                   "вторая ревизия спеки запрещена", ValidationError)

        # Отказ шаг не закрыл и бюджет не потратил: чистая scope-ревизия проходит.
        widened = {**current, "allowed_paths": [PATH_A, PATH_B, PATH_C]}
        self.assertTrue(self.revise(widened)["applied"])


class ReceiptPublishRaceTests(StoreTestCase):
    """CI после card-8: параллельные apply одного ответа на Windows.

    Подбор имени квитанции в ``_publish_applied_receipt`` не атомарен с
    публикацией: проигравший гонку процесс получал отказ уже после успешной
    приёмки дубля. Повтор с новым именем обязан переживать занятое имя и
    чужой файл не затирать.
    """

    def test_receipt_name_race_retries_with_next_candidate(self):
        source = self.dir / "same.json"
        source.write_text("{}\n", encoding="utf-8")
        original_save = cli._save
        occupied = self.db.absolute().parent / "applied" / "same.result.json"

        def racing_save(text, name, *, prefix="prompt"):
            if not occupied.exists():
                occupied.write_text("чужая квитанция\n", encoding="utf-8")
            return original_save(text, name, prefix=prefix)

        with mock.patch.object(cli, "_save", side_effect=racing_save):
            candidate = cli._publish_applied_receipt(
                self.store, source, {"applied": True, "duplicate": True})

        self.assertEqual(candidate.name, "same-2.result.json")
        self.assertEqual(occupied.read_text(encoding="utf-8"), "чужая квитанция\n")
        self.assertIn('"duplicate": true',
                      candidate.read_text(encoding="utf-8-sig"))


if __name__ == "__main__":
    unittest.main()
