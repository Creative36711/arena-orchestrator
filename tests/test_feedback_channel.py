"""Карточка 6 Этапа 2: feedback-канал Executor → Reviewer (D-6).

Executor вместо результата может прислать executor_feedback; блокирующий
открывает шаг Reviewer с resolution answer|revise_card|physical_blocker.
Revise — новая версия карточки, не чаще одного раза на карточку, счётчик
отдельный от попыток; scope_request расширяет allowed_paths новой версией.
Auditor clarification получает те же resolution.
"""

from __future__ import annotations

import unittest

from arena_orchestrator.errors import ValidationError
from support import BASE, REPO, StoreTestCase, card, fill, template_of


def v2_card(allowed_paths, card_id="card-1"):
    return {
        **card(card_id),
        "covers": ["c1"],
        "negative_case": "Негативный случай: scope не расширен — ответ отклоняется",
        "allowed_paths": list(allowed_paths),
        "context_files": ["docs/process/PLAN.md"],
        "commands": ["python3 -m unittest tests.test_feedback_channel"],
        # Этап 4: ревизии v2 валидируются по ролям; executor ("**") сохраняет
        # прежний предмет этих тестов — scope ревизии, а не роли.
        "role_id": "executor",
    }


class FeedbackCase(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")

    def start_v2(self, allowed_paths=("widget.py",), issue=True):
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        self.store.apply_result(fill(
            self.store.next_prompt("proj-a"),
            cards=[v2_card(allowed_paths)],
            criteria=[{"id": "c1", "text": "Scope расширен только ревизией"}],
        ))
        self.assertEqual(self.stage(), "awaiting_executor")
        if issue:
            # Выдача первого промпта Executor фиксируется в журнале
            # (prompt_issued): граница переиздания плана проходит именно здесь.
            # Показ промпта (next_prompt) журнала не пишет — база нужна прежней
            # для читающей страницы интерфейса.
            self.store.issue_prompt("proj-a")

    def feedback_payload(self, kind="question", message="Какой формат выхода нужен?", blocking=True,
                         **extra):
        template = template_of(self.store.next_prompt("proj-a"))
        payload = {key: template[key] for key in
                   ("type", "project_id", "mission_id", "step_id", "card_id", "attempt")}
        payload.update(type="executor_feedback", kind=kind, message=message, blocking=blocking)
        payload.update(extra)
        return payload

    def apply_blocking_feedback(self, **kwargs):
        applied = self.store.apply_result(self.feedback_payload(**kwargs))
        self.assertTrue(applied["applied"])
        return applied

    def resolution_payload(self, resolution="answer", answer="Делай как в примере.", card=None):
        template = template_of(self.store.next_prompt("proj-a"))
        self.assertEqual(template["type"], "feedback_resolution")
        payload = dict(template, resolution=resolution, answer=answer)
        if card is not None:
            payload["card"] = card
        return payload

    def apply_resolution(self, **kwargs):
        applied = self.store.apply_result(self.resolution_payload(**kwargs))
        self.assertTrue(applied["applied"])
        return applied


class TestFeedbackChannel(FeedbackCase):
    def test_executor_prompt_shows_feedback_example_but_result_template_stays_main(self):
        self.start_v2()
        prompt = self.store.next_prompt("proj-a")
        self.assertEqual(template_of(prompt)["type"], "executor_result")
        self.assertIn("Feedback instead of a result", prompt)
        self.assertIn('"type": "executor_feedback"', prompt)
        self.assertIn("scope_request must list", prompt)

    def test_blocking_feedback_opens_reviewer_step_and_answer_keeps_attempt(self):
        self.start_v2()
        self.apply_blocking_feedback(message="Какой формат выхода нужен?")

        self.assertEqual(self.stage(), "awaiting_feedback")
        prompt = self.store.next_prompt("proj-a")
        self.assertTrue(prompt.startswith("Role: Reviewer"))
        self.assertIn("| Какой формат выхода нужен?", prompt)
        self.assertIn("revise_card", prompt)
        self.assertIn("physical_blocker", prompt)

        self.apply_resolution(answer="Формат — как в примере из описания.")
        self.assertEqual(self.stage(), "awaiting_executor")
        # Попытка та же: ответ Reviewer показывается исполнителю в новом промпте.
        prompt = self.store.next_prompt("proj-a")
        self.assertEqual(template_of(prompt)["attempt"], 1)
        self.assertIn("Какой формат выхода нужен?", prompt)
        self.assertIn("Формат — как в примере из описания.", prompt)

        self.assertTrue(self.apply()["applied"])
        self.assertEqual(self.stage(), "awaiting_auditor")
        self.assertTrue(self.apply()["applied"])
        self.assertEqual(self.stage(), "awaiting_final_acceptance")

    def test_nonblocking_feedback_records_note_and_continues_same_attempt(self):
        self.start_v2()
        self.apply_blocking_feedback(message="Заметка: нашёл похожий модуль.", blocking=False)
        self.assertEqual(self.stage(), "awaiting_executor")
        prompt = self.store.next_prompt("proj-a")
        self.assertEqual(template_of(prompt)["attempt"], 1)
        self.assertIn("Заметка: нашёл похожий модуль.", prompt)

    def test_invalid_kind_is_refused(self):
        self.start_v2()
        self.assert_answer_refused(self.feedback_payload(kind="whatever"), "kind", ValidationError)

    def test_scope_request_requires_paths_and_v2_card(self):
        self.start_v2()
        self.assert_answer_refused(
            self.feedback_payload(kind="scope_request", message="Нужен ещё путь"),
            "requested_paths", ValidationError)

    def test_scope_request_on_legacy_card_is_refused(self):
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        self.store.apply_result(fill(self.store.next_prompt("proj-a")))
        self.assertEqual(self.stage(), "awaiting_executor")
        self.assert_answer_refused(
            self.feedback_payload(kind="scope_request", message="Нужен ещё путь",
                                  requested_paths=["docs/guide.md"]),
            "allowed_paths", ValidationError)

    def test_scope_request_revise_extends_allowed_paths(self):
        self.start_v2(("widget.py",))
        self.apply_blocking_feedback(kind="scope_request", message="Нужна документация",
                                     requested_paths=["docs/guide.md"])
        self.assertEqual(self.stage(), "awaiting_feedback")

        self.apply_resolution(resolution="revise_card", answer="Расширяю scope.",
                              card=v2_card(("widget.py", "docs/guide.md")))
        self.assertEqual(self.stage(), "awaiting_executor")
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("- docs/guide.md", prompt)
        self.assertEqual(template_of(prompt)["attempt"], 1)

        # Файл, прежде бывший вне scope, теперь принимается программой.
        applied = self.store.apply_result(fill(prompt, files_changed=["docs/guide.md"]))
        self.assertTrue(applied["applied"])
        self.assertEqual(self.stage(), "awaiting_auditor")

    def test_revised_scope_is_visible_to_the_auditor(self):
        # Критерий 2: расширенный scope_request — новая версия карточки, и аудитор
        # видит её вместе с номером версии, а не только карточку из плана.
        self.start_v2(("widget.py",))
        self.apply_blocking_feedback(kind="scope_request", message="Нужна документация",
                                     requested_paths=["docs/guide.md"])
        self.apply_resolution(resolution="revise_card", answer="Расширяю scope.",
                              card=v2_card(("widget.py", "docs/guide.md")))
        applied = self.store.apply_result(fill(self.store.next_prompt("proj-a"),
                                               files_changed=["docs/guide.md"]))
        self.assertTrue(applied["applied"])
        self.assertEqual(self.stage(), "awaiting_auditor")

        audit = self.store.next_prompt("proj-a")
        self.assertEqual(template_of(audit)["type"], "auditor_result")
        self.assertIn("docs/guide.md", audit)
        self.assertIn("widget.py", audit)
        self.assertIn("version 2", audit)
        self.assertIn("check the result against", audit)

    def test_legacy_auditor_prompt_has_no_scope_section(self):
        # Legacy v1: поля allowed_paths нет — у аудитора нет и раздела скоупа,
        # то есть промпт прежний.
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        self.store.apply_result(fill(self.store.next_prompt("proj-a")))
        self.store.apply_result(fill(self.store.next_prompt("proj-a")))
        self.assertEqual(self.stage(), "awaiting_auditor")
        audit = self.store.next_prompt("proj-a")
        self.assertNotIn("Allowed paths of this card", audit)

    def test_scope_revise_without_requested_path_is_refused(self):
        self.start_v2(("widget.py",))
        self.apply_blocking_feedback(kind="scope_request", message="Нужна документация",
                                     requested_paths=["docs/guide.md"])
        payload = self.resolution_payload(
            resolution="revise_card", answer="scope не расширяю",
            card=v2_card(("widget.py",)))
        self.assert_answer_refused(payload, "scope_request просил", ValidationError)
        self.assertEqual(self.stage(), "awaiting_feedback")
        # Шаг Reviewer жив: обычным ответом flow продолжается.
        self.apply_resolution(answer="Документацию не трогаем.")
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_scope_revise_must_preserve_old_paths_and_widen(self):
        """remark-1 аудита попытки 1: revised scope только из запрошенного пути
        (['docs/guide.md'] при прежнем ['widget.py']) отклоняется: расширение —
        строгое надмножество прежнего scope, а не его замена."""
        self.start_v2(("widget.py",))
        self.apply_blocking_feedback(kind="scope_request", message="Нужна документация",
                                     requested_paths=["docs/guide.md"])
        replaced = self.resolution_payload(
            resolution="revise_card", answer="Заменяю scope.",
            card=v2_card(("docs/guide.md",)))
        self.assert_answer_refused(replaced, "отбросила прежние пути", ValidationError)
        self.assertEqual(self.stage(), "awaiting_feedback")

        # Тот же набор без расширения (прежний путь сохранён, нового нет) — тоже отказ.
        unchanged = self.resolution_payload(
            resolution="revise_card", answer="Оставляю scope.",
            card=v2_card(("widget.py",)))
        self.assert_answer_refused(unchanged, "scope_request просил", ValidationError)

        # Надмножество прежнего с запрошенным путём принимается.
        self.apply_resolution(resolution="revise_card", answer="Расширяю scope.",
                              card=v2_card(("widget.py", "docs/guide.md")))
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_second_revise_card_is_refused(self):
        # Первая ревизия — scope (расширение paths), проходит в рамках бюджета scope
        self.start_v2(("widget.py",))
        self.apply_blocking_feedback(message="Первый вопрос")
        card_after_scope = v2_card(("widget.py", "docs/guide.md"))
        self.apply_resolution(resolution="revise_card", answer="Правлю спеку.",
                              card=card_after_scope)

        # Вторая ревизия — spec (изменение description), тоже проходит
        self.apply_blocking_feedback(message="Второй вопрос")
        card_after_spec = {**card_after_scope, "description": "Новое описание"}
        self.apply_resolution(resolution="revise_card", answer="Меняю описание.",
                              card=card_after_spec)

        # Третья ревизия — spec (изменение title), отказ: spec-бюджет исчерпан
        self.apply_blocking_feedback(message="Третий вопрос")
        payload = self.resolution_payload(
            resolution="revise_card", answer="Правлю ещё раз.",
            card={**card_after_spec, "title": "Новый заголовок"})
        self.assert_answer_refused(payload, "уже ревизилась", ValidationError)
        self.apply_resolution(answer="Второго раза не будет.")
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_card_object_only_with_revise_card(self):
        self.start_v2()
        self.apply_blocking_feedback()
        payload = self.resolution_payload(resolution="answer", card=v2_card(("widget.py",)))
        self.assert_answer_refused(payload, "revise_card", ValidationError)

    def test_resolution_choice_is_validated(self):
        self.start_v2()
        self.apply_blocking_feedback()
        payload = self.resolution_payload(resolution="maybe")
        self.assert_answer_refused(payload, "resolution", ValidationError)

    def test_physical_blocker_from_feedback_blocks_mission(self):
        self.start_v2()
        self.apply_blocking_feedback(kind="blocker", message="Нет доступа к репозиторию")
        self.apply_resolution(resolution="physical_blocker", answer="Docker не запущен")
        mission = self.store.status("proj-a")["mission"]
        self.assertEqual(mission["status"], "blocked")
        self.assertEqual(mission["stop_kind"], "physical_blocker")
        self.assertEqual(mission["stop_reason"], "Docker не запущен")
        self.assertTrue(mission["blocked"])
        # Блокер не мёртвый стоп: движок открыл шаг возобновления (Reviewer).
        step_id = mission["step_id"]
        self.assertIsNotNone(step_id)
        self.assertEqual(mission["stage"], "awaiting_feedback")
        resumed = self.store.resume("proj-a")
        self.assertEqual(resumed["status"], "active")
        self.assertEqual(resumed["step_id"], step_id)
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("Resume after a physical blocker", prompt)
        self.assertIn("physical_blocker", prompt)
        # Вариант resume answer: исполнитель продолжает ту же попытку.
        self.apply_resolution(answer="Docker запущен")
        self.assertEqual(self.stage(), "awaiting_executor")
        self.assertEqual(template_of(self.store.next_prompt("proj-a"))["attempt"], 1)
        self.assertTrue(self.apply()["applied"])
        self.assertEqual(self.stage(), "awaiting_auditor")

    def test_revise_must_keep_id_and_code_change(self):
        self.start_v2()
        self.apply_blocking_feedback()
        wrong_id = self.resolution_payload(
            resolution="revise_card", answer="x", card=v2_card(("widget.py",), card_id="card-9"))
        self.assert_answer_refused(wrong_id, "card.id", ValidationError)
        flipped = v2_card(("widget.py",))
        flipped["code_change"] = False
        wrong_type = self.resolution_payload(resolution="revise_card", answer="x", card=flipped)
        self.assert_answer_refused(wrong_type, "code_change", ValidationError)


class TestClarificationResolutions(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.start()  # legacy proposal v1, открыт шаг Executor

    def audit_clarification(self, question="Какая ветка принята?"):
        self.assertTrue(self.apply()["applied"])  # executor_result
        self.assertEqual(self.stage(), "awaiting_auditor")
        self.assertTrue(self.apply(verdict="clarification", clarification_question=question)["applied"])
        self.assertEqual(self.stage(), "awaiting_clarification")

    def test_clarification_revise_card_keeps_attempt(self):
        # card-6, критерий 3: revise_card после clarification — процессный тупик,
        # он не тратит попытку: исполнитель продолжает с тем же номером, как
        # после своего blocking feedback.
        self.audit_clarification()
        revised = {**card(), "description": "Уточнённое описание card-1"}
        payload = fill(self.store.next_prompt("proj-a"), resolution="revise_card",
                       answer="Спека уточнена.", card=revised)
        self.assertTrue(self.store.apply_result(payload)["applied"])
        self.assertEqual(self.stage(), "awaiting_executor")
        prompt = self.store.next_prompt("proj-a")
        self.assertEqual(template_of(prompt)["attempt"], 1)
        self.assertIn("| Уточнённое описание card-1", prompt)

        self.assertTrue(self.apply()["applied"])
        self.assertTrue(self.apply()["applied"])  # auditor pass
        self.assertEqual(self.stage(), "awaiting_final_acceptance")

    def test_clarification_second_revise_is_refused(self):
        self.audit_clarification()
        revised = {**card(), "description": "Уточнённое описание card-1"}
        self.assertTrue(self.store.apply_result(fill(
            self.store.next_prompt("proj-a"), resolution="revise_card",
            answer="Спека уточнена.", card=revised))["applied"])
        self.audit_clarification(question="Ещё вопрос")
        payload = fill(self.store.next_prompt("proj-a"), resolution="revise_card",
                       answer="Ещё правка.", card=revised)
        self.assert_answer_refused(payload, "уже ревизилась", ValidationError)

    def test_clarification_physical_blocker_blocks_mission(self):
        self.audit_clarification()
        payload = fill(self.store.next_prompt("proj-a"), resolution="physical_blocker",
                       answer="Нет доступа к серверу")
        self.assertTrue(self.store.apply_result(payload)["applied"])
        mission = self.store.status("proj-a")["mission"]
        self.assertEqual(mission["status"], "blocked")
        self.assertEqual(mission["stop_kind"], "physical_blocker")
        self.assertEqual(mission["stop_reason"], "Нет доступа к серверу")
        # Блокер не мёртвый стоп: шаг возобновления Reviewer открыт движком.
        self.assertEqual(mission["stage"], "awaiting_feedback")
        mission = self.store.resume("proj-a")
        self.assertEqual(mission["status"], "active")
        resume = template_of(self.store.next_prompt("proj-a"))
        self.assertTrue(self.store.apply_result(
            dict(resume, answer="Сервер доступен"))["applied"])
        # Resume: аудитор продолжает проверять тот же результат.
        self.assertEqual(self.stage(), "awaiting_auditor")
        self.assertTrue(self.apply()["applied"])
        self.assertEqual(self.stage(), "awaiting_final_acceptance")

    def test_clarification_answer_without_resolution_still_works(self):
        self.audit_clarification()
        self.assertTrue(self.apply()["applied"])  # прежний формат: только answer
        self.assertEqual(self.stage(), "awaiting_auditor")


class TestParallelFeedback(StoreTestCase):
    def test_parallel_blocking_feedback_roundtrip(self):
        self.store.create_project("Проект", f"{REPO}-proj-a", "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a", parallel=True)
        self.assertTrue(self.apply(cards=[{**card("card-1"), "depends_on": []}])["applied"])

        prompt = self.store.next_prompt("proj-a", card_id="card-1")
        template = template_of(prompt)
        payload = {key: template[key] for key in
                   ("type", "project_id", "mission_id", "step_id", "card_id", "attempt")}
        payload.update(type="executor_feedback", kind="question",
                       message="Параллельный вопрос", blocking=True)
        self.assertTrue(self.store.apply_result(payload)["applied"])

        prompt = self.store.next_prompt("proj-a", card_id="card-1")
        self.assertIn("| Параллельный вопрос", prompt)
        resolution = dict(template_of(prompt), resolution="answer", answer="Параллельный ответ.")
        self.assertTrue(self.store.apply_result(resolution)["applied"])

        prompt = self.store.next_prompt("proj-a", card_id="card-1")
        self.assertEqual(template_of(prompt)["type"], "executor_result")
        self.assertEqual(template_of(prompt)["attempt"], 1)
        self.assertIn("Параллельный ответ.", prompt)


if __name__ == "__main__":
    unittest.main()
