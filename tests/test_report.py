"""card-4: команда ``report`` — markdown-отчёт владельцу рядом с базой.

Отчёт собирается только чтением: таймлайн, карточки с попытками и SHA,
вопросы аудитора, находки, гейты фазы и следующий шаг. Стоимость в долларах в
нём не считается (D-1).
"""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

from arena_orchestrator import cli, report
from arena_orchestrator.store import Store
from support import BASE, REPO, StoreTestCase, card, dump, fill, run_cli

FINDING = {"id": "finding-1", "file": "widget.py", "symptom": "Дефект в виджете",
           "failing_check": "аудиторская проверка результата",
           "required_fix": "Исправить дефект"}


class ReportTestCase(StoreTestCase):
    """Отчёт по готовой базе: файл рядом с базой и его текст."""

    def complete(self, project="proj-a"):
        """Провести миссию целиком: план, результат, pass аудитора, приёмка."""
        self.start(project=project)
        self.apply(project)
        self.apply(project)
        return self.apply(project)

    def report_file(self):
        return report.report_path(self.db)

    def text(self):
        # В Windows отчёт пишется с CRLF: сравнивать его с текстом теста нельзя.
        return self.report_file().read_text(encoding="utf-8-sig").replace("\r\n", "\n")

    def write_report(self, *args):
        done = run_cli(self.db, "report", "--project", "proj-a", *args)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)


class TestReportFile(ReportTestCase):
    def test_report_lands_next_to_the_database_with_every_section(self):
        result = self.complete()
        self.assertEqual(result["status"], "completed")
        accepted = self.store.status("proj-a")["mission"]["cards"][0]["accepted_sha"]
        saved = self.write_report()
        self.assertEqual(Path(saved["saved"]), self.db.with_name("orch.report.md"))
        self.assertTrue(self.report_file().is_file())
        self.assertEqual(saved["sections"], list(report.SECTIONS))
        text = self.text()
        for section in report.SECTIONS:
            self.assertIn(f"\n## {section}\n", text)
        self.assertIn(f"`{BASE}`", text)          # база миссии
        self.assertIn(f"`{accepted}`", text)      # принятый SHA карточки
        self.assertIn("`card-1`", text)
        self.assertIn("план принят", text)
        self.assertIn("итоговая приёмка", text)
        self.assertIn("Миссия завершена", text)   # следующий шаг
        self.assertEqual(saved["mission_status"], "completed")

    def test_report_counts_no_dollar_cost(self):
        self.complete()
        self.write_report()
        text = self.text()
        self.assertIn(report.COST_NOTE, text)
        for symbol in ("$", "€", "₽"):
            self.assertNotIn(symbol, text)
        self.assertNotIn("USD", text.upper())
        self.assertNotRegex(text, r"\d\s*(?:USD|EUR|руб|долл)")

    def test_repeated_report_updates_one_file_and_leaves_no_drafts(self):
        self.complete()
        first = self.write_report()
        second = self.write_report()
        self.assertEqual(first["saved"], second["saved"])
        self.assertEqual([path.name for path in self.dir.iterdir() if "report" in path.name],
                         ["orch.report.md"])
        self.assertEqual([path.name for path in self.dir.glob("*.draft")], [])

    def test_report_changes_nothing_in_the_database(self):
        self.complete()
        before = dump(self.db)
        self.write_report()
        self.assertEqual(dump(self.db), before)

    def test_report_before_any_mission(self):
        self.store.create_project("Проект", REPO, "proj-a")
        saved = self.write_report()
        self.assertTrue(Path(saved["saved"]).is_file())
        text = self.text()
        self.assertIn("Миссий ещё не было", text)
        self.assertIn("## Миссия", text)

    def test_out_puts_the_report_where_the_owner_asked(self):
        self.complete()
        folder = self.dir / "отчёты"
        folder.mkdir()
        target = folder / "миссия.md"
        saved = self.write_report("--out", target)
        self.assertEqual(Path(saved["saved"]), target)
        self.assertTrue(target.is_file())
        self.assertFalse(self.report_file().exists())

    def test_selected_project_is_used_when_project_flag_is_absent(self):
        self.complete()
        self.store.select_project("proj-a")
        done = run_cli(self.db, "report")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(self.report_file().is_file())

    def test_report_without_a_project_is_refused(self):
        done = run_cli(self.db, "report")
        self.assertEqual(done.returncode, 2)
        self.assertIn("Проект не выбран", done.stderr)
        self.assertFalse(self.report_file().exists())


class TestReportDetails(ReportTestCase):
    def test_rework_findings_and_questions_reach_the_report(self):
        self.start()
        self.apply()                                     # результат, попытка 1
        self.apply(verdict="rework", blocking_findings=[FINDING],
                   remarks=["Поправить обработку пустой строки"])   # попытка 2
        self.apply()                                     # результат, попытка 2
        self.apply(verdict="clarification",
                   clarification_question="Достаточно ли одной строки?",
                   remarks=["Уточнить объём"])
        self.apply(answer="Да, достаточно одной строки.")
        self.write_report()
        text = self.text()
        self.assertIn("finding-1", text)
        self.assertIn("Дефект в виджете", text)
        self.assertIn("Исправить дефект", text)
        self.assertIn("Поправить обработку пустой строки", text)
        self.assertIn("Достаточно ли одной строки?", text)
        self.assertIn("Да, достаточно одной строки.", text)
        self.assertIn("2 из 3", text)   # использованы две попытки из трёх
        self.assertIn("1 из 3", text)   # израсходовано одно разъяснение

    def test_phase_gates_reach_the_report(self):
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.create_phase("proj-a", {"id": "phase-1", "name": "Этап 4", "gates_version": 1,
                                           "gates": [{"id": "G1", "text": "тесты в CI зелёные"}]})
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a", phase_id="phase-1")
        for _ in range(4):
            self.apply("proj-a")
        self.store.record_phase_gate_status("proj-a", "phase-1", [
            {"id": "G1", "status": "green", "basis": "прогон в CI"}])
        self.store.close_phase("proj-a", "phase-1", confirm=True)
        self.write_report()
        text = self.text()
        self.assertIn("`phase-1`", text)
        self.assertIn("`G1`", text)
        self.assertIn("тесты в CI зелёные", text)
        self.assertIn("прогон в CI", text)
        self.assertIn("статус closed", text)

    def test_parallel_mission_lists_cards_and_pending_integration(self):
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a", parallel=True)
        self.store.apply_result(self.answer("proj-a", cards=[card("card-1"), card("card-2")]))
        for card_id in ("card-1", "card-2"):
            for _ in range(2):
                self.store.apply_result(fill(self.store.next_prompt("proj-a", card_id=card_id)))
        self.write_report()
        text = self.text()
        self.assertIn("параллельный", text)
        self.assertIn("`card-1`", text)
        self.assertIn("`card-2`", text)
        self.assertIn("Интеграция принятых карточек: pending", text)

    def test_timeline_lists_events_newest_last(self):
        self.complete()
        self.write_report()
        text = self.text()
        self.assertLess(text.index("план принят"), text.index("результат исполнителя"))
        self.assertLess(text.index("результат исполнителя"), text.index("итоговая приёмка"))


class TestReportOnFinish(ReportTestCase):
    def test_report_is_written_when_the_mission_finishes(self):
        self.start()
        self.apply()
        self.apply()                       # pass аудитора: ждём итоговую приёмку
        self.assertFalse(self.report_file().exists())
        answer = self.dir / "answer-final.json"
        answer.write_text(json.dumps(self.answer(), ensure_ascii=False), encoding="utf-8")
        done = run_cli(self.db, "apply", "--file", answer)
        self.assertEqual(done.returncode, 0, done.stderr)
        result = json.loads(done.stdout)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(Path(result["report"]), self.report_file())
        self.assertTrue(self.report_file().is_file())

    def test_report_is_not_written_while_the_mission_is_still_running(self):
        self.start()
        result = self.apply()
        self.assertEqual(result["status"], "active")
        self.assertNotIn("report", result)
        self.assertFalse(self.report_file().exists())

    def test_watch_mentions_the_report_of_the_finished_mission(self):
        self.start()
        self.apply()
        self.apply()
        inbox = self.dir / "inbox"
        inbox.mkdir()
        (inbox / "answer-step.json").write_text(
            json.dumps(self.answer(), ensure_ascii=False), encoding="utf-8")
        messages = cli.process_inbox_once(Store(self.db), inbox)
        self.assertEqual(len(messages), 1)
        self.assertIn("Отчёт рядом с базой обновлён", messages[0])
        self.assertTrue(self.report_file().is_file())

    def test_stopped_mission_also_gets_a_report(self):
        self.start()
        self.apply()                                  # результат ждёт аудитора
        self.apply(verdict="rework", blocking_findings=[FINDING], remarks=["Переделать"])
        self.store.stop_mission("proj-a", "владелец остановил миссию")
        done = run_cli(self.db, "report", "--project", "proj-a")
        self.assertEqual(done.returncode, 0, done.stderr)
        text = self.text()
        self.assertIn("stopped", text)
        self.assertIn("владелец остановил миссию", text)


class TestReportRendering(unittest.TestCase):
    """Чистые проверки разметки: без базы, на снимке словаря."""

    def test_empty_snapshot_renders_every_section_and_the_cost_note(self):
        text = report.render({"project": {"id": "p", "name": "Проект", "repo_url": "u"},
                              "mission": None, "phase": None, "timeline": [],
                              "timeline_truncated": False, "security_issues": [],
                              "next_action": ""}, created_at=datetime(2027, 1, 1, tzinfo=timezone.utc))
        for section in report.SECTIONS:
            self.assertIn(f"\n## {section}\n", text)
        self.assertIn(report.COST_NOTE, text)
        self.assertNotIn("\n\n\n", text)

    def test_table_cells_do_not_break_the_markup(self):
        text = report.render({"project": {"id": "p", "name": "Строка | с трубой", "repo_url": "u"},
                              "mission": None, "phase": None, "timeline": [],
                              "timeline_truncated": False, "security_issues": [],
                              "next_action": "Шаг\nс переносом"},
                             created_at=datetime(2027, 1, 1, tzinfo=timezone.utc))
        row = next(line for line in text.splitlines() if line.startswith("|") and "Строка" in line)
        self.assertEqual(row.count("|") - row.count("\\|"), 3)  # три разделителя таблицы

    def test_report_name_is_derived_from_the_database(self):
        self.assertEqual(report.report_name(Path("orch.db")), "orch.report.md")
        self.assertEqual(report.report_name("/tmp/base/проект.db"), "проект.report.md")


if __name__ == "__main__":
    unittest.main()
