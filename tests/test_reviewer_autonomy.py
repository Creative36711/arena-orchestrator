"""card-5 (attempt 3): автономность Reviewer — бюджеты, снимок, лимиты, запрет чат-вопросов.

Критерии приёмки:
1. Снимок карточки: промпты Reviewer (feedback, clarification) содержат полную
   карточку; card_snapshot() возвращает копию; тест на каждое поле.
2. Бюджет ревизий разделён: spec макс 1, scope макс 2; тесты.
3. Промпты показывают оба счётчика.
4. Чат-вопросы Executor запрещены при любой длине и числе строк.
5. REVIEWER_AUTONOMY_NOTE в feedback, clarification, final.

Attempt 3 усиливает тесты по finding-3: маркерные значения каждого поля в
обоих промптах Reviewer, end-to-end последовательности бюджетов (spec ->
scope с принятым результатом по новому пути, третья scope, потеря пути,
гибрид после исчерпания spec), BAD_SPEC как spec в replay и промптах
(finding-1), scope без role_id после траты spec (finding-2), нота
автономности именно в трёх промптах, мутация вложенных списков снимка и
отсутствие устаревшего утверждения в Arbiter-промпте (finding-4).
"""

from __future__ import annotations

import copy
import json

from arena_orchestrator import database, process
from arena_orchestrator.errors import ValidationError
from arena_orchestrator.store import _add_event
from support import BASE, REPO, StoreTestCase, card, fill, template_of
from test_proposal_v2 import mission_criteria


def v2_card(card_id="card-1"):
    """v2-карточка с маркерными значениями всех полей."""
    return {
        "id": card_id,
        "code_change": True,
        "title": "Карточка с полным набором полей",
        "description": "Описание карточки",
        "criteria": ["greet() возвращает «Привет»"],
        "covers": ["c1"],
        "negative_case": "Негативный случай",
        "allowed_paths": ["arena_orchestrator/process.py"],
        "context_files": ["docs/process/PLAN.md"],
        "commands": ["python3 -m unittest"],
        "role_id": "executor",
    }


def v1_card(card_id="card-1"):
    """v1-карточка без allowed_paths и других v2-полей."""
    return card(card_id)


def marker_card(**changes):
    """v2-карточка с различимыми маркерными значениями всех 11 полей."""
    parsed = {
        "id": "card-1",
        "code_change": True,
        "title": "MARKER_TITLE_5f3a",
        "description": "MARKER_DESCRIPTION_5f3a",
        "criteria": ["MARKER_CRITERION_5f3a"],
        "covers": ["c1"],
        "negative_case": "MARKER_NEGATIVE_5f3a",
        "allowed_paths": ["arena_orchestrator/answers.py"],
        "context_files": ["docs/process/marker-context-5f3a.md"],
        "commands": ["python -m pytest marker-command-5f3a"],
        "role_id": "executor",
    }
    parsed.update(changes)
    return parsed


FINDING = {
    "id": "f1",
    "file": "arena_orchestrator/answers.py",
    "symptom": "greet возвращает пустую строку на пустом вводе",
    "failing_check": "python -m pytest tests/test_greet_empty.py",
    "required_fix": "Возвращать приветствие и на пустом вводе; покрыть тестом",
}

PATH_A = "arena_orchestrator/answers.py"
PATH_B = "arena_orchestrator/prompts.py"
PATH_C = "arena_orchestrator/store.py"
PATH_D = "arena_orchestrator/process.py"


class ReviewerAutonomyCase(StoreTestCase):
    """Старт v2-миссии с маркерной карточкой и короткие ходы по шагам."""

    def start_v2(self, card_obj=None):
        card_obj = card_obj or marker_card()
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.new_mission("proj-a", "Добавить приветствие", BASE, "mission-a")
        applied = self.store.apply_result(fill(
            self.store.next_prompt("proj-a"), cards=[card_obj],
            criteria=mission_criteria()[:1]))
        self.assertTrue(applied["applied"])
        with self.store._write() as conn:
            _add_event(conn, "proj-a", "mission-a", "rehearsal_result",
                       "awaiting_executor", "awaiting_executor",
                       {"base_sha": BASE,
                        "results": [{"card_id": "card-1", "status": "ready-now", "ran": True,
                                     "detail": "oracle зелён на base_sha и после пробной правки"}],
                        "blocked": []})
        return card_obj

    def executor_result(self, files):
        return self.apply(files_changed=list(files))

    def executor_feedback(self, kind="question", message="Нужна подсказка Reviewer",
                            requested_paths=None):
        filled = fill(self.store.next_prompt("proj-a"))
        payload = {
            "type": "executor_feedback",
            "project_id": filled["project_id"], "mission_id": filled["mission_id"],
            "step_id": filled["step_id"], "card_id": filled["card_id"],
            "attempt": filled["attempt"], "kind": kind, "message": message,
            "blocking": True, "requested_paths": list(requested_paths or []),
            "finding_ids": [],
        }
        applied = self.store.apply_result(payload)
        self.assertTrue(applied["applied"])
        return self.store.next_prompt("proj-a")

    def revise_via_feedback(self, revised):
        template = template_of(self.store.next_prompt("proj-a"))
        payload = {**template, "resolution": "revise_card", "answer": "OK", "card": revised}
        return self.store.apply_result(payload)

    def revise_via_clarification(self, revised):
        template = template_of(self.store.next_prompt("proj-a"))
        payload = {**template, "resolution": "revise_card", "answer": "OK", "card": revised}
        return self.store.apply_result(payload)

    def reach_arbiter(self):
        """Rework попытки 1, затем блокирующий dispute на попытке 2: шаг Arbiter."""
        self.executor_result([PATH_A])
        self.apply(verdict="rework", remarks=["Дефект вывода"], blocking_findings=[FINDING])
        return self.executor_feedback(kind="dispute", message="Находка f1 неверна")

    def answer_feedback(self, answer="Продолжайте с текущей карточкой"):
        template = template_of(self.store.next_prompt("proj-a"))
        payload = {**template, "resolution": "answer", "answer": answer}
        applied = self.store.apply_result(payload)
        self.assertTrue(applied["applied"])
        return applied

    def assert_marker_values(self, prompt):
        """Значения (не только имена) всех 11 полей снимка — в промпте."""
        for expected in (
            "id: card-1",
            "code_change: True",
            "title: MARKER_TITLE_5f3a",
            "description: MARKER_DESCRIPTION_5f3a",
            "criteria: MARKER_CRITERION_5f3a",
            "covers: c1",
            "negative_case: MARKER_NEGATIVE_5f3a",
            f"allowed_paths: {PATH_A}",
            "context_files: docs/process/marker-context-5f3a.md",
            "commands: python -m pytest marker-command-5f3a",
            "role_id: executor",
        ):
            self.assertIn(expected, prompt)


class CardSnapshotTests(StoreTestCase):
    """Критерий 1: card_snapshot() возвращает копию."""

    def test_snapshot_is_copy_not_alias(self):
        """Мутация снимка не меняет record['card'] — включая вложенные списки."""
        record = {"card": v2_card()}
        original = copy.deepcopy(record["card"])
        snapshot = process.card_snapshot(record)
        self.assertEqual(snapshot["id"], "card-1")
        # Скалярная мутация НЕ влияет на оригинал
        snapshot["id"] = "MUTATED"
        self.assertEqual(record["card"]["id"], "card-1")
        # Мутация вложенных списков снимка тоже не меняет запись (finding-3)
        snapshot["allowed_paths"].append("MUTATED_PATH")
        snapshot["allowed_paths"][0] = "MUTATED_FIRST"
        snapshot["criteria"][0] = "MUTATED_CRITERION"
        snapshot["covers"].append("c-mutated")
        snapshot["negative_case"] = "MUTATED"
        snapshot["context_files"].append("MUTATED_CONTEXT")
        snapshot["commands"].append("MUTATED_COMMAND")
        snapshot["title"] = "MUTATED"
        self.assertEqual(record["card"], original)

    def test_all_card_fields_in_snapshot(self):
        """Снимок содержит все поля v2-карточки."""
        original = v2_card()
        record = {"card": original}
        snapshot = process.card_snapshot(record)
        for field in ["id", "code_change", "title", "description", "criteria",
                      "covers", "negative_case", "allowed_paths", "context_files",
                      "commands", "role_id"]:
            self.assertIn(field, snapshot, f"Field {field} missing from snapshot")


class RevisionBudgetTests(StoreTestCase):
    """Критерий 2: бюджет ревизий разделён."""

    def test_classify_scope_revision(self):
        """Чистое расширение paths = scope."""
        old = v2_card()
        new = {**old, "allowed_paths": old["allowed_paths"] + ["arena_orchestrator/prompts.py"]}
        self.assertEqual(process.classify_revision(old, new), "scope")

    def test_classify_scope_without_role_id_is_scope(self):
        """finding-2 (прямой classify): опущенный role_id наследуется, не spec."""
        old = v2_card()
        new = {**old, "allowed_paths": old["allowed_paths"] + ["arena_orchestrator/prompts.py"]}
        del new["role_id"]
        self.assertEqual(process.classify_revision(old, new), "scope")

    def test_classify_scope_with_normalized_paths(self):
        """finding-2: './'-префикс прежнего пути не делает scope-ревизию spec."""
        old = v2_card()
        new = {
            **old,
            "allowed_paths": [f"./{old['allowed_paths'][0]}",
                              "arena_orchestrator/prompts.py"],
        }
        del new["role_id"]
        self.assertEqual(process.classify_revision(old, new), "scope")

    def test_classify_scope_without_depends_on_is_scope(self):
        """finding-2: опущенный depends_on наследуется так же, как role_id."""
        old = {**v2_card(), "depends_on": []}
        new = {**old, "allowed_paths": old["allowed_paths"] + ["arena_orchestrator/prompts.py"]}
        del new["depends_on"]
        self.assertEqual(process.classify_revision(old, new), "scope")
        old = {**v2_card(), "depends_on": ["card-0"]}
        new = {**old, "allowed_paths": old["allowed_paths"] + ["arena_orchestrator/prompts.py"]}
        del new["depends_on"]
        self.assertEqual(process.classify_revision(old, new), "scope")

    def test_classify_spec_revision_field_change(self):
        """Изменение другого поля = spec."""
        old = v2_card()
        new = {**old, "description": "Новое описание"}
        self.assertEqual(process.classify_revision(old, new), "spec")

    def test_classify_spec_revision_path_loss(self):
        """Потеря прежнего пути = spec."""
        old = v2_card()
        new = {**old, "allowed_paths": ["arena_orchestrator/store.py"]}
        self.assertEqual(process.classify_revision(old, new), "spec")

    def test_spec_limit_enforced(self):
        """После 1 spec-ревизии вторая spec отклоняется."""
        self.start()
        prompt_exec = self.store.next_prompt("proj-a")
        self.store.apply_result(fill(prompt_exec))
        prompt_audit = self.store.next_prompt("proj-a")
        self.store.apply_result(fill(prompt_audit, verdict="clarification",
                                     clarification_question="Уточните"))
        # Первая spec-ревизия (изменение description) — проходит
        prompt_review = self.store.next_prompt("proj-a")
        template = json.loads(prompt_review[prompt_review.index("\n{\n"):prompt_review.index("\n}\n") + 2])
        revised = {**card("card-1"), "description": "Новое описание после spec-ревизии",
                   "criteria": ["greet() возвращает «Привет»"]}
        self.store.apply_result({**template, "resolution": "revise_card",
                                "card": revised, "answer": "OK"})
        # Второй цикл
        prompt_exec2 = self.store.next_prompt("proj-a")
        self.store.apply_result(fill(prompt_exec2))
        prompt_audit2 = self.store.next_prompt("proj-a")
        self.store.apply_result(fill(prompt_audit2, verdict="clarification",
                                     clarification_question="Ещё уточните"))
        # Вторая spec-ревизия — отказ
        prompt_review2 = self.store.next_prompt("proj-a")
        template2 = json.loads(prompt_review2[prompt_review2.index("\n{\n"):prompt_review2.index("\n}\n") + 2])
        revised2 = {**card("card-1"), "description": "Ещё новое",
                    "criteria": ["greet() возвращает «Привет»"]}
        self.assert_answer_refused(
            {**template2, "resolution": "revise_card", "card": revised2, "answer": "OK"},
            "ревиз")

    def test_classify_scope_revision_v1_card(self):
        """v1-карточка без allowed_paths: классификация возвращает spec для любых изменений."""
        old = v1_card()
        new = {**old, "description": "Новое описание"}
        # v1 cards don't have allowed_paths, so any change is a spec revision
        self.assertEqual(process.classify_revision(old, new), "spec")


class ChatQuestionBanTests(StoreTestCase):
    """Критерий 4: чат-вопросы Executor запрещены при любой длине и числе строк."""

    def test_short_question_rejected(self):
        """Короткий вопрос отклоняется."""
        self.start()
        prompt = self.store.next_prompt("proj-a")
        answer = fill(prompt)
        answer["summary"] = "Что делать?"
        self.assert_answer_refused(answer, "не может содержать вопросов")

    def test_long_question_rejected(self):
        """Длинный вопрос (>120 символов) тоже отклоняется."""
        self.start()
        prompt = self.store.next_prompt("proj-a")
        answer = fill(prompt)
        answer["summary"] = (
            "Я реализовал функцию, но не уверен в правильности подхода. "
            "Нужно ли мне использовать другой паттерн проектирования для этой задачи?"
        )
        self.assert_answer_refused(answer, "не может содержать вопросов")

    def test_multiline_question_rejected(self):
        """Многострочный вопрос отклоняется."""
        self.start()
        prompt = self.store.next_prompt("proj-a")
        answer = fill(prompt)
        answer["summary"] = "Сделал часть работы.\nКакой формат использовать?"
        self.assert_answer_refused(answer, "не может содержать вопросов")

    def test_normal_result_allowed(self):
        """Нормальный результат (без вопросов) проходит."""
        self.start()
        prompt = self.store.next_prompt("proj-a")
        answer = fill(prompt)
        answer["summary"] = "Реализована функция greet. Тесты прошли."
        # Не должен вызвать ошибку чат-вопроса
        try:
            self.store.apply_result(answer)
        except ValidationError as exc:
            self.assertNotIn("не может содержать вопросов", str(exc))


class PromptContentTests(ReviewerAutonomyCase):
    """Критерии 1 и 3: промпты содержат полную карточку и оба счётчика."""

    def test_feedback_prompt_has_all_card_fields(self):
        """Промпт feedback содержит значения всех 11 полей карточки (finding-3)."""
        self.start_v2()
        prompt_fb = self.executor_feedback(
            kind="question", message="Нужен доступ к prompts.py",
            requested_paths=["arena_orchestrator/prompts.py"])
        self.assert_marker_values(prompt_fb)

    def test_clarification_prompt_has_all_card_fields(self):
        """Промпт clarification содержит значения всех 11 полей карточки (finding-3)."""
        self.start_v2()
        self.executor_result([PATH_A])
        self.apply(verdict="clarification", clarification_question="Какой формат вывода?")
        prompt = self.store.next_prompt("proj-a")
        self.assert_marker_values(prompt)
        self.assertIn("spec revisions: 0/1", prompt)
        self.assertIn("scope revisions: 0/2", prompt)
        self.assertIn("does not expand allowed_paths", prompt)

    def test_feedback_prompt_has_both_counters(self):
        """Промпт feedback показывает оба счётчика с использованными значениями."""
        self.start_v2()
        prompt_fb = self.executor_feedback(message="Неясен формат")
        self.assertIn("spec revisions: 0/1", prompt_fb)
        self.assertIn("scope revisions: 0/2", prompt_fb)
        self.assertIn("does not expand allowed_paths", prompt_fb)

    def test_reviewer_autonomy_note_in_prompts(self):
        """Нота автономности — именно в feedback, clarification и final (finding-3)."""
        note = process.REVIEWER_AUTONOMY_NOTE
        self.start_v2()
        # feedback-промпт
        prompt_fb = self.executor_feedback(message="Неясен формат")
        self.assertIn(note, prompt_fb)
        self.assertIn("Reviewer decides independently", prompt_fb)
        self.assertIn("physical_blocker", prompt_fb)
        self.answer_feedback()
        # clarification-промпт
        self.executor_result([PATH_A])
        self.apply(verdict="clarification", clarification_question="Какой формат вывода?")
        prompt_cl = self.store.next_prompt("proj-a")
        self.assertIn(note, prompt_cl)
        # answer -> аудитор снова -> pass -> final-промпт
        template = template_of(prompt_cl)
        applied = self.store.apply_result(
            {**template, "resolution": "answer", "answer": "Формат прежний"})
        self.assertTrue(applied["applied"])
        self.apply()
        prompt_final = self.store.next_prompt("proj-a")
        self.assertIn(note, prompt_final)


class RevisionSequenceTests(ReviewerAutonomyCase):
    """End-to-end последовательности разделённого бюджета (finding-3)."""

    def spend_spec_via_clarification(self, current):
        """Одна spec-ревизия через clarification; возвращает новую карточку."""
        self.executor_result([PATH_A])
        self.apply(verdict="clarification", clarification_question="Уточните вывод")
        revised = {**current, "description": "MARKER_DESCRIPTION_5f3a после spec-ревизии"}
        applied = self.revise_via_clarification(revised)
        self.assertTrue(applied["applied"])
        return revised

    def test_spec_then_scope_result_with_new_path_accepted(self):
        """После одной spec scope проходит, и результат по новому пути принят."""
        current = self.start_v2()
        current = self.spend_spec_via_clarification(current)
        prompt_fb = self.executor_feedback(
            kind="scope_request", message="Нужен prompts.py",
            requested_paths=[PATH_B])
        self.assertIn("spec revisions: 1/1", prompt_fb)
        self.assertIn("scope revisions: 0/2", prompt_fb)
        self.assertIn("does not expand allowed_paths", prompt_fb)
        revised_scope = {**current, "allowed_paths": [PATH_A, PATH_B]}
        self.assertTrue(self.revise_via_feedback(revised_scope)["applied"])
        # Результат исполнителя по новому пути применяется и проходит аудит
        self.executor_result([PATH_B])
        self.apply()
        self.apply()
        self.assertEqual(self.store.status("proj-a")["mission"]["status"], "completed")

    def test_third_scope_revision_rejected(self):
        """scope 1 и 2 проходят, третья scope отклоняется."""
        current = self.start_v2()
        for new_path in (PATH_B, PATH_C):
            self.executor_feedback(kind="scope_request", message="Расширьте scope",
                                   requested_paths=[new_path])
            current = {**current, "allowed_paths": [*current["allowed_paths"], new_path]}
            self.assertTrue(self.revise_via_feedback(current)["applied"])
        prompt_fb = self.executor_feedback(kind="scope_request", message="Ещё путь",
                                           requested_paths=[PATH_D])
        self.assertIn("spec revisions: 0/1", prompt_fb)
        self.assertIn("scope revisions: 2/2", prompt_fb)
        third = {**current, "allowed_paths": [*current["allowed_paths"], PATH_D]}
        template = template_of(self.store.next_prompt("proj-a"))
        self.assert_answer_refused(
            {**template, "resolution": "revise_card", "answer": "OK", "card": third},
            "scope", ValidationError)

    def test_scope_without_role_id_after_spec_passes_and_keeps_spec(self):
        """finding-2 end-to-end: scope без role_id после spec не тратит spec."""
        current = self.start_v2()
        current = self.spend_spec_via_clarification(current)
        self.executor_feedback(message="Нужен новый путь")
        revised_scope = {**current, "allowed_paths": [PATH_A, PATH_B]}
        del revised_scope["role_id"]
        self.assertTrue(self.revise_via_feedback(revised_scope)["applied"])
        # spec по-прежнему 1/1, scope стал 1/2: следующая проверка счётчиков
        prompt_fb = self.executor_feedback(message="Ещё уточнение")
        self.assertIn("spec revisions: 1/1", prompt_fb)
        self.assertIn("scope revisions: 1/2", prompt_fb)
        self.answer_feedback()
        self.executor_result([PATH_B])

    def test_path_loss_rejected_after_spec_spent(self):
        """Потеря прежнего пути — spec, и после траты spec отклоняется."""
        current = self.start_v2()
        current = self.spend_spec_via_clarification(current)
        self.executor_feedback(message="Замените путь")
        lost = {**current, "allowed_paths": [PATH_B]}
        template = template_of(self.store.next_prompt("proj-a"))
        self.assert_answer_refused(
            {**template, "resolution": "revise_card", "answer": "OK", "card": lost},
            "ревиз", ValidationError)
        # Классификация потери пути — spec и в чистом виде
        self.assertEqual(process.classify_revision(
            marker_card(allowed_paths=[PATH_A, PATH_B]),
            marker_card(allowed_paths=[PATH_B])), "spec")

    def test_other_field_change_is_spec_after_spec_spent(self):
        """Гибрид (расширение + другое поле) и чистое другое поле — spec."""
        current = self.start_v2()
        current = self.spend_spec_via_clarification(current)
        self.executor_feedback(message="Измените карточку")
        hybrid = {**current, "allowed_paths": [PATH_A, PATH_B],
                  "description": "Гибрид: путь плюс описание"}
        template = template_of(self.store.next_prompt("proj-a"))
        self.assert_answer_refused(
            {**template, "resolution": "revise_card", "answer": "OK", "card": hybrid},
            "ревиз", ValidationError)
        pure_spec = {**current, "description": "Только описание, без путей"}
        self.assert_answer_refused(
            {**template, "resolution": "revise_card", "answer": "OK", "card": pure_spec},
            "ревиз", ValidationError)
        self.assertEqual(process.classify_revision(current, hybrid), "spec")
        self.assertEqual(process.classify_revision(current, pure_spec), "spec")
        # Шаг по-прежнему открыт: чистая scope-ревизия проходит
        scope = {**current, "allowed_paths": [PATH_A, PATH_B]}
        self.assertTrue(self.revise_via_feedback(scope)["applied"])


    def test_clarification_prompt_counters_after_spec(self):
        """Clarification-промпт после spec показывает spec 1/1 и scope 0/2."""
        current = self.start_v2()
        self.executor_feedback(message="Нужна правка спеки")
        revised = {**current, "description": "MARKER_DESCRIPTION_5f3a после spec через feedback"}
        self.assertTrue(self.revise_via_feedback(revised)["applied"])
        self.executor_result([PATH_A])
        self.apply(verdict="clarification", clarification_question="Уточните ещё раз")
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("spec revisions: 1/1", prompt)
        self.assertIn("scope revisions: 0/2", prompt)
        self.assertIn("does not expand allowed_paths", prompt)

    def test_legacy_revision_without_kind_counts_as_spec_in_replay(self):
        """Старая запись revision без revision_kind в replay считается spec."""
        current = self.start_v2()
        self.spend_spec_via_clarification(current)
        # Имитация payload, записанного до поля revision_kind: убрать ключ из
        # сохранённого ответа clarification такой же БД-записью, какой её
        # читает replay.
        with self.store._write() as conn:
            rows = conn.execute(
                "SELECT step_id, payload_json FROM answers ORDER BY rowid").fetchall()
            for step_id, payload_json in rows:
                payload = json.loads(payload_json)
                if payload.get("type") == "clarification_answer" and "revision_kind" in payload:
                    del payload["revision_kind"]
                    conn.execute("UPDATE answers SET payload_json = ? WHERE step_id = ?",
                                 (json.dumps(payload, ensure_ascii=False), step_id))
        prompt_fb = self.executor_feedback(message="Покажите счётчики")
        self.assertIn("spec revisions: 1/1", prompt_fb)
        self.assertIn("scope revisions: 0/2", prompt_fb)


class BadSpecBudgetTests(ReviewerAutonomyCase):
    """finding-1: принятая BAD_SPEC — ровно одна spec в replay, промптах, бюджете."""

    def test_bad_spec_counts_as_spec_in_prompt_and_budget(self):
        current = self.start_v2()
        self.reach_arbiter()
        revised_bad_spec = {**current,
                            "criteria": ["MARKER_CRITERION_5f3a после BAD_SPEC-ревизии"]}
        self.apply(arbiter_verdict="BAD_SPEC", verdict="clarification",
                   clarification_question="Спека противоречива", remarks=["Спор о спеке"],
                   card=revised_bad_spec)
        current = revised_bad_spec
        # Feedback-промпт обязан показать spec 1/1, а не 0/1
        prompt_fb = self.executor_feedback(message="Что делать дальше")
        self.assertIn("spec revisions: 1/1", prompt_fb)
        self.assertIn("scope revisions: 0/2", prompt_fb)
        # Вторая spec через feedback отклоняется
        second_spec = {**current, "description": "Вторая spec после BAD_SPEC"}
        template = template_of(self.store.next_prompt("proj-a"))
        self.assert_answer_refused(
            {**template, "resolution": "revise_card", "answer": "OK", "card": second_spec},
            "ревиз", ValidationError)
        # Scope после BAD_SPEC по-прежнему проходит
        scope = {**current, "allowed_paths": [PATH_A, PATH_B]}
        self.assertTrue(self.revise_via_feedback(scope)["applied"])
        current = scope
        # Результат по новому пути применяется; затем второй BAD_SPEC отклоняется
        self.executor_result([PATH_B])
        self.apply(verdict="rework", remarks=["Новый дефект"], blocking_findings=[FINDING])
        self.executor_feedback(kind="dispute", message="Снова спор о спеке")
        second_bad = {**current, "criteria": ["Третий вариант после второго BAD_SPEC"]}
        payload = self.answer(arbiter_verdict="BAD_SPEC", verdict="clarification",
                              clarification_question="Снова плохая спека",
                              remarks=["Спор"], card=second_bad)
        self.assert_answer_refused(payload, "уже ревизилась", ValidationError)


class ArbiterPromptTests(ReviewerAutonomyCase):
    """finding-4: Arbiter-промпт описывает разделённые бюджеты."""

    def test_arbiter_prompt_uses_split_revision_budgets(self):
        self.start_v2()
        prompt = self.reach_arbiter()
        collapsed = " ".join(prompt.split())
        self.assertNotIn("can be revised once", collapsed)
        self.assertNotIn("revised once across all revision paths", collapsed)
        self.assertIn("BAD_SPEC counts as one spec revision", collapsed)
        self.assertIn("scope revisions are separate", collapsed)
        self.assertIn("do not spend the spec budget", collapsed)

    def test_arbiter_prompt_prints_disputed_findings_in_full(self):
        """finding-1 card-12: находка спора целиком — файл, symptom, failing_check,
        required_fix — дословно в промпте шага Arbiter (D-034)."""
        self.start_v2()
        prompt = self.reach_arbiter()
        for marker in (
            "f1 (attempt 1):",
            "file: arena_orchestrator/answers.py",
            "symptom: greet возвращает пустую строку на пустом вводе",
            "failing check: python -m pytest tests/test_greet_empty.py",
            "required fix: Возвращать приветствие и на пустом вводе; покрыть тестом",
        ):
            self.assertIn(marker, prompt)


class SchemaIntegrityTests(StoreTestCase):
    """Схема базы не меняется."""

    def test_schema_version_unchanged(self):
        """Версия схемы остаётся 9."""
        self.assertEqual(database.SCHEMA_VERSION, 9)
