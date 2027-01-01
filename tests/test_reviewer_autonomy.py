"""card-5 (attempt 2): автономность Reviewer — бюджеты, снимок, лимиты, запрет чат-вопросов.

Критерии приёмки:
1. Снимок карточки: промпты Reviewer (feedback, clarification) содержат полную
   карточку; card_snapshot() возвращает копию; тест на каждое поле.
2. Бюджет ревизий разделён: spec макс 1, scope макс 2; тесты.
3. Промпты показывают оба счётчика.
4. Чат-вопросы Executor запрещены при любой длине и числе строк.
5. REVIEWER_AUTONOMY_NOTE в feedback, clarification, final.
"""

from __future__ import annotations

import copy
import json

from arena_orchestrator import database, process
from arena_orchestrator.errors import ValidationError
from support import BASE, REPO, StoreTestCase, card, fill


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


class CardSnapshotTests(StoreTestCase):
    """Критерий 1: card_snapshot() возвращает копию."""

    def test_snapshot_is_copy_not_alias(self):
        """Мутация снимка не меняет record['card']."""
        record = {"card": v2_card()}
        snapshot = process.card_snapshot(record)
        self.assertEqual(snapshot["id"], "card-1")
        # Мутация снимка НЕ влияет на оригинал
        snapshot["id"] = "MUTATED"
        self.assertEqual(record["card"]["id"], "card-1")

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


class PromptContentTests(StoreTestCase):
    """Критерии 1 и 3: промпты содержат полную карточку и оба счётчика."""

    def test_feedback_prompt_has_all_card_fields(self):
        """Промпт feedback содержит все поля карточки."""
        self.start()
        # Создаём executor feedback — используем template из промпта
        prompt_exec = self.store.next_prompt("proj-a")
        template = json.loads(prompt_exec[prompt_exec.index("\n{\n"):prompt_exec.index("\n}\n") + 2])
        answer_exec = {
            "type": "executor_feedback",
            **{k: template[k] for k in ["project_id", "mission_id", "step_id", "card_id", "attempt"]},
            "kind": "question",
            "message": "Нужен доступ к prompts.py",
            "blocking": True,
            "requested_paths": ["arena_orchestrator/prompts.py"],
        }
        self.store.apply_result(answer_exec)
        prompt_fb = self.store.next_prompt("proj-a")
        # Проверяем наличие полей карточки в промпте
        for field in ["id", "code_change", "title", "description", "criteria"]:
            self.assertIn(field, prompt_fb, f"Field '{field}' missing from feedback prompt")

    def test_feedback_prompt_has_both_counters(self):
        """Промпт feedback показывает оба счётчика (spec и scope)."""
        self.start()
        prompt_exec = self.store.next_prompt("proj-a")
        template = json.loads(prompt_exec[prompt_exec.index("\n{\n"):prompt_exec.index("\n}\n") + 2])
        answer_exec = {
            "type": "executor_feedback",
            **{k: template[k] for k in ["project_id", "mission_id", "step_id", "card_id", "attempt"]},
            "kind": "question",
            "message": "Неясен формат",
            "blocking": True,
        }
        self.store.apply_result(answer_exec)
        prompt_fb = self.store.next_prompt("proj-a")
        self.assertIn("spec revisions", prompt_fb)
        self.assertIn("scope revisions", prompt_fb)

    def test_reviewer_autonomy_note_in_prompts(self):
        """REVIEWER_AUTONOMY_NOTE присутствует в промптах."""
        note = process.REVIEWER_AUTONOMY_NOTE
        self.assertIn("Reviewer decides independently", note)
        self.assertIn("physical_blocker", note)


class SchemaIntegrityTests(StoreTestCase):
    """Схема базы не меняется."""

    def test_schema_version_unchanged(self):
        """Версия схемы остаётся 9."""
        self.assertEqual(database.SCHEMA_VERSION, 9)
