"""Карточка 7 Этапа 2: blocked и resume (D-7), перевыдача плана до старта работ.

physical_blocker переводит миссию в blocked с причиной: ответы не принимаются,
промпты не выдаются, открытый шаг и счётчики заморожены. Resume владельца
продолжает тот же шаг. Исчерпание лимита разъяснений — тоже blocked, а не stop.
Новый proposal допустим только до первого промпта Executor: выдача первого
промпта записывается в журнал (``prompt_issued``), и с этого момента — даже
если ответ Executor ещё не принят — план перевыдать уже нельзя.
"""

from __future__ import annotations

import hashlib
import unittest

from arena_orchestrator.errors import StateError
from support import BASE, REPO, StoreTestCase, card, dump, fill, template_of
from test_feedback_channel import FeedbackCase


def executor_payload(step_id, card_id="card-1", attempt=1):
    return {
        "type": "executor_result", "project_id": "proj-a", "mission_id": "mission-a",
        "step_id": step_id, "card_id": card_id, "attempt": attempt,
        "summary": "Готово", "files_changed": ["widget.py"],
        "sha": hashlib.sha1(step_id.encode()).hexdigest(), "branch": "work", "pushed": True,
    }


class TestBlockedRefusals(FeedbackCase):
    def block_via_feedback(self):
        self.apply_blocking_feedback(kind="blocker", message="Нет доступа к репозиторию")
        self.apply_resolution(resolution="physical_blocker", answer="Docker не запущен")

    def test_blocked_mission_issues_no_prompt(self):
        self.start_v2()
        self.block_via_feedback()
        self.assert_refused(lambda: self.store.next_prompt("proj-a"), "заблокирована", StateError)
        self.assert_refused(lambda: self.store.handoff_prompt("proj-a"), "заблокирована", StateError)

    def test_blocked_mission_refuses_answers_and_validation(self):
        self.start_v2()
        self.block_via_feedback()
        step_id = self.store.status("proj-a")["mission"]["step_id"]
        payload = executor_payload(step_id)
        self.assert_answer_refused(payload, "заблокирована", StateError)
        self.assert_refused(lambda: self.store.validate_result(payload), "заблокирована", StateError)

    def test_resume_continues_same_step_with_counters_kept(self):
        self.start_v2()
        self.block_via_feedback()
        mission = self.store.status("proj-a")["mission"]
        step_id = mission["step_id"]
        # Движок сам открыл шаг возобновления — шаг Reviewer, а не замороженный
        # шаг исполнителя (card-6, критерии 1 и 5).
        self.assertEqual(mission["stage"], "awaiting_feedback")
        self.assertEqual(mission["role"], "reviewer")
        resumed = self.store.resume("proj-a")
        self.assertEqual((resumed["status"], resumed["step_id"]), ("active", step_id))
        self.assertNotIn("stop_kind", resumed)
        prompt = self.store.next_prompt("proj-a")
        self.assertEqual(template_of(prompt)["step_id"], step_id)
        self.assertEqual(template_of(prompt)["attempt"], 1)
        # Вариант resume answer: исполнитель продолжает ту же попытку.
        self.apply_resolution()
        self.assertEqual(self.stage(), "awaiting_executor")
        continued = template_of(self.store.next_prompt("proj-a"))
        self.assertEqual(continued["attempt"], 1)
        self.assertTrue(self.store.apply_result(executor_payload(continued["step_id"]))["applied"])
        self.assertEqual(self.stage(), "awaiting_auditor")

    def test_second_mission_and_pause_refused_while_blocked(self):
        self.start_v2()
        self.block_via_feedback()
        self.assert_refused(lambda: self.store.new_mission("proj-a", "Ещё цель", BASE),
                            "активн", StateError)
        self.assert_refused(lambda: self.store.pause("proj-a"), "заблокирована", StateError)

    def test_resume_after_unblock_is_refused(self):
        self.start_v2()
        self.block_via_feedback()
        self.store.resume("proj-a")
        self.assert_refused(lambda: self.store.resume("proj-a"), "не приостановлена", StateError)

    def test_stop_still_works_on_blocked_mission(self):
        self.start_v2()
        self.block_via_feedback()
        stopped = self.store.stop_mission("proj-a", "Владелец остановил")
        self.assertEqual((stopped["status"], stopped["stop_kind"]), ("stopped", "owner"))


class TestClarificationLimitBlocks(StoreTestCase):
    def test_exhausted_clarifications_block_then_resume_answers_last_question(self):
        self.start()
        self.assertTrue(self.apply()["applied"])  # executor_result попытки 1
        for number in range(3):
            self.assertTrue(self.apply(
                verdict="clarification", clarification_question=f"Вопрос {number + 1}?")["applied"])
            self.assertEqual(self.stage(), "awaiting_clarification")
            self.assertTrue(self.apply()["applied"])  # ответ Reviewer
        applied = self.apply(verdict="clarification", clarification_question="Последний вопрос?")
        self.assertEqual((applied["status"], applied["stop_kind"]), ("blocked", "clarifications_exhausted"))
        mission = self.store.status("proj-a")["mission"]
        self.assertEqual(mission["stage"], "awaiting_clarification")
        self.assertIn("Последний вопрос?", self.store.resume("proj-a") and
                      self.store.next_prompt("proj-a"))
        self.assertTrue(self.apply()["applied"])
        self.assertEqual(self.stage(), "awaiting_auditor")
        self.assertTrue(self.apply()["applied"])
        self.assertEqual(self.stage(), "awaiting_final_acceptance")


class TestReproposal(FeedbackCase):
    def proposal_payload(self, step_id, description="Перевыданное описание", goal="Новая цель"):
        return {
            "type": "mission_proposal", "project_id": "proj-a", "mission_id": "mission-a",
            "step_id": step_id, "goal": goal,
            "cards": [{**card(), "description": description}],
        }

    def test_reproposal_before_first_executor_prompt_replaces_plan(self):
        # Граница переиздания — выданный промпт, а не принятый ответ: пока
        # start_v2() ещё не вызвал выдачу, план перевыдать можно (принятие
        # proposal само выдаёт первый executor-промпт нового плана).
        self.start_v2(issue=False)
        step_id = self.store.status("proj-a")["mission"]["step_id"]
        applied = self.store.apply_result(self.proposal_payload(step_id))
        self.assertTrue(applied["applied"])
        self.assertEqual(self.stage(), "awaiting_executor")
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("| Перевыданное описание", prompt)
        self.assertIn("| Новая цель", prompt)
        self.assertEqual(template_of(prompt)["attempt"], 1)

    def test_reproposal_after_first_prompt_issued_is_refused_and_preserves_state(self):
        # Регрессия по замечанию аудитора (критерий 5): окно «промпт выдан,
        # ответ ещё не принят» — proposal отказывается в apply и validate,
        # состояние базы без изменений. start_v2() уже выдала промпт всем
        # карточкам плана (issue_prompt); шаг всё ещё открыт с прежним планом.
        self.start_v2()
        step_id = self.store.status("proj-a")["mission"]["step_id"]
        payload = self.proposal_payload(step_id)
        before = dump(self.db)
        self.assert_answer_refused(payload, "mission_proposal", StateError)
        self.assert_refused(lambda: self.store.validate_result(payload), "mission_proposal", StateError)
        self.assertEqual(dump(self.db), before)
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_reproposal_after_handoff_issuance_is_refused(self):
        # Выдача через карточку владельца (handoff_prompt) — та же граница:
        # первый выданный промпт фиксируется в журнале и без issue_prompt.
        self.start_v2(issue=False)
        handoff = self.store.handoff_prompt("proj-a")
        self.assertEqual(template_of(handoff["prompt"])["type"], "executor_result")
        step_id = self.store.status("proj-a")["mission"]["step_id"]
        payload = self.proposal_payload(step_id)
        before = dump(self.db)
        self.assert_answer_refused(payload, "mission_proposal", StateError)
        self.assert_refused(lambda: self.store.validate_result(payload), "mission_proposal", StateError)
        self.assertEqual(dump(self.db), before)

    def test_reproposal_after_executor_result_is_refused(self):
        self.start_v2()
        self.assertTrue(self.apply()["applied"])  # первый ответ Executor принят
        step_id = self.store.status("proj-a")["mission"]["step_id"]
        self.assert_answer_refused(self.proposal_payload(step_id), "mission_proposal", StateError)

    def test_reproposal_after_feedback_answer_is_refused(self):
        self.start_v2()
        self.apply_blocking_feedback(message="Заметка", blocking=False)
        step_id = self.store.status("proj-a")["mission"]["step_id"]
        payload = self.proposal_payload(step_id)
        self.assert_answer_refused(payload, "mission_proposal", StateError)

    def test_reproposal_after_answer_refused_in_validation_too(self):
        self.start_v2()
        self.assertTrue(self.apply()["applied"])
        step_id = self.store.status("proj-a")["mission"]["step_id"]
        self.assert_refused(lambda: self.store.validate_result(self.proposal_payload(step_id)),
                            "mission_proposal", StateError)


class TestParallelBlockedAndReproposal(StoreTestCase):
    def start_parallel(self, cards):
        self.store.create_project("Проект", f"{REPO}-proj-a", "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a", parallel=True)
        self.assertTrue(self.apply(cards=cards)["applied"])

    def test_parallel_reproposal_replaces_open_steps(self):
        self.start_parallel([{**card("a"), "depends_on": []}, {**card("b"), "depends_on": []}])
        open_steps = self.store.status("proj-a")["mission"]["open_steps"]
        step_id = open_steps[0]["step_id"]
        payload = {
            "type": "mission_proposal", "project_id": "proj-a", "mission_id": "mission-a",
            "step_id": step_id, "goal": "Новый план",
            "cards": [{**card("x"), "depends_on": []}],
        }
        self.assertTrue(self.store.apply_result(payload)["applied"])
        mission = self.store.status("proj-a")["mission"]
        self.assertEqual([entry["card_id"] for entry in mission["open_steps"]], ["x"])
        self.assertIn("| Описание x", self.store.next_prompt("proj-a", card_id="x"))

    def test_parallel_physical_blocker_freezes_whole_mission(self):
        self.start_parallel([{**card("a"), "depends_on": []}, {**card("b"), "depends_on": []}])
        prompt_a = self.store.next_prompt("proj-a", card_id="a")
        template = template_of(prompt_a)
        feedback = {key: template[key] for key in
                    ("type", "project_id", "mission_id", "step_id", "card_id", "attempt")}
        feedback.update(type="executor_feedback", kind="blocker",
                        message="Нет сети", blocking=True)
        self.assertTrue(self.store.apply_result(feedback)["applied"])
        resolution = dict(template_of(self.store.next_prompt("proj-a", card_id="a")),
                          resolution="physical_blocker", answer="Кабель отключён")
        self.assertTrue(self.store.apply_result(resolution)["applied"])

        mission = self.store.status("proj-a")["mission"]
        self.assertEqual((mission["status"], mission["stop_kind"]), ("blocked", "physical_blocker"))
        self.assertEqual({entry["card_id"] for entry in mission["open_steps"]}, {"a", "b"})
        with self.assertRaises(StateError):
            self.store.next_prompt("proj-a", card_id="b")

        self.assertEqual(self.store.resume("proj-a")["status"], "active")
        self.assertTrue(self.store.next_prompt("proj-a", card_id="b"))
        resume = template_of(self.store.next_prompt("proj-a", card_id="a"))
        self.assertEqual((resume["type"], resume["attempt"]), ("feedback_resolution", 1))
        self.assertIn("Resume after a physical blocker", self.store.next_prompt("proj-a", card_id="a"))
        # Resume тем же шагом: карточка a продолжает ту же попытку.
        self.assertTrue(self.store.apply_result(
            dict(resume, resolution="answer", answer="Кабель вернули"))["applied"])
        continued = template_of(self.store.next_prompt("proj-a", card_id="a"))
        self.assertEqual((continued["type"], continued["attempt"]), ("executor_result", 1))


if __name__ == "__main__":
    unittest.main()
