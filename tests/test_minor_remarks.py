"""Карточка 8 Этапа 2: реестр минорных замечаний (D-11).

Миноры регистрируются из remarks аудитора при pass, не блокируют приёмку
карточки, а финальный Reviewer обязан дать диспозицию по каждому открытому
минору миссии: fix_by_card закрывает как fixed, dismiss — как dismissed,
defer требует основания и оставляет минор открытым. Rework-замечания идут
прежним потоком remark-N и в реестр не попадают.
"""

from __future__ import annotations

import sqlite3
import unittest
from contextlib import closing

from arena_orchestrator.errors import ValidationError
from support import BASE, REPO, StoreTestCase, card, dump, fill


class MinorCase(StoreTestCase):
    def minors(self):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(
                "SELECT number, mission_id, card_id, step_id, text, status, resolved_step_id, basis"
                " FROM minor_remarks ORDER BY number")]

    def pass_with_minors(self, texts, project="proj-a"):
        """Executor уже ответил; аудитор даёт pass с минорами. Возвращает шаг аудитора."""
        step_id = self.store.status(project)["mission"]["step_id"]
        applied = self.apply(project, remarks=texts)
        self.assertTrue(applied["applied"])
        return step_id, applied

    def start_one(self):
        self.start()
        self.apply()  # executor -> auditor

    def final_payload(self, dispositions, **changes):
        payload = fill(self.store.next_prompt("proj-a"), **changes)
        payload["minor_dispositions"] = dispositions
        return payload


class TestRegistration(MinorCase):
    def test_pass_registers_minors_open(self):
        self.start_one()
        auditor_step, applied = self.pass_with_minors(["Мелочь в отчёте", "Ссылка битая"])
        rows = self.minors()
        self.assertEqual([row["text"] for row in rows], ["Мелочь в отчёте", "Ссылка битая"])
        self.assertEqual(applied["minor_remarks"], ["minor-1", "minor-2"])
        for row in rows:
            self.assertEqual((row["mission_id"], row["card_id"], row["step_id"]),
                             ("mission-a", "card-1", auditor_step))
            self.assertEqual((row["status"], row["resolved_step_id"], row["basis"]),
                             ("open", None, None))
        # Миноры не блокируют: единственная карточка принята, миссия ждёт финала.
        self.assertEqual(self.stage(), "awaiting_final_acceptance")
        event = next(event for event in self.store.history("proj-a")
                     if event["event_type"] == "auditor_pass")
        self.assertEqual(event["details"]["minor_remarks"], ["minor-1", "minor-2"])

    def test_pass_without_remarks_registers_nothing(self):
        self.start_one()
        self.pass_with_minors([])
        self.assertEqual(self.minors(), [])

    def test_rework_remarks_are_not_registered(self):
        self.start_one()
        self.apply(verdict="rework", remarks=["Серьёзный дефект"])
        self.assertEqual(self.minors(), [])
        self.assertEqual(self.stage(), "awaiting_executor")  # попытка 2 у исполнителя
        self.apply()
        self.pass_with_minors([])
        self.assertEqual(self.minors(), [])

    def test_minor_does_not_block_next_card(self):
        self.start(cards=[card("one"), card("two")])
        self.apply()
        self.pass_with_minors(["Минор первой карточки"])
        self.assertEqual(self.stage(), "awaiting_executor")  # вторая карточка пошла
        self.apply()
        self.pass_with_minors([])
        self.assertEqual(self.stage(), "awaiting_final_acceptance")
        self.assertEqual([row["card_id"] for row in self.minors()], ["one"])

    def test_numbering_is_project_wide_across_missions(self):
        self.start_one()
        self.pass_with_minors(["Первый"])
        self.apply(minor_dispositions=[{"issue": "minor-1", "disposition": "dismiss", "basis": ""}])
        self.store.new_mission("proj-a", "Следующая цель", BASE, "mission-b")
        self.apply("proj-a", cards=[card()])
        self.apply("proj-a")
        applied = self.apply("proj-a", remarks=["Второй"])
        self.assertEqual(applied["minor_remarks"], ["minor-2"])


class TestStatusCount(MinorCase):
    def test_status_shows_open_minor_count(self):
        self.start_one()
        self.assertEqual(self.store.status("proj-a")["mission"]["open_minors"], 0)
        self.pass_with_minors(["Один", "Два"])
        self.assertEqual(self.store.status("proj-a")["mission"]["open_minors"], 2)


class TestDispositions(MinorCase):
    def setUp(self):
        super().setUp()
        self.start_one()
        self.pass_with_minors(["Первый минор", "Второй минор", "Третий минор"])
        self.final_step = self.store.status("proj-a")["mission"]["step_id"]

    def dispositions(self, **overrides):
        items = [{"issue": f"minor-{number}", "disposition": "dismiss", "basis": ""}
                 for number in (1, 2, 3)]
        for item in items:
            item.update(overrides.get(item["issue"], {}))
        return items

    def test_final_without_dispositions_is_refused(self):
        payload = self.final_payload([])
        self.assert_answer_refused(payload, "minor_dispositions", ValidationError)
        self.assert_refused(lambda: self.store.validate_result(payload),
                            "minor_dispositions", ValidationError)
        self.assertEqual([row["status"] for row in self.minors()], ["open"] * 3)
        self.assertEqual(self.stage(), "awaiting_final_acceptance")

    def test_partial_dispositions_are_refused(self):
        payload = self.final_payload(self.dispositions()[:2])
        self.assert_answer_refused(payload, "minor-3", ValidationError)

    def test_unknown_minor_is_refused(self):
        items = self.dispositions()
        items[0] = {"issue": "minor-99", "disposition": "dismiss", "basis": ""}
        self.assert_answer_refused(self.final_payload(items), "minor-99", ValidationError)

    def test_duplicate_disposition_is_refused(self):
        items = self.dispositions()
        items.append(dict(items[0]))
        self.assert_answer_refused(self.final_payload(items), "дважды", ValidationError)

    def test_defer_requires_basis(self):
        items = self.dispositions(**{"minor-1": {"disposition": "defer", "basis": ""}})
        self.assert_answer_refused(self.final_payload(items), "basis", ValidationError)
        self.assertEqual(self.minors()[0]["status"], "open")
        self.assertIsNone(self.minors()[0]["basis"])

    def test_dispositions_apply_statuses_on_accept(self):
        items = self.dispositions(**{
            "minor-1": {"disposition": "fix_by_card", "basis": "Исправит карточка из следующей миссии"},
            "minor-2": {"disposition": "dismiss", "basis": "Не воспроизводится"},
            "minor-3": {"disposition": "defer", "basis": "Отложить до релиза"},
        })
        applied = self.store.apply_result(self.final_payload(items))
        self.assertTrue(applied["applied"])
        self.assertEqual(applied["status"], "completed")
        rows = self.minors()
        self.assertEqual((rows[0]["status"], rows[0]["resolved_step_id"]),
                         ("fixed", self.final_step))
        self.assertEqual(rows[0]["basis"], "Исправит карточка из следующей миссии")
        self.assertEqual((rows[1]["status"], rows[1]["resolved_step_id"], rows[1]["basis"]),
                         ("dismissed", self.final_step, "Не воспроизводится"))
        # defer: остаётся открытым, основание сохранено, шага разрешения нет.
        self.assertEqual((rows[2]["status"], rows[2]["resolved_step_id"], rows[2]["basis"]),
                         ("open", None, "Отложить до релиза"))
        self.assertEqual(self.store.status("proj-a")["mission"]["open_minors"], 1)
        event = next(event for event in self.store.history("proj-a")
                     if event["event_type"] == "final_acceptance_applied")
        self.assertEqual([item["issue"] for item in event["details"]["minor_dispositions"]],
                         ["minor-1", "minor-2", "minor-3"])

    def test_dispositions_required_on_reject_too(self):
        payload = self.final_payload([], decision="reject", remarks=["Миссия не готова"])
        self.assert_answer_refused(payload, "minor_dispositions", ValidationError)
        payload = self.final_payload(self.dispositions(), decision="reject",
                                     remarks=["Миссия не готова"])
        applied = self.store.apply_result(payload)
        self.assertEqual(applied["status"], "stopped")
        self.assertEqual([row["status"] for row in self.minors()], ["dismissed"] * 3)


class TestParallelMinors(StoreTestCase):
    def start_parallel(self):
        self.store.create_project("Проект", f"{REPO}-proj-a", "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a", parallel=True)
        self.assertTrue(self.apply(cards=[{**card("a"), "depends_on": []},
                                          {**card("b"), "depends_on": []}])["applied"])

    def test_parallel_pass_registers_and_final_dispositions(self):
        self.start_parallel()
        # Карточка a: executor -> auditor pass с минором.
        prompt_a = self.store.next_prompt("proj-a", card_id="a")
        self.store.apply_result(fill(prompt_a))
        applied = self.store.apply_result(fill(self.store.next_prompt("proj-a", card_id="a"),
                                                 remarks=["Параллельный минор"]))
        self.assertEqual(applied["minor_remarks"], ["minor-1"])
        # Карточка b: executor -> auditor pass без миноров -> финал.
        self.store.apply_result(fill(self.store.next_prompt("proj-a", card_id="b")))
        self.store.apply_result(self.answer())
        self.assertEqual(self.stage(), "awaiting_final_acceptance")
        prompt = self.store.next_prompt("proj-a")
        payload = fill(prompt, integrated_sha="c" * 40,
                       integration_basis="слияние проверено вручную",
                       minor_dispositions=[{"issue": "minor-1", "disposition": "fix_by_card",
                                             "basis": "Карточка следующей миссии"}])
        applied = self.store.apply_result(payload)
        self.assertEqual(applied["status"], "completed")
        with closing(sqlite3.connect(self.db)) as conn:
            row = conn.execute("SELECT status, card_id FROM minor_remarks WHERE number = 1").fetchone()
        self.assertEqual(row, ("fixed", "a"))


class TestMinorRegistryIsolation(MinorCase):
    """Критерий 1: реестр миноров принадлежит проекту.

    Нумерация project-wide, а не глобальная: у двух проектов одной базы бывают
    свои ``minor-1``, счётчик ``status`` считает только свой проект, а диспозиция
    одного проекта не закрывает минор другого.
    """

    def test_same_minor_number_in_two_projects_is_isolated(self):
        self.start()
        self.apply()
        self.pass_with_minors(["Минор проекта A"])
        self.assertEqual(self.store.status("proj-a")["mission"]["open_minors"], 1)

        self.store.create_project("Второй проект", f"{REPO}-proj-b", "proj-b")
        self.store.new_mission("proj-b", "Цель", BASE, "mission-b")
        self.apply("proj-b", cards=[card()])
        self.apply("proj-b")
        applied = self.apply("proj-b", remarks=["Минор проекта B"])
        self.assertEqual(applied["minor_remarks"], ["minor-1"])
        self.assertEqual(self.store.status("proj-b")["mission"]["open_minors"], 1)

        payload = fill(self.store.next_prompt("proj-b"),
                       minor_dispositions=[{"issue": "minor-1", "disposition": "dismiss",
                                            "basis": "Не воспроизводится"}])
        self.assertEqual(self.store.apply_result(payload)["status"], "completed")

        with closing(sqlite3.connect(self.db)) as conn:
            rows = conn.execute(
                "SELECT project_id, number, status FROM minor_remarks ORDER BY rowid").fetchall()
        self.assertEqual(rows, [("proj-a", 1, "open"), ("proj-b", 1, "dismissed")])
        # Минор проекта A остался открытым: чужая диспозиция его не закрыла.
        self.assertEqual(self.store.status("proj-a")["mission"]["open_minors"], 1)


class TestFinalTemplateWithoutMinors(MinorCase):
    def test_final_template_and_prompt_unchanged_without_minors(self):
        self.start_one()
        self.pass_with_minors([])
        prompt = self.store.next_prompt("proj-a")
        self.assertNotIn("minor_dispositions", prompt)
        self.assertNotIn("minor_dispositions", fill(prompt))

    def test_final_prompt_lists_open_minors(self):
        self.start_one()
        self.pass_with_minors(["Текст минора"])
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("minor-1 (card card-1): Текст минора", prompt)
        self.assertIn('"minor_dispositions"', prompt)
        template = fill(prompt)
        self.assertEqual(template["minor_dispositions"][0]["issue"], "minor-1")


if __name__ == "__main__":
    unittest.main()
