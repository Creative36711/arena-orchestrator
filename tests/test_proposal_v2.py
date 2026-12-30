"""Proposal v2 (карточка 2 Этапа 2): критерии миссии, поля карточек, слой 1.

Валидный v2 принимается и сохраняет поля в cards_json; карточка без
обязательного поля и непокрытый критерий отклоняются с именованной ошибкой,
а база при этом не меняется. Legacy v1 (criteria отсутствует или null)
Продолжает работать по прежним правилам.
"""

from __future__ import annotations

import json
import sqlite3
import unittest
from contextlib import closing

from arena_orchestrator.errors import ValidationError
from support import BASE, REPO, StoreTestCase, card, fill, run_cli, template_of


def v2_card(card_id="card-1", *, covers=("c1",), code_change=True, **changes):
    parsed = {
        **card(card_id, code_change=code_change),
        "covers": list(covers),
        "negative_case": "Негативный случай: критерий не выполняется — план обязан это показать",
        "allowed_paths": ["arena_orchestrator/answers.py", "tests/test_proposal_v2.py"]
        if code_change else [],
        "context_files": ["docs/process/PLAN.md"],
    }
    parsed.update(changes)
    return parsed


def mission_criteria():
    return [
        {"id": "c1", "text": "Каждая карточка объявляет обязательные поля v2"},
        {"id": "c2", "text": "Непокрытый критерий отклоняется с именованной ошибкой"},
    ]


class TestProposalV2(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")

    def start(self):
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")

    def proposal(self, cards, criteria):
        return fill(self.store.next_prompt("proj-a"), cards=cards, criteria=criteria)

    def stored_cards(self):
        with closing(sqlite3.connect(self.db)) as conn:
            row = conn.execute("SELECT cards_json FROM missions WHERE id = 'mission-a'").fetchone()
        return json.loads(row[0])

    def proposal_event_criteria(self):
        with closing(sqlite3.connect(self.db)) as conn:
            row = conn.execute(
                "SELECT details_json FROM events WHERE event_type = 'mission_proposal_applied'").fetchone()
        return json.loads(row[0]).get("criteria")

    def test_valid_v2_proposal_is_applied_and_stored(self):
        self.start()
        cards = [
            v2_card("card-1", covers=("c1",), commands=["python -m unittest test_proposal_v2"],
                    cost="низкая", risk="низкий"),
            v2_card("card-2", covers=("c2", "c1")),
        ]
        applied = self.store.apply_result(self.proposal(cards, mission_criteria()))

        self.assertTrue(applied["applied"])
        self.assertEqual(self.stage(), "awaiting_executor")
        stored = self.stored_cards()
        self.assertEqual([item["covers"] for item in stored], [["c1"], ["c2", "c1"]])
        self.assertEqual(stored[0]["negative_case"], cards[0]["negative_case"])
        self.assertEqual(stored[0]["allowed_paths"], cards[0]["allowed_paths"])
        self.assertEqual(stored[0]["context_files"], cards[0]["context_files"])
        self.assertEqual(stored[0]["commands"], ["python -m unittest test_proposal_v2"])
        self.assertEqual((stored[0]["cost"], stored[0]["risk"]), ("низкая", "низкий"))
        self.assertEqual(self.proposal_event_criteria(), mission_criteria())

    def test_missing_declared_field_is_refused_without_changes(self):
        self.start()
        incomplete = v2_card("card-1")
        del incomplete["negative_case"]
        payload = self.proposal([incomplete], mission_criteria()[:1])

        self.assert_answer_refused(payload, "negative_case", ValidationError)
        self.assertEqual(self.stage(), "mission_proposal")
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(
                conn.execute("SELECT cards_json FROM missions WHERE id = 'mission-a'").fetchone(), (None,))

    def test_uncovered_criterion_is_refused_by_name_without_changes(self):
        self.start()
        payload = self.proposal([v2_card("card-1", covers=("c1",))], mission_criteria())

        # Именованная ошибка называет непокрытый критерий c2.
        self.assert_answer_refused(payload, "c2", ValidationError)
        self.assertEqual(self.stage(), "mission_proposal")
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(
                conn.execute("SELECT cards_json FROM missions WHERE id = 'mission-a'").fetchone(), (None,))

    def test_legacy_v1_without_criteria_still_applies(self):
        self.start()
        prompt = self.store.next_prompt("proj-a")
        self.assertIsNone(template_of(prompt)["criteria"])
        self.assertIn("Optional mission criteria (proposal v2)", prompt)
        self.assertIn('"covers"', prompt)
        # Минимальная карточка v1 без полей v2 принимается как раньше.
        applied = self.store.apply_result(fill(prompt, cards=[card()]))
        self.assertTrue(applied["applied"])
        self.assertNotIn("covers", self.stored_cards()[0])


class TestReviseCardCoverage(StoreTestCase):
    """Карточка 4 Этапа 2: revise_card перепроверяет критерии миссии целиком.

    Ревизия карточки меняет covers, поэтому одного разбора новой карточки мало:
    после замены в cards_json каждый критерий миссии обязан остаться покрытым,
    а неизвестный id в covers — отказ. Проверка идёт в той же транзакции, что и
    замена cards_json, поэтому неудачная ревизия не меняет базу.
    """

    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")

    def start_v2(self, cards=None, criteria=None):
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        self.store.apply_result(fill(
            self.store.next_prompt("proj-a"),
            cards=cards or [v2_card("card-1", covers=("c1",)), v2_card("card-2", covers=("c2",))],
            criteria=criteria or mission_criteria()))
        self.assertEqual(self.stage(), "awaiting_executor")

    def open_feedback(self):
        """Executor присылает блокирующий feedback — открывается шаг Reviewer."""
        template = template_of(self.store.next_prompt("proj-a"))
        payload = {key: template[key] for key in
                   ("type", "project_id", "mission_id", "step_id", "card_id", "attempt")}
        payload.update(type="executor_feedback", kind="question",
                       message="Какой формат выхода нужен?", blocking=True)
        self.assertTrue(self.store.apply_result(payload)["applied"])
        self.assertEqual(self.stage(), "awaiting_feedback")

    def resolution(self, card):
        template = template_of(self.store.next_prompt("proj-a"))
        self.assertEqual(template["type"], "feedback_resolution")
        return dict(template, resolution="revise_card", answer="Правлю карточку.", card=card)

    def cards_in_db(self):
        with closing(sqlite3.connect(self.db)) as conn:
            row = conn.execute("SELECT cards_json FROM missions WHERE id = 'mission-a'").fetchone()
        return json.loads(row[0])

    def test_revise_card_with_unknown_criterion_is_refused(self):
        self.start_v2()
        self.open_feedback()
        payload = self.resolution(v2_card("card-1", covers=("c999",)))
        before = self.cards_in_db()

        self.assert_answer_refused(payload, "c999", ValidationError)
        self.assertEqual(self.cards_in_db(), before)
        self.assertEqual(self.stage(), "awaiting_feedback")

    def test_revise_card_with_criterion_that_does_not_exist_is_refused(self):
        # Миссия объявила только c1: covers=[c2] — такой критерий не существует.
        self.start_v2(cards=[v2_card("card-1", covers=("c1",))],
                      criteria=mission_criteria()[:1])
        self.open_feedback()
        payload = self.resolution(v2_card("card-1", covers=("c2",)))

        self.assert_answer_refused(payload, "c2", ValidationError)
        self.assertEqual(self.cards_in_db()[0]["covers"], ["c1"])
        self.assertEqual(self.stage(), "awaiting_feedback")

    def test_revise_card_that_drops_mission_coverage_is_refused(self):
        # card-1 покрывает c1, card-2 — c2. Ревизия card-1 на covers=[c2] оставила
        # бы критерий c1 без покрытия, хотя сама новая карточка валидна.
        self.start_v2()
        self.open_feedback()
        payload = self.resolution(v2_card("card-1", covers=("c2",)))
        before_status = self.store.status("proj-a")
        before = self.cards_in_db()

        self.assert_answer_refused(payload, "c1", ValidationError)
        self.assertEqual(self.cards_in_db(), before)
        self.assertEqual(self.store.status("proj-a"), before_status)
        self.assertEqual(self.stage(), "awaiting_feedback")

    def test_failed_revision_is_refused_by_validate_without_changes(self):
        self.start_v2()
        self.open_feedback()
        payload = self.resolution(v2_card("card-1", covers=("c2",)))
        before = self.cards_in_db()

        self.assert_refused(lambda: self.store.validate_result(payload), "c1", ValidationError)
        self.assertEqual(self.cards_in_db(), before)

    def test_valid_revision_is_stored_after_coverage_succeeds(self):
        self.start_v2()
        self.open_feedback()

        applied = self.store.apply_result(self.resolution(v2_card("card-1", covers=("c1", "c2"))))
        self.assertTrue(applied["applied"])
        stored = self.cards_in_db()
        self.assertEqual(stored[0]["version"], 2)
        self.assertEqual(stored[0]["covers"], ["c1", "c2"])
        self.assertEqual(stored[1]["covers"], ["c2"])
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_legacy_v1_revision_without_mission_criteria_still_works(self):
        # Legacy v1: критериев миссии нет, covers у карточек тоже — ревизия идёт
        # по прежним правилам и не требует покрытия.
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        self.store.apply_result(fill(self.store.next_prompt("proj-a"), cards=[card("card-1")]))
        self.assertEqual(self.stage(), "awaiting_executor")
        self.open_feedback()

        applied = self.store.apply_result(
            self.resolution(card("card-1", criteria=("Новое условие приёмки",))))
        self.assertTrue(applied["applied"])
        self.assertEqual(self.cards_in_db()[0]["criteria"], ["Новое условие приёмки"])
        self.assertNotIn("covers", self.cards_in_db()[0])
        self.assertEqual(self.stage(), "awaiting_executor")


class TestB0Layer1(StoreTestCase):
    """B0 слой 1 (Этап 3): бесплатная валидация плана при применении proposal.

    Покрытие критериев, negative_case и disjoint allowed_paths параллельных
    карточек проверяют TestProposalV2 и test_parallel (D-014); здесь — часть
    про оракул: объявленный список команд не может быть пустым. Отсутствие
    поля остаётся допустимым (Этап 2), пустой список — план без оракула.
    Отказ называет дефект и не меняет базу.
    """

    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")

    def proposal(self, cards):
        return fill(self.store.next_prompt("proj-a"), cards=cards,
                    criteria=mission_criteria()[:1])

    def test_empty_oracle_commands_are_refused_without_changes(self):
        payload = self.proposal([v2_card("card-1", commands=[])])

        self.assert_answer_refused(payload, "commands", ValidationError)
        self.assertEqual(self.stage(), "mission_proposal")
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(
                conn.execute("SELECT cards_json FROM missions WHERE id = 'mission-a'").fetchone(),
                (None,))
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM events"
                             " WHERE event_type = 'mission_proposal_applied'").fetchone()[0], 0)

    def test_blank_oracle_command_is_refused(self):
        self.assert_answer_refused(self.proposal([v2_card("card-1", commands=["  "])]),
                                   "commands", ValidationError)
        self.assertEqual(self.stage(), "mission_proposal")


class TestB0Rehearsal(StoreTestCase):
    """B0 слой 2 (Этап 3): запись rehearsal_result, гейты старта, петля ≤3.

    Репетиция записывается ответом ``rehearsal_result`` через обычный
    ``apply``: статусы по карточкам принятого плана (не более 5 запусков
    ready-now на base_sha во временной копии). До чистой репетиции первый
    промпт Executor не выдаётся и первый результат не принимается; любой
    blocked запрещает старт. Перевыдачи плана до старта — не более трёх и
    попытки карточек не тратят.
    """

    COMMANDS = ["python -m unittest test_changed"]

    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")
        self.start_plan("proj-a", [
            v2_card("card-1", covers=("c1",), commands=list(self.COMMANDS)),
            v2_card("card-2", covers=("c2",), commands=list(self.COMMANDS)),
        ], mission_criteria())
        self.assertEqual(self.stage(), "awaiting_executor")

    def start_plan(self, project, cards, criteria):
        mission = f"mission-{project}"
        if project != "proj-a":
            self.store.create_project("Проект", f"{REPO}-{project}", project)
        self.store.new_mission(project, "Цель", BASE, mission)
        self.store.apply_result(fill(self.store.next_prompt(project), cards=cards,
                                     criteria=criteria))
        return mission

    def rehearse(self, results, *, project="proj-a", mission=None, base_sha=BASE):
        mission = mission or f"mission-{project}"
        payload = {"type": "rehearsal_result", "project_id": project, "mission_id": mission,
                   "base_sha": base_sha, "results": results}
        return run_cli(self.db, "apply", "--json", json.dumps(payload, ensure_ascii=False))

    def ready(self, *card_ids):
        return [{"card_id": card_id, "status": "ready-now"} for card_id in card_ids]

    def events(self, event_type, mission=None):
        mission = mission or "mission-proj-a"
        with closing(sqlite3.connect(self.db)) as conn:
            rows = conn.execute(
                "SELECT details_json FROM events WHERE mission_id = ? AND event_type = ?"
                " ORDER BY id", (mission, event_type)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def test_rehearsal_result_written_before_first_prompt(self):
        result = self.rehearse(self.ready("card-1", "card-2"))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["blocked"], [])
        recorded = self.events("rehearsal_result")
        self.assertEqual(len(recorded), 1)
        self.assertEqual([item["card_id"] for item in recorded[0]["results"]],
                         ["card-1", "card-2"])
        self.assertEqual(recorded[0]["base_sha"], BASE)

        prompt = run_cli(self.db, "prompt", "--project", "proj-a")
        self.assertEqual(prompt.returncode, 0, prompt.stderr)
        self.assertIn("card-1", prompt.stdout)

    def test_missing_rehearsal_blocks_first_prompt(self):
        prompt = run_cli(self.db, "prompt", "--project", "proj-a")

        self.assertEqual(prompt.returncode, 2)
        self.assertIn("Репетиция B0 не записана", prompt.stderr)
        self.assertEqual(self.stage(), "awaiting_executor")
        self.assertEqual(self.events("rehearsal_result"), [])

    def test_blocked_rehearsal_forbids_start_until_plan_fixed(self):
        recorded = self.rehearse([
            {"card_id": "card-1", "status": "blocked", "detail": "нет инструмента X"},
            {"card_id": "card-2", "status": "ready-now"},
        ])
        self.assertEqual(recorded.returncode, 0, recorded.stderr)
        self.assertEqual(json.loads(recorded.stdout)["blocked"], ["card-1"])

        prompt = run_cli(self.db, "prompt", "--project", "proj-a")
        self.assertEqual(prompt.returncode, 2)
        self.assertIn("card-1", prompt.stderr)

        answer = fill(self.store.next_prompt("proj-a"),
                      files_changed=["arena_orchestrator/answers.py"], sha="a" * 40)
        refused = run_cli(self.db, "apply", "--json", json.dumps(answer, ensure_ascii=False))
        self.assertEqual(refused.returncode, 2)
        self.assertIn("card-1", refused.stderr)
        # Отказ гейта — не дефект ответа: карантина нет, попытка не потрачена.
        self.assertEqual(self.events("invalid_answer_detected"), [])
        self.assertEqual(self.stage(), "awaiting_executor")
        self.assertEqual(template_of(self.store.next_prompt("proj-a"))["attempt"], 1)

        # Чистая репетиция после исправления: тот же ответ теперь принимается.
        self.assertEqual(self.rehearse(self.ready("card-1", "card-2")).returncode, 0)
        applied = run_cli(self.db, "apply", "--json", json.dumps(answer, ensure_ascii=False))
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertTrue(json.loads(applied.stdout)["applied"])

    def test_status_required_for_every_card(self):
        refused = self.rehearse([{"card_id": "card-1", "status": "ready-now"}])

        self.assertEqual(refused.returncode, 2)
        self.assertIn("card-2", refused.stderr)
        self.assertEqual(self.events("rehearsal_result"), [])

    def test_base_sha_must_match_mission_base(self):
        refused = self.rehearse(self.ready("card-1", "card-2"), base_sha="f" * 40)

        self.assertEqual(refused.returncode, 2)
        self.assertIn("base_sha", refused.stderr)
        self.assertEqual(self.events("rehearsal_result"), [])

    def test_ready_now_requires_declared_oracle_commands(self):
        self.start_plan("proj-b", [
            v2_card("card-1", covers=("c1",), commands=list(self.COMMANDS)),
            v2_card("card-2", covers=("c1",)),
        ], mission_criteria()[:1])

        refused = self.rehearse(self.ready("card-1", "card-2"), project="proj-b",
                                mission="mission-proj-b")
        self.assertEqual(refused.returncode, 2)
        self.assertIn("команд оракула", refused.stderr)

        accepted = self.rehearse(
            [{"card_id": "card-1", "status": "ready-now"},
             {"card_id": "card-2", "status": "future-card-ready"}],
            project="proj-b", mission="mission-proj-b")
        self.assertEqual(accepted.returncode, 0, accepted.stderr)

    def test_at_most_five_rehearsal_runs(self):
        cards = [v2_card(f"card-{index}", covers=("c1",), commands=list(self.COMMANDS))
                 for index in range(1, 7)]
        self.start_plan("proj-c", cards, mission_criteria()[:1])
        ids = [card["id"] for card in cards]

        refused = self.rehearse(self.ready(*ids), project="proj-c", mission="mission-proj-c")
        self.assertEqual(refused.returncode, 2)
        self.assertIn("не более чем по 5", refused.stderr)

        five_runs = ([{"card_id": card_id, "status": "ready-now"} for card_id in ids[:5]]
                     + [{"card_id": ids[5], "status": "future-card-ready"}])
        accepted = self.rehearse(five_runs, project="proj-c", mission="mission-proj-c")
        self.assertEqual(accepted.returncode, 0, accepted.stderr)

    def test_rehearse_after_first_prompt_is_refused(self):
        self.assertEqual(self.rehearse(self.ready("card-1", "card-2")).returncode, 0)
        prompt = run_cli(self.db, "prompt", "--project", "proj-a")
        self.assertEqual(prompt.returncode, 0, prompt.stderr)

        refused = self.rehearse(self.ready("card-1", "card-2"))
        self.assertEqual(refused.returncode, 2)
        self.assertIn("уже стартовала", refused.stderr)

    def test_plan_revision_loop_at_most_three_without_attempts(self):
        def reproposal():
            template = template_of(self.store.next_prompt("proj-a"))
            payload = {key: template[key] for key in
                       ("project_id", "mission_id", "step_id")}
            payload.update(type="mission_proposal", goal="Та же цель", cards=[
                v2_card("card-1", covers=("c1",), commands=list(self.COMMANDS)),
                v2_card("card-2", covers=("c2",), commands=list(self.COMMANDS)),
            ], criteria=mission_criteria())
            return run_cli(self.db, "apply", "--json",
                           json.dumps(payload, ensure_ascii=False))

        for _ in range(3):
            result = reproposal()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)["applied"])

        refused = reproposal()
        self.assertEqual(refused.returncode, 2)
        self.assertIn("исчерпан", refused.stderr)
        # Лимит петли — не дефект ответа: карантина нет, попытка карточки цела.
        self.assertEqual(self.events("invalid_answer_detected"), [])
        self.assertEqual(len(self.events("mission_proposal_applied")), 4)
        template = template_of(self.store.next_prompt("proj-a"))
        self.assertEqual((template["card_id"], template["attempt"]), ("card-1", 1))


if __name__ == "__main__":
    unittest.main()
