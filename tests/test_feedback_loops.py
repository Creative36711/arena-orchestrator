"""card-6: петли обратной связи — physical_blocker, шаг возобновления и учёт попыток.

Каждый критерий карточки проверяется отдельно, вместе с отрицательным случаем:

1. physical_blocker переводит миссию в возобновляемое состояние (blocked) и сам
   открывает шаг возобновления; без блокера такого шага нет.
2. Процессные тупики не расходуют счётчик попыток; обычный rework аудитора —
   расходует (счётчик не сломан).
3. Тупик, поднятый аудитором (clarification + revise_card), тоже не тратит
   попытку: исполнитель продолжает с тем же номером.
4. physical_blocker — только недоступный внешний ресурс или противоречие,
   неразрешимое ответом и новой версией карточки; тупик процесса закрывать им
   нельзя, пока бюджет ревизий цел.
5. Блокер — не мёртвый стоп: движок сам открывает шаг Reviewer с вариантами
   resume, и повторный блокер оставляет миссию blocked, а не stopped.
6. Со второй попытки исполнитель выполняет все критерии текущей версии
   карточки, а не только замечания аудитора; summary критерии не упоминает,
   checks_run отчитывается строкой на критерий и на находку.
7. Повтор принятого ответа с revise_card распознаётся как дубль (код 0), а
   изменённый ответ дублем не считается.
"""

from __future__ import annotations

import json
import unittest

from arena_orchestrator.errors import StateError, ValidationError
from support import StoreTestCase, card, fill, run_cli, template_of
from test_feedback_channel import FeedbackCase, v2_card


class LoopsCase(FeedbackCase):
    """v2-карточка card-1 (allowed_paths: widget.py) и выданный промпт Executor."""

    def resolution(self, **changes):
        template = template_of(self.store.next_prompt("proj-a"))
        self.assertEqual(template["type"], "feedback_resolution")
        return {**template, **changes}

    def apply_physical_blocker(self, reason="Docker не запущен"):
        self.apply_blocking_feedback(kind="blocker", message="Нет доступа к репозиторию")
        self.apply_resolution(resolution="physical_blocker", answer=reason)

    def mission(self):
        return self.store.status("proj-a")["mission"]

    def attempt(self):
        return template_of(self.store.next_prompt("proj-a"))["attempt"]


class TestCriterion1ResumableState(LoopsCase):
    def test_physical_blocker_blocks_mission_and_opens_resume_step(self):
        self.start_v2()
        self.apply_physical_blocker(reason="Сервер сборки недоступен")
        mission = self.mission()
        self.assertEqual(mission["status"], "blocked")
        self.assertEqual(mission["stop_kind"], "physical_blocker")
        self.assertEqual(mission["stop_reason"], "Сервер сборки недоступен")
        self.assertTrue(mission["blocked"])
        # Авто-шаг возобновления открыт: это шаг Reviewer, а не закрытый шаг.
        self.assertEqual((mission["stage"], mission["role"]), ("awaiting_feedback", "reviewer"))
        self.assertIsNotNone(mission["step_id"])
        resumed = self.store.resume("proj-a")
        self.assertEqual((resumed["status"], resumed["step_id"]), ("active", mission["step_id"]))

    def test_answer_without_blocker_keeps_mission_active_and_creates_no_resume_step(self):
        self.start_v2()
        self.apply_blocking_feedback(kind="question", message="Какой формат выхода?")
        self.apply_resolution(answer="Формат — как в описании")
        mission = self.mission()
        self.assertEqual(mission["status"], "active")
        self.assertEqual(mission["stage"], "awaiting_executor")
        self.assertNotIn("stop_kind", mission)
        self.assertNotIn("Resume after a physical blocker",
                         self.store.next_prompt("proj-a"))


class TestCriterion2DeadlockKeepsAttempt(LoopsCase):
    def test_two_process_deadlocks_do_not_spend_the_attempt(self):
        self.start_v2()
        self.assertEqual(self.attempt(), 1)
        for message in ("Какой формат выхода нужен?", "Где пример вывода?"):
            self.apply_blocking_feedback(kind="question", message=message)
            self.apply_resolution(answer="Формат — как в описании")
            self.assertEqual(self.stage(), "awaiting_executor")
            self.assertEqual(self.attempt(), 1)

    def test_auditor_rework_still_spends_the_attempt(self):
        # Отрицательный случай: счётчик не сломан — обычная переделка тратит попытку.
        self.start_v2()
        self.assertTrue(self.apply()["applied"])
        self.apply(verdict="rework", remarks=["Дефект вывода"])
        self.assertEqual(self.attempt(), 2)


class TestCriterion3AuditorDeadlockKeepsAttempt(StoreTestCase):
    """Тупик, поднятый аудитором: clarification + revise_card попытку не тратит."""

    def start_clarification(self, question="Какая ветка принята?"):
        self.start()
        self.assertTrue(self.apply()["applied"])  # executor_result
        self.assertTrue(self.apply(verdict="clarification",
                                   clarification_question=question)["applied"])
        self.assertEqual(self.stage(), "awaiting_clarification")

    def revise(self, description="Уточнённое описание card-1", answer="Спека уточнена."):
        revised = {**card(), "description": description}
        return self.store.apply_result(fill(
            self.store.next_prompt("proj-a"), resolution="revise_card", answer=answer, card=revised))

    def attempt(self):
        return template_of(self.store.next_prompt("proj-a"))["attempt"]

    def test_clarification_revise_continues_with_the_same_attempt(self):
        self.start_clarification()
        self.assertTrue(self.revise()["applied"])
        self.assertEqual(self.stage(), "awaiting_executor")
        self.assertEqual(self.attempt(), 1)
        self.assertIn("| Уточнённое описание card-1", self.store.next_prompt("proj-a"))
        # Работа продолжается: результат той же попытки доходит до приёмки.
        self.assertTrue(self.apply()["applied"])
        self.assertTrue(self.apply()["applied"])
        self.assertEqual(self.stage(), "awaiting_final_acceptance")

    def test_auditor_rework_after_clarification_still_spends_the_attempt(self):
        # Отрицательный случай: после ответа Reviewer проверка продолжается и
        # обычный rework аудитора попытку тратит — счётчик не заморожен.
        self.start_clarification()
        self.assertTrue(self.store.apply_result(fill(
            self.store.next_prompt("proj-a")))["applied"])  # answer по умолчанию
        self.assertEqual(self.stage(), "awaiting_auditor")
        self.apply(verdict="rework", remarks=["Дефект вывода"])
        self.assertEqual(self.attempt(), 2)


class TestCriterion4NarrowPhysicalBlocker(LoopsCase):
    def test_feedback_prompt_narrows_the_definition(self):
        self.start_v2()
        self.apply_blocking_feedback(kind="question", message="Какой формат выхода?")
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("an external resource is", prompt)
        self.assertIn("cannot remove either by an answer or by a new version of the card", prompt)
        self.assertIn("never a physical", prompt)
        self.assertNotIn("the work cannot proceed for a physical reason", prompt)

    def test_process_deadlock_cannot_be_closed_as_a_physical_blocker(self):
        self.start_v2()
        self.apply_blocking_feedback(kind="spec_conflict", message="Спека противоречит цели")
        payload = self.resolution(resolution="physical_blocker", answer="Противоречие в спеке")
        self.assert_answer_refused(payload, "answer или revise_card", ValidationError)
        # База не тронута: миссия всё ещё ждёт ответа Reviewer, блокера нет.
        self.assertEqual((self.mission()["status"], self.mission()["stage"]),
                         ("active", "awaiting_feedback"))

    def test_external_blocker_is_still_accepted(self):
        # Отрицательный случай: сужение не запрещает законную эскалацию по
        # внешнему ресурсу — её по-прежнему принимают.
        self.start_v2()
        self.apply_blocking_feedback(kind="blocker", message="Нет доступа к сети")
        self.apply_resolution(resolution="physical_blocker", answer="Сеть недоступна")
        self.assertEqual(self.mission()["status"], "blocked")


class TestCriterion5ResumeStep(LoopsCase):
    def test_resume_step_lists_variants_and_continues_the_interrupted_step(self):
        self.start_v2()
        self.apply_physical_blocker()
        self.store.resume("proj-a")
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("Resume after a physical blocker", prompt)
        for variant in ('"answer"', '"revise_card"', '"physical_blocker"'):
            self.assertIn(variant, prompt)
        self.apply_resolution(answer="Docker запущен")
        self.assertEqual(self.stage(), "awaiting_executor")
        self.assertEqual(self.attempt(), 1)
        self.assertTrue(self.apply()["applied"])
        self.assertEqual(self.stage(), "awaiting_auditor")

    def test_resume_revise_card_keeps_the_attempt(self):
        self.start_v2()
        self.apply_physical_blocker()
        self.store.resume("proj-a")
        payload = self.resolution(resolution="revise_card", answer="Спека уточнена блокером",
                                  card={**v2_card(("widget.py",)),
                                        "description": "Описание после блокера"})
        self.assertTrue(self.store.apply_result(payload)["applied"])
        self.assertEqual(self.stage(), "awaiting_executor")
        self.assertEqual(self.attempt(), 1)
        self.assertIn("| Описание после блокера", self.store.next_prompt("proj-a"))

    def test_persisting_blocker_keeps_mission_blocked_instead_of_stopping(self):
        # Отрицательный случай: повторный блокер — снова blocked с новым шагом
        # возобновления, а не терминальный stop и не мёртвый стоп.
        self.start_v2()
        self.apply_physical_blocker()
        first = self.mission()["step_id"]
        self.store.resume("proj-a")
        self.apply_resolution(resolution="physical_blocker", answer="Сеть всё ещё недоступна")
        mission = self.mission()
        self.assertEqual((mission["status"], mission["stage"]), ("blocked", "awaiting_feedback"))
        self.assertNotEqual(mission["step_id"], first)
        self.assertEqual(self.store.resume("proj-a")["status"], "active")


class TestCriterion6FullCardFromAttempt2(LoopsCase):
    def test_attempt2_prompt_demands_every_criterion_and_checks_run_lines(self):
        self.start_v2()
        self.assertNotIn("Claim-freeze", self.store.next_prompt("proj-a"))
        self.assertTrue(self.apply()["applied"])
        self.apply(verdict="rework", remarks=["Дефект вывода"])
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("Claim-freeze (attempt 2)", prompt)
        self.assertIn("fulfils every criterion of the current version", prompt)
        self.assertIn('"checks_run" carries one line per criterion of the current version', prompt)
        self.assertIn("one line per blocking finding of the auditor", prompt)
        self.assertIn('do not mention the criteria in "summary" at all', prompt)
        self.assertNotIn("fix only the auditor's remarks", prompt)
        self.assertNotIn("fix the findings; it does not", prompt)

    def test_revised_card_shows_all_its_criteria_under_the_freeze(self):
        # После revise_card критерии текущей версии шире замечаний: промпт
        # печатает их все и требует выполнить каждый.
        self.start_v2()
        self.assertTrue(self.apply()["applied"])
        self.apply(verdict="rework", remarks=["Дефект вывода"])
        self.apply_blocking_feedback(kind="spec_conflict", message="Критерий противоречит цели")
        wider = {**v2_card(("widget.py",)),
                 "criteria": ["greet() возвращает «Привет»", "greet() не падает на пустом вводе"]}
        self.assertTrue(self.store.apply_result(
            self.resolution(resolution="revise_card", answer="Критерий добавлен",
                            card=wider))["applied"])
        prompt = self.store.next_prompt("proj-a")
        self.assertEqual(self.attempt(), 2)
        self.assertIn("greet() не падает на пустом вводе", prompt)
        self.assertIn("fulfils every criterion of the current version", prompt)

    def test_summary_still_cannot_mention_criteria_from_attempt2(self):
        self.start_v2()
        self.assertTrue(self.apply()["applied"])
        self.apply(verdict="rework", remarks=["Дефект вывода"])
        self.assert_answer_refused(
            self.answer(summary="Критерий теперь означает любой непустой вывод"),
            "claim-freeze", ValidationError)


class TestCriterion4ClarificationPrompt(StoreTestCase):
    """Та же узкая формулировка — в промпте clarification (у аудитора)."""

    def test_clarification_prompt_narrows_the_definition(self):
        self.start()
        self.assertTrue(self.apply()["applied"])
        self.assertTrue(self.apply(verdict="clarification",
                                   clarification_question="Какая ветка принята?")["applied"])
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("an external resource is", prompt)
        self.assertIn("cannot remove either by an answer or by a new version of the card", prompt)
        self.assertIn("never a physical", prompt)


class TestCriterion7RepeatOfReviseAnswer(LoopsCase):
    def accept_revise_answer(self):
        self.start_v2()
        self.apply_blocking_feedback(kind="spec_conflict", message="Спека противоречит цели")
        payload = self.resolution(resolution="revise_card", answer="Спека уточнена",
                                  card={**v2_card(("widget.py",)),
                                        "description": "Описание после ревизии"})
        self.assertTrue(self.store.apply_result(payload)["applied"])
        self.assertEqual(self.stage(), "awaiting_executor")
        return payload

    def test_repeat_is_a_duplicate_with_code_zero(self):
        payload = self.accept_revise_answer()
        repeated = self.store.apply_result(payload)
        self.assertEqual((repeated["applied"], repeated["duplicate"]), (False, True))
        # Через команду повтор — тот же дубль с кодом 0, а не отказ «устарел».
        done = run_cli(self.db, "apply", "--json", json.dumps(payload, ensure_ascii=False))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("повтор", done.stdout.lower())
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_changed_answer_is_not_a_duplicate(self):
        # Отрицательный случай: изменённый ответ дублем не считается.
        payload = self.accept_revise_answer()
        changed = {**payload, "answer": "Спека уточнена иначе"}
        self.assert_refused(lambda: self.store.apply_result(changed), "устарел", StateError)


if __name__ == "__main__":
    unittest.main()
