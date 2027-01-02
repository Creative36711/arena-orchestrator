"""Карточка 9 Этапа 2: claim-freeze lite и необязательные поля проверок (D-11).

Со второй попытки промпт аудитора фокусируется на закрытии прежних замечаний
и регрессии по критериям (валидация та же). executor_result принимает
необязательные checks_run/checks_seconds: телеметрия без гейтинга, хранится
в истории; отрицательные и нецелые секунды отклоняются.

Этап 3 (card-checks-arbiter): строгий режим со второй попытки у proposal
v2-карточек — rework аудитора обязан нести структурированные
blocking_findings, критерии заморожены для summary исполнителя, а спор
Executor<->Auditor решает Arbiter (UPHOLD_EXECUTOR / UPHOLD_AUDITOR /
BAD_SPEC; BAD_SPEC уходит в revise_card без траты попытки).
"""

from __future__ import annotations

import unittest

from arena_orchestrator.errors import ValidationError
from arena_orchestrator.store import _add_event
from support import BASE, REPO, StoreTestCase, card, fill, template_of
from test_proposal_v2 import mission_criteria, v2_card


class TestChecksFields(StoreTestCase):
    def executor_event(self):
        return next(event for event in self.store.history("proj-a")
                    if event["event_type"] == "executor_result_applied")

    def test_template_carries_optional_checks_fields(self):
        self.start()
        template = template_of(self.store.next_prompt("proj-a"))
        self.assertEqual(template["checks_run"], [])
        self.assertEqual(template["checks_seconds"], 0)

    def test_checks_are_stored_in_answer_and_event_details(self):
        self.start()
        applied = self.apply(checks_run=["pytest -q", "ruff check ."], checks_seconds=42)
        self.assertTrue(applied["applied"])
        self.assertEqual(self.stage(), "awaiting_auditor")
        details = self.executor_event()["details"]
        self.assertEqual(details["checks_run"], ["pytest -q", "ruff check ."])
        self.assertEqual(details["checks_seconds"], 42)
        import json
        with self.store._read() as conn:
            row = conn.execute("SELECT payload_json FROM answers ORDER BY rowid DESC LIMIT 1").fetchone()
        answer = json.loads(row["payload_json"])
        self.assertEqual(answer["checks_run"], ["pytest -q", "ruff check ."])
        self.assertEqual(answer["checks_seconds"], 42)

    def test_checks_absent_still_applies(self):
        self.start()
        payload = self.answer()
        del payload["checks_run"], payload["checks_seconds"]
        self.assertTrue(self.store.apply_result(payload)["applied"])
        details = self.executor_event()["details"]
        self.assertNotIn("checks_run", details)
        self.assertNotIn("checks_seconds", details)

    def test_checks_null_treated_as_absent(self):
        self.start()
        payload = self.answer(checks_run=None, checks_seconds=None)
        self.assertTrue(self.store.apply_result(payload)["applied"])
        self.assertNotIn("checks_run", self.executor_event()["details"])

    def test_negative_checks_seconds_refused(self):
        self.start()
        payload = self.answer(checks_seconds=-1)
        self.assert_answer_refused(payload, "checks_seconds", ValidationError)
        self.assert_refused(lambda: self.store.validate_result(payload),
                            "checks_seconds", ValidationError)

    def test_non_integer_checks_seconds_refused(self):
        self.start()
        for value in (True, "5", 1.5, [5]):
            with self.subTest(value=value):
                self.assert_answer_refused(self.answer(checks_seconds=value),
                                           "checks_seconds", ValidationError)

    def test_checks_run_must_be_list_of_strings(self):
        self.start()
        for value in ("pytest -q", [1], [""]):
            with self.subTest(value=value):
                self.assert_answer_refused(self.answer(checks_run=value),
                                           "checks_run", ValidationError)

    def test_checks_do_not_gate_acceptance(self):
        self.start()
        self.apply(checks_run=["pytest -q"], checks_seconds=7)
        # Аудитор по-прежнему вправе вернуть rework — проверки не гейтят.
        self.apply(verdict="rework", remarks=["Не то"])
        self.assertEqual(self.stage(), "awaiting_executor")
        self.apply(checks_run=[], checks_seconds=0)
        self.apply()
        self.assertTrue(self.apply()["applied"])
        self.assertEqual(self.store.status("proj-a")["mission"]["status"], "completed")

    def test_text_card_accepts_checks_fields(self):
        self.start(cards=[card("text", code_change=False)])
        self.apply(checks_run=["вычитал"], checks_seconds=3)
        details = self.executor_event()["details"]
        self.assertEqual((details["checks_run"], details["checks_seconds"]), (["вычитал"], 3))


class TestOracleCommands(StoreTestCase):
    """Критерий 3: регрессия называется oracle-командами, без внешнего аудита.

    Карточка v2 объявляет ``commands``; аудитор видит их как проверки, а со
    второй попытки claim-freeze прямо требует прогнать их снова. Никакого
    отдельного аудита уровня миссии (Этап 3) при этом не появляется.
    """

    COMMANDS = ["python -m unittest test_changed", "ruff check ."]
    ALLOWED = "arena_orchestrator/answers.py"

    def start_v2(self, commands=None):
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        changes = {} if commands is None else {"commands": list(commands)}
        self.store.apply_result(fill(self.store.next_prompt("proj-a"),
                                     cards=[v2_card(**changes)],
                                     criteria=mission_criteria()[:1]))
        # B0 слой 2 (гейт ядра): чистая репетиция открывает старт миссии.
        with self.store._write() as conn:
            _add_event(conn, "proj-a", "mission-a", "rehearsal_result",
                       "awaiting_executor", "awaiting_executor",
                       {"base_sha": BASE,
                        "results": [{"card_id": "card-1", "status": "ready-now", "ran": True,
                                     "detail": "oracle зелён на base_sha и после пробной правки"}],
                        "blocked": []})

    def test_auditor_prompt_lists_declared_oracle_commands(self):
        self.start_v2(self.COMMANDS)
        self.apply(files_changed=[self.ALLOWED])
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("Declared oracle commands of this card (proposal v2)", prompt)
        for command in self.COMMANDS:
            self.assertIn(f"- {command}", prompt)
        # Аудит остаётся пошаговым: отдельного аудита миссии в промпте нет.
        self.assertNotIn("phase audit", prompt)

    def test_second_attempt_focus_reruns_the_oracle_commands(self):
        self.start_v2(self.COMMANDS)
        self.apply(files_changed=[self.ALLOWED])
        self.apply(verdict="rework", remarks=["Шаг не воспроизводится"])
        self.apply(files_changed=[self.ALLOWED])
        prompt = self.store.next_prompt("proj-a")
        focus = prompt.split("This is attempt 2 of this card. Focus now:")[1]
        self.assertIn("close every prior remark (remark-1)", focus)
        self.assertIn("run the declared oracle commands again:", focus)
        for command in self.COMMANDS:
            self.assertIn(f"  - {command}", focus)
        self.assertEqual(self.store.status("proj-a")["mission"]["stage"], "awaiting_auditor")

    def test_card_without_commands_keeps_the_plain_regression_line(self):
        # B0 критерий 1: у v2-карточки без commands proposal отклоняется, поэтому
        # запасная строка живёт только у legacy v1-карточек (поля oracle нет).
        self.start()
        self.apply(files_changed=[self.ALLOWED])
        self.apply(verdict="rework", remarks=["Шаг не воспроизводится"])
        self.apply(files_changed=[self.ALLOWED])
        prompt = self.store.next_prompt("proj-a")
        self.assertNotIn("Declared oracle commands", prompt)
        self.assertNotIn("run the declared oracle commands again", prompt)
        self.assertIn("regression: re-check every criterion of this card", prompt)


class TestClaimFreeze(StoreTestCase):
    def reach_auditor(self, verdict_changes=None):
        self.apply()
        return self.store.next_prompt("proj-a")

    def test_first_attempt_prompt_has_no_focus_section(self):
        self.start()
        prompt = self.reach_auditor()
        self.assertNotIn("regression:", prompt)
        self.assertNotIn("Focus now", prompt)

    def test_second_attempt_prompt_names_remarks_and_regression(self):
        self.start()
        self.apply()
        self.apply(verdict="rework", remarks=["Дефект вывода"])
        self.apply()  # исполнитель, попытка 2
        prompt = self.store.next_prompt("proj-a")
        collapsed = " ".join(prompt.split())
        self.assertIn("This is attempt 2", collapsed)
        self.assertIn("close every prior remark (remark-1)", collapsed)
        self.assertIn("regression: re-check every criterion of this card", collapsed)
        self.assertIn("remark-1 (attempt 1):", prompt)
        self.assertIn("Дефект вывода", prompt)

    def test_third_attempt_still_names_every_remark(self):
        # Критерий 3: «со второй попытки» — это любая попытка >=2, а не только вторая.
        self.start()
        self.apply()
        self.apply(verdict="rework", remarks=["Дефект A"])
        self.apply()
        self.apply(verdict="rework", remarks=["Дефект B"])
        self.apply()
        prompt = self.store.next_prompt("proj-a")
        collapsed = " ".join(prompt.split())
        self.assertIn("This is attempt 3", collapsed)
        self.assertIn("close every prior remark (remark-1, remark-2)", collapsed)
        self.assertIn("regression: re-check every criterion of this card", collapsed)
        # Прежние замечания названы по одному, с номером попытки.
        self.assertIn("remark-1 (attempt 1):", prompt)
        self.assertIn("remark-2 (attempt 2):", prompt)
        # Внешнего аудита уровня миссии (Этап 3) раздел не добавляет: меняется
        # только текст промпта, шаги и роли прежние.
        self.assertNotIn("phase audit", collapsed.lower())
        self.assertEqual(self.store.status("proj-a")["mission"]["stage"], "awaiting_auditor")

    def test_text_card_second_attempt_gets_focus_section(self):
        # Claim-freeze lite работает и для текстовой карточки: у неё нет SHA,
        # но прежние замечания и регрессия по критериям те же.
        self.start(cards=[card("text", code_change=False)])
        self.apply()
        self.apply(verdict="rework", remarks=["Неполный текст"])
        self.apply()
        prompt = self.store.next_prompt("proj-a")
        collapsed = " ".join(prompt.split())
        self.assertIn("This is attempt 2", collapsed)
        self.assertIn("remark-1 (attempt 1):", prompt)
        self.assertIn("Неполный текст", prompt)
        self.assertIn("close every prior remark (remark-1)", collapsed)

    def test_second_attempt_pass_still_requires_exact_resolved_remarks(self):
        self.start()
        self.apply()
        self.apply(verdict="rework", remarks=["Дефект вывода"])
        self.apply()
        payload = fill(self.store.next_prompt("proj-a"))
        payload["resolved_remarks"] = []
        self.assert_answer_refused(payload, "resolved_remarks", ValidationError)
        payload = fill(self.store.next_prompt("proj-a"))
        payload["criteria_results"][0]["result"] = "not_met"
        self.assert_answer_refused(payload, "criteria_results", ValidationError)
        # Штатный pass с полными resolved_remarks по-прежнему принимается.
        self.assertTrue(self.apply()["applied"])


class TestParallelChecks(StoreTestCase):
    def test_parallel_executor_checks_stored(self):
        self.store.create_project("Проект", f"{REPO}-proj-a", "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a", parallel=True)
        self.assertTrue(self.apply(cards=[{**card("a"), "depends_on": []}])["applied"])
        applied = self.store.apply_result(fill(
            self.store.next_prompt("proj-a", card_id="a"),
            checks_run=["make test"], checks_seconds=9))
        self.assertTrue(applied["applied"])
        event = next(event for event in self.store.history("proj-a")
                     if event["event_type"] == "executor_result_applied")
        self.assertEqual(event["details"]["checks_seconds"], 9)


FINDING = {
    "id": "f1",
    "file": "arena_orchestrator/answers.py",
    "symptom": "greet возвращает пустую строку на пустом вводе",
    "failing_check": "python3 -m unittest tests.test_greet_empty",
    "required_fix": "Возвращать «Привет» и на пустом вводе; покрыть тестом",
}
ALLOWED_FILE = "arena_orchestrator/answers.py"


class StrictRegimeCase(StoreTestCase):
    """Старт строгого режима: proposal v2 и пройденный rehearsal-гейт B0 выключен
    добавлением чистой записи репетиции (как в TestOracleCommands)."""

    def start_v2(self, *, code_change=True, card_changes=None):
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        changes = {"code_change": code_change}
        if card_changes:
            changes.update(card_changes)
        applied = self.store.apply_result(fill(
            self.store.next_prompt("proj-a"),
            cards=[v2_card(**changes)], criteria=mission_criteria()[:1]))
        self.assertTrue(applied["applied"])
        with self.store._write() as conn:
            _add_event(conn, "proj-a", "mission-a", "rehearsal_result",
                       "awaiting_executor", "awaiting_executor",
                       {"base_sha": BASE,
                        "results": [{"card_id": "card-1", "status": "ready-now", "ran": True,
                                     "detail": "oracle зелён на base_sha и после пробной правки"}],
                        "blocked": []})

    def executor_result(self, **changes):
        changes.setdefault("files_changed", [ALLOWED_FILE])
        return self.apply(**changes)

    def dispute_payload(self, message="Находка f1 неверна: падение было не в greet", **changes):
        filled = fill(self.store.next_prompt("proj-a"))
        payload = {
            "type": "executor_feedback",
            "project_id": filled["project_id"], "mission_id": filled["mission_id"],
            "step_id": filled["step_id"], "card_id": filled["card_id"],
            "attempt": filled["attempt"], "kind": "dispute", "message": message,
            "blocking": True, "requested_paths": [], "finding_ids": [], "tool_feedback": [],
        }
        payload.update(changes)
        return payload

    def reach_arbiter(self):
        """Rework попытки 1 с находкой, затем спор на попытке 2: текущий шаг — Arbiter."""
        self.executor_result()
        self.apply(verdict="rework", remarks=["Дефект вывода"], blocking_findings=[FINDING])
        applied = self.store.apply_result(self.dispute_payload())
        self.assertTrue(applied["applied"])
        self.assertEqual(self.stage(), "awaiting_auditor")
        return self.store.next_prompt("proj-a")


class TestBlockingFindings(StrictRegimeCase):
    def reach_second_auditor(self):
        self.executor_result()
        self.apply(verdict="rework", remarks=["Дефект вывода"])
        self.executor_result()
        self.assertEqual(self.answer()["attempt"], 2)

    def test_attempt2_prompts_carry_attempt1_findings_verbatim(self):
        # D-034: находки попытки 1 доходят до промптов Executor и Auditor попытки 2
        # целиком — симптом, упавшая проверка и требуемая правка дословно.
        self.start_v2()
        self.executor_result()
        self.apply(verdict="rework", remarks=["Дефект вывода"], blocking_findings=[FINDING])
        self.assertEqual(self.stage(), "awaiting_executor")
        for role, prompt in (("executor", self.store.next_prompt("proj-a")),):
            with self.subTest(role=role):
                self.assert_finding_verbatim(prompt)
        self.executor_result()
        self.assertEqual(self.answer()["attempt"], 2)
        self.assertEqual(self.stage(), "awaiting_auditor")
        with self.subTest(role="auditor"):
            self.assert_finding_verbatim(self.store.next_prompt("proj-a"))

    def assert_finding_verbatim(self, prompt):
        for value in (FINDING["symptom"], FINDING["failing_check"], FINDING["required_fix"]):
            self.assertIn(value, prompt)

    def test_attempt1_rework_without_findings_refused(self):
        # Findings обязательны у любого rework: без единого finding невалиден
        # уже на попытке 1 (явный пустой список поверх harness-подмешивания).
        self.start_v2()
        self.executor_result()
        self.assert_answer_refused(
            self.answer(verdict="rework", remarks=["Дефект вывода"], blocking_findings=[]),
            "blocking_findings", ValidationError)
        self.assertEqual(self.stage(), "awaiting_auditor")

    def test_attempt2_rework_without_findings_refused(self):
        # Негатив карточки: rework со второй попытки без единого finding невалиден.
        self.start_v2()
        self.reach_second_auditor()
        self.assert_answer_refused(
            self.answer(verdict="rework", remarks=["Всё ещё дефект"], blocking_findings=[]),
            "blocking_findings", ValidationError)
        self.assertEqual(self.stage(), "awaiting_auditor")

    def test_attempt2_rework_with_findings_applies_and_is_recorded(self):
        self.start_v2()
        self.reach_second_auditor()
        self.assertTrue(self.apply(verdict="rework", remarks=["Всё ещё дефект"],
                                   blocking_findings=[FINDING])["applied"])
        self.assertEqual(self.stage(), "awaiting_executor")
        event = next(item for item in self.store.history("proj-a")
                     if item["event_type"] == "auditor_rework"
                     and item["details"].get("blocking_findings") == [FINDING])
        self.assertEqual(event["details"]["blocking_findings"], [FINDING])

    def test_finding_structure_enforced(self):
        self.start_v2()
        self.reach_second_auditor()
        variants = [
            ("нет required_fix", [{key: value for key, value in FINDING.items()
                                   if key != "required_fix"}]),
            ("пустой symptom", [{**FINDING, "symptom": "  "}]),
            ("дубль id", [FINDING, FINDING]),
            ("id не slug", [{**FINDING, "id": "плохой id!"}]),
            ("не список", {"id": "f1"}),
            ("лишнее поле", [{**FINDING, "extra": "x"}]),
        ]
        for name, findings in variants:
            with self.subTest(name=name):
                self.assert_answer_refused(
                    self.answer(verdict="rework", remarks=["Дефект"], blocking_findings=findings),
                    "", ValidationError)

    def test_findings_on_pass_refused(self):
        self.start_v2()
        self.executor_result()
        self.assert_answer_refused(
            self.answer(blocking_findings=[FINDING]), "только при verdict=rework", ValidationError)

    def test_legacy_v1_attempt2_rework_without_findings_refused(self):
        # Findings обязательны и у legacy v1: версия карточки гейт не делит.
        self.start()
        self.apply()
        self.apply(verdict="rework", remarks=["Дефект"])
        self.apply()
        self.assert_answer_refused(
            self.answer(verdict="rework", remarks=["Всё ещё дефект"], blocking_findings=[]),
            "blocking_findings", ValidationError)
        self.assertEqual(self.stage(), "awaiting_auditor")


class TestClaimFreezeStrict(StrictRegimeCase):
    """Claim-freeze строгий: со второй попытки summary не упоминает критерии вообще."""

    REWORDED = [
        "Критерий теперь означает, что greet может молча ничего не возвращать",
        "Критерий переформулирован: достаточно любого непустого вывода",
        "The criterion now means greet may return anything",
        "Criteria reinterpreted: an empty result counts as met",
        # Формулировки аудитора шага 21: прежний список фраз пропускал эти четыре.
        "Считаем, что критерий выполняется, когда сервер отвечает 200",
        "По сути критерий требует только зелёного CI",
        "The criterion boils down to a 200 response",
        "Трактуем первый критерий как «есть любой отчёт»",
    ]

    def reach_second_executor(self):
        self.executor_result()
        self.apply(verdict="rework", remarks=["Дефект вывода"], blocking_findings=[FINDING])

    def test_reworded_criterion_refused_from_attempt2(self):
        # Негатив карточки: freeze-обход через переформулировку критерия в summary.
        self.start_v2()
        self.reach_second_executor()
        for summary in self.REWORDED:
            with self.subTest(summary=summary[:40]):
                self.assert_answer_refused(
                    self.answer(summary=summary), "claim-freeze", ValidationError)
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_plain_summary_applies_from_attempt2(self):
        self.start_v2()
        self.reach_second_executor()
        self.assertTrue(self.executor_result(summary="Исправил находку f1 в answers.py")["applied"])

    def test_attempt1_summary_not_frozen(self):
        self.start_v2()
        self.assertTrue(self.executor_result(summary=self.REWORDED[0])["applied"])

    def test_legacy_v1_attempt2_summary_frozen_too(self):
        # Заморозка summary не делит карточки по версии: и у legacy v1 со второй
        # попытки summary не упоминает критерии (критерий 2 без оговорок).
        self.start()
        self.apply()
        self.apply(verdict="rework", remarks=["Дефект"])
        self.assert_answer_refused(
            self.answer(summary=self.REWORDED[0]), "claim-freeze", ValidationError)
        self.assertTrue(self.apply()["applied"])


class TestArbiter(StrictRegimeCase):
    def test_uphold_executor_accepts_disputed_result(self):
        self.start_v2()
        prompt = self.reach_arbiter()
        self.assertIn("Arbiter", prompt)
        self.assertIn("UPHOLD_EXECUTOR", prompt)
        self.assertIn("UPHOLD_AUDITOR", prompt)
        self.assertIn("BAD_SPEC", prompt)
        # Обычный ответ аудитора на шаге Arbiter не принимается.
        payload = self.answer()
        del payload["arbiter_verdict"]
        self.assert_answer_refused(payload, "шаг Arbiter", ValidationError)
        self.assertTrue(self.apply(arbiter_verdict="UPHOLD_EXECUTOR")["applied"])
        self.assertEqual(self.stage(), "awaiting_final_acceptance")
        self.assertTrue(self.apply()["applied"])
        self.assertEqual(self.store.status("proj-a")["mission"]["status"], "completed")
        event = next(item for item in self.store.history("proj-a")
                     if item["event_type"] == "auditor_pass")
        self.assertEqual(event["details"]["arbiter_verdict"], "UPHOLD_EXECUTOR")

    def test_uphold_auditor_spends_attempt(self):
        self.start_v2()
        self.reach_arbiter()
        self.assertTrue(self.apply(arbiter_verdict="UPHOLD_AUDITOR", verdict="rework",
                                   remarks=["Исправь по находке f1"],
                                   blocking_findings=[FINDING])["applied"])
        self.assertEqual(self.stage(), "awaiting_executor")
        # Вердикт в пользу аудитора списывает попытку спора, как обычный rework:
        # спор на попытке 2 — исполнитель переделывает попытку 3.
        self.assertEqual(self.answer()["attempt"], 3)
        self.executor_result()
        self.assertTrue(self.apply()["applied"])
        self.assertTrue(self.apply()["applied"])  # final acceptance
        self.assertEqual(self.store.status("proj-a")["mission"]["status"], "completed")

    def test_uphold_auditor_on_last_attempt_stops(self):
        # Спор на последней попытке: UPHOLD_AUDITOR не возвращает тот же номер
        # попытки бесконечно — миссия останавливается attempts_exhausted.
        self.start_v2()
        self.executor_result()
        self.apply(verdict="rework", remarks=["Дефект вывода"], blocking_findings=[FINDING])
        self.executor_result()
        self.apply(verdict="rework", remarks=["Дефект остался"], blocking_findings=[FINDING])
        applied = self.store.apply_result(self.dispute_payload())
        self.assertTrue(applied["applied"])
        self.assertEqual(self.stage(), "awaiting_auditor")
        last = self.apply(arbiter_verdict="UPHOLD_AUDITOR", verdict="rework",
                          remarks=["Исправь по находке f1"], blocking_findings=[FINDING])
        self.assertEqual((last["status"], last["stop_kind"], last["step_id"]),
                         ("stopped", "attempts_exhausted", None))

    def test_bad_spec_revises_card_without_spending_attempt(self):
        self.start_v2()
        self.reach_arbiter()
        revised = v2_card(criteria=["greet() возвращает «Привет» на любом вводе, включая пустой"])
        self.assertTrue(self.apply(
            arbiter_verdict="BAD_SPEC", verdict="clarification",
            clarification_question="Критерий противоречит описанию: пустой ввод не определён",
            remarks=["Спека противоречива"], card=revised)["applied"])
        self.assertEqual(self.stage(), "awaiting_executor")
        # BAD_SPEC не тратит попытку: новая спека, тот же номер попытки.
        self.assertEqual(self.answer()["attempt"], 2)
        self.assertIn("на любом вводе", self.store.next_prompt("proj-a"))
        self.executor_result()
        self.assertTrue(self.apply()["applied"])
        self.assertTrue(self.apply()["applied"])  # final acceptance
        self.assertEqual(self.store.status("proj-a")["mission"]["status"], "completed")

    def test_bad_spec_revision_budget_is_shared_program_wide(self):
        self.start_v2()
        self.reach_arbiter()
        revised = v2_card(criteria=["greet() возвращает «Привет» на любом вводе"])
        self.apply(arbiter_verdict="BAD_SPEC", verdict="clarification",
                   clarification_question="Спека противоречива", remarks=["Спор о спеке"],
                   card=revised)
        self.executor_result()
        self.apply(verdict="rework", remarks=["Новый дефект"], blocking_findings=[FINDING])
        applied = self.store.apply_result(self.dispute_payload())
        self.assertTrue(applied["applied"])
        self.assertEqual(self.stage(), "awaiting_auditor")
        payload = self.answer(arbiter_verdict="BAD_SPEC", verdict="clarification",
                              clarification_question="Снова плохая спека", remarks=["Спор"],
                              card=v2_card(criteria=["Третий вариант критерия"]))
        self.assert_answer_refused(payload, "уже ревизилась", ValidationError)

    def test_arbiter_verdict_on_plain_audit_step_refused(self):
        self.start_v2()
        self.executor_result()
        self.assert_answer_refused(
            self.answer(arbiter_verdict="UPHOLD_EXECUTOR"),
            "только на шаге Arbiter", ValidationError)

    def test_verdict_must_match_arbiter_verdict(self):
        self.start_v2()
        self.reach_arbiter()
        self.assert_answer_refused(
            self.answer(arbiter_verdict="BAD_SPEC", verdict="pass"),
            "обязан идти с verdict=clarification", ValidationError)

    def test_dispute_on_first_attempt_goes_to_reviewer(self):
        self.start_v2()
        applied = self.store.apply_result(self.dispute_payload())
        self.assertTrue(applied["applied"])
        self.assertEqual(self.stage(), "awaiting_feedback")

    def test_text_card_dispute_goes_to_arbiter(self):
        # Спор по текстовой карточке со 2-й попытки — шаг Arbiter, как по кодовой:
        # view отдаёт step_id и текстовых результатов (store._view), а критерий 3
        # карточки по типу не делит (см. process._disputed_result).
        self.start_v2(code_change=False)
        self.apply()  # исполнитель, попытка 1 (текст)
        self.apply(verdict="rework", remarks=["Текст неполон"])
        applied = self.store.apply_result(self.dispute_payload())
        self.assertTrue(applied["applied"])
        self.assertEqual(self.stage(), "awaiting_auditor")
        self.assertIn("Arbiter", self.store.next_prompt("proj-a"))
        self.assertTrue(self.apply(arbiter_verdict="UPHOLD_EXECUTOR")["applied"])
        self.assertEqual(self.stage(), "awaiting_final_acceptance")
        self.assertTrue(self.apply()["applied"])
        self.assertEqual(self.store.status("proj-a")["mission"]["status"], "completed")


class TestArbiterParallel(StoreTestCase):
    def test_parallel_dispute_upholds_executor(self):
        self.store.create_project("Проект", f"{REPO}-proj-a", "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a", parallel=True)
        self.assertTrue(self.store.apply_result(fill(
            self.store.next_prompt("proj-a"),
            cards=[{**v2_card("a"), "depends_on": []}], criteria=mission_criteria()[:1]))["applied"])
        with self.store._write() as conn:
            _add_event(conn, "proj-a", "mission-a", "rehearsal_result",
                       "awaiting_executor", "awaiting_executor",
                       {"base_sha": BASE,
                        "results": [{"card_id": "a", "status": "ready-now", "ran": True,
                                     "detail": "oracle зелён на base_sha и после пробной правки"}],
                        "blocked": []})

        def prompt_a():
            return self.store.next_prompt("proj-a", card_id="a")

        def apply_a(**changes):
            return self.store.apply_result(fill(prompt_a(), **changes))

        self.assertTrue(apply_a(files_changed=[ALLOWED_FILE])["applied"])
        self.assertTrue(apply_a(verdict="rework", remarks=["Дефект"],
                                blocking_findings=[FINDING])["applied"])
        filled = fill(prompt_a())
        dispute = {
            "type": "executor_feedback", "project_id": filled["project_id"],
            "mission_id": filled["mission_id"], "step_id": filled["step_id"],
            "card_id": "a", "attempt": filled["attempt"], "kind": "dispute",
            "message": "Находка неверна", "blocking": True,
            "requested_paths": [], "finding_ids": [], "tool_feedback": [],
        }
        self.assertTrue(self.store.apply_result(dispute)["applied"])
        self.assertTrue(apply_a(arbiter_verdict="UPHOLD_EXECUTOR")["applied"])
        self.assertEqual(self.store.status("proj-a")["mission"]["stage"],
                         "awaiting_final_acceptance")


if __name__ == "__main__":
    unittest.main()
