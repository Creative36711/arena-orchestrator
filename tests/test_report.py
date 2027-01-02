"""card-4: команда ``report`` — markdown-отчёт владельцу рядом с базой.

Отчёт собирается только чтением: таймлайн, карточки с попытками и SHA,
вопросы аудитора, находки, гейты фазы и следующий шаг. Стоимость в долларах в
нём не считается (D-1).
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from arena_orchestrator import cli, database, report
from arena_orchestrator.store import Store, _rehearsal_state
from support import (BASE, LEGACY_SQL, REPO, StoreTestCase, TempDirTestCase, card, dump,
                     fill, run_cli, template_of)

FINDING = {"id": "finding-1", "file": "widget.py", "symptom": "Дефект в виджете",
           "failing_check": "аудиторская проверка результата",
           "required_fix": "Исправить дефект"}
CRITERIA = [{"id": "c1", "text": "Отчёт собирается только чтением базы"}]
# Коды событий, которые таймлайн обязан показывать по-русски, а не кодом.
NEW_EVENT_CODES = ("rehearsal_result", "prompt_issued", "invalid_answer_detected",
                   "correction_issued", "invalid_answer_corrected", "skill_candidate_added")


def v2_card(card_id="card-1"):
    """Карточка proposal v2: критерий миссии покрыт, oracle объявлен."""
    return {**card(card_id), "covers": ["c1"],
            "negative_case": "Негативный случай: критерий не выполняется",
            "allowed_paths": ["arena_orchestrator/report.py"],
            "context_files": ["docs/process/PLAN.md"],
            "commands": ["python3 -m unittest tests.test_report"],
            "role_id": "executor"}


def bootstrap_plan():
    """План планировочной миссии: фазы с гейтами и первая рабочая миссия."""
    return {"invariants": ["Программа не меняет файлы в планировочной миссии"],
            "variants": ["Один проект — одна активная миссия"],
            "phases": [{"name": "Фаза 1", "gates": ["Целевые тесты зелёные"]}],
            "first_mission": {"goal": "Первая рабочая миссия проекта", "cards": [card("first-1")]}}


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

    def test_timeline_names_journal_events_in_russian(self):
        for code in NEW_EVENT_CODES:
            self.assertIn(code, report.EVENT_TITLES)
            self.assertNotIn("`", report.EVENT_TITLES[code])   # не код в обратных кавычках
        self.start()
        self.store.issue_prompt("proj-a")          # настоящее событие журнала
        self.write_report()
        text = self.text()
        self.assertIn("промпт выдан", text)
        self.assertNotIn("`prompt_issued`", text)

    def test_timeline_lists_events_newest_last(self):
        self.complete()
        self.write_report()
        text = self.text()
        self.assertLess(text.index("план принят"), text.index("результат исполнителя"))
        self.assertLess(text.index("результат исполнителя"), text.index("итоговая приёмка"))


class ReportMissionPhaseCase(ReportTestCase):
    """Гейты в отчёте — от фазы миссии, а не от текущей фазы проекта."""

    def test_report_shows_the_mission_phase_when_a_newer_phase_exists(self):
        # Сценарий аудитора: mission-1 завершена в phase-1, G1 green с основанием,
        # затем создана phase-2 с G2 — отчёт по mission-1 показывает phase-1.
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.create_phase("proj-a", {"id": "phase-1", "name": "Этап 1", "gates_version": 1,
                                           "gates": [{"id": "G1", "text": "тесты фазы 1"}]})
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a", phase_id="phase-1")
        for _ in range(4):
            self.apply("proj-a")
        self.assertEqual(self.store.status("proj-a")["mission"]["status"], "completed")
        self.store.record_phase_gate_status("proj-a", "phase-1", [
            {"id": "G1", "status": "green", "basis": "прогон в CI"}])
        self.store.close_phase("proj-a", "phase-1", confirm=True)
        # Фаз created позже: текущая фаза проекта — phase-2 со своими гейтами.
        self.store.create_phase("proj-a", {"id": "phase-2", "name": "Этап 2", "gates_version": 1,
                                           "gates": [{"id": "G2", "text": "тесты фазы 2"}]})
        self.store.record_phase_gate_status("proj-a", "phase-2", [
            {"id": "G2", "status": "red", "basis": "прогон в CI"}])
        self.write_report()
        text = self.text()
        self.assertIn("`phase-1`", text)
        self.assertIn("`G1`", text)
        self.assertIn("тесты фазы 1", text)
        self.assertIn("прогон в CI", text)
        # Чужие гейты и фаза не проникают в отчёт по mission-a.
        self.assertNotIn("`G2`", text)
        self.assertNotIn("тесты фазы 2", text)
        self.assertNotIn("`phase-2`", text)

    def test_mission_without_a_phase_says_so_directly(self):
        # Миссия без привязки: фазу проекта не показывать, а прямо написать,
        # что фазы у миссии нет.
        self.complete()
        self.write_report()
        text = self.text()
        self.assertIn("у миссии нет привязанной фазы", text)
        self.assertIn("У миссии нет привязанной фазы: гейтов фазы нет", text)

    def test_project_phase_is_shown_only_when_there_is_no_mission(self):
        # Миссий нет — показывается текущая фаза проекта.
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.create_phase("proj-a", {"id": "phase-1", "name": "Этап 1", "gates_version": 1,
                                           "gates": [{"id": "G1", "text": "тесты фазы 1"}]})
        self.write_report()
        text = self.text()
        self.assertIn("`phase-1`", text)
        self.assertIn("тесты фазы 1", text)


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

    def test_stop_command_writes_the_report(self):
        self.start()
        self.assertFalse(self.report_file().exists())
        done = run_cli(self.db, "stop", "--project", "proj-a",
                       "--reason", "Владелец остановил миссию")
        self.assertEqual(done.returncode, 0, done.stderr)
        result = json.loads(done.stdout)
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(Path(result["report"]), self.report_file())
        self.assertTrue(self.report_file().is_file())
        text = self.text()
        self.assertIn("остановлено владельцем", text)
        self.assertIn("Владелец остановил миссию", text)
        self.assertIn("stopped", text)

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


class ReportOutCase(ReportTestCase):
    """``--out`` — это новый файл: чужой файл и сама база не заменяются."""

    def test_out_refuses_a_foreign_file_and_keeps_it(self):
        self.complete()
        foreign = self.dir / "notes.txt"
        foreign.write_text("чужое содержимое\n", encoding="utf-8")
        done = run_cli(self.db, "report", "--project", "proj-a", "--out", foreign)
        self.assertEqual(done.returncode, 2)
        self.assertIn("уже существует", done.stderr)
        self.assertIn("не будет перезаписан", done.stderr)
        self.assertEqual(foreign.read_text(encoding="utf-8"), "чужое содержимое\n")
        self.assertEqual([path.name for path in self.dir.glob("*.draft")], [])
        self.assertFalse(self.report_file().exists())

    def test_out_refuses_the_database_itself(self):
        self.complete()
        before = self.db.read_bytes()
        done = run_cli(self.db, "report", "--project", "proj-a", "--out", self.db)
        self.assertEqual(done.returncode, 2)
        self.assertIn("уже существует", done.stderr)
        self.assertEqual(self.db.read_bytes(), before)          # база та же, байт в байт
        mission = Store(self.db).status("proj-a")["mission"]     # и она по-прежнему читается
        self.assertEqual(mission["mission_id"], "mission-a")
        self.assertEqual(mission["status"], "completed")

    def test_out_does_not_replace_the_file_it_created_earlier(self):
        self.complete()
        target = self.dir / "копия.md"
        self.write_report("--out", target)
        first = target.read_bytes()
        done = run_cli(self.db, "report", "--project", "proj-a", "--out", target)
        self.assertEqual(done.returncode, 2)
        self.assertIn("уже существует", done.stderr)
        self.assertEqual(target.read_bytes(), first)

    def test_out_help_promises_no_overwrite(self):
        parser = cli.build_parser()
        action = next(item for item in parser._actions if isinstance(item, argparse._SubParsersAction))
        # argparse переносит строки по ширине: сравниваем текст без переносов.
        help_text = " ".join(action.choices["report"].format_help().split())
        self.assertIn("существующий файл не перезаписывается", help_text)
        self.assertIn("обновляется при повторе", help_text)

    def test_repeated_report_next_to_the_database_still_updates_in_place(self):
        self.complete()
        saved = self.write_report()
        path = Path(saved["saved"])
        stamp = path.stat().st_mtime_ns
        self.write_report()                                     # тот же файл, не отказ
        self.assertEqual(path.stat().st_mtime_ns >= stamp, True)
        self.assertEqual([item.name for item in self.dir.glob("*.report.md")], ["orch.report.md"])


class ReportDefaultPathCase(ReportTestCase):
    """Файл <имя базы>.report.md обновляется только если это отчёт команды."""

    def test_foreign_file_at_the_report_name_is_refused_and_kept(self):
        self.complete()
        foreign = self.report_file()
        foreign.write_text("чужое содержимое, не отчёт\n", encoding="utf-8")
        before = foreign.read_bytes()
        done = run_cli(self.db, "report", "--project", "proj-a")
        self.assertEqual(done.returncode, 2)
        self.assertIn("не является отчётом команды report", done.stderr)
        self.assertIn("не будет перезаписан", done.stderr)
        self.assertEqual(foreign.read_bytes(), before)
        self.assertEqual([path.name for path in self.dir.glob("*.draft")], [])

    def test_file_with_the_title_but_no_project_row_is_refused(self):
        # Заголовок «# Отчёт владельцу:» есть, но строки Проекта нет — не отчёт.
        self.complete()
        fake = self.report_file()
        fake.write_text("# Отчёт владельцу: незнакомый\n\nЧужое содержимое\n", encoding="utf-8")
        before = fake.read_bytes()
        done = run_cli(self.db, "report", "--project", "proj-a")
        self.assertEqual(done.returncode, 2)
        self.assertIn("не является отчётом команды report для проекта proj-a", done.stderr)
        self.assertEqual(fake.read_bytes(), before)

    def test_report_of_another_project_at_the_default_path_is_refused(self):
        # Файл рядом с базой держит отчёт одного проекта: отчёт другого
        # проекта под этим именем — тоже не наш, его не заменяем.
        self.complete()
        self.write_report()
        before = self.report_file().read_bytes()
        self.store.create_project("Проект 2", REPO, "proj-b")
        done = run_cli(self.db, "report", "--project", "proj-b")
        self.assertEqual(done.returncode, 2)
        self.assertIn("не является отчётом команды report для проекта proj-b", done.stderr)
        self.assertEqual(self.report_file().read_bytes(), before)

    @unittest.skipUnless(os.name != "nt", "символические ссылки без привилегий только на Unix")
    def test_symlink_at_the_report_name_is_refused_and_kept(self):
        self.complete()
        target = self.dir / "elsewhere.md"
        target.write_text("чужое содержимое\n", encoding="utf-8")
        link = self.report_file()
        link.symlink_to(target)
        done = run_cli(self.db, "report", "--project", "proj-a")
        self.assertEqual(done.returncode, 2)
        self.assertIn("символическая ссылка", done.stderr)
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_text(encoding="utf-8"), "чужое содержимое\n")
        self.assertEqual([path.name for path in self.dir.glob("*.draft")], [])


class ReportRehearsalCase(ReportTestCase):
    """Гейт «Репетиция B0» повторяет правило движка и показывает журнал."""

    def criteria_mission(self):
        """Обычная миссия v2: план с критериями миссии — репетиция обязательна."""
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        self.store.apply_result(self.answer("proj-a", cards=[v2_card()], criteria=CRITERIA))

    def rehearse(self, results, *, project="proj-a", mission="mission-a"):
        payload = {"type": "rehearsal_result", "project_id": project, "mission_id": mission,
                   "base_sha": BASE, "results": results}
        done = run_cli(self.db, "apply", "--json", json.dumps(payload, ensure_ascii=False))
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def repropose(self):
        """Перевыдача плана до старта: тот же план заново, новая версия в журнале."""
        template = template_of(self.store.next_prompt("proj-a"))
        payload = {key: template[key] for key in ("project_id", "mission_id", "step_id")}
        payload.update(type="mission_proposal", goal="Та же цель", criteria=CRITERIA,
                       cards=[v2_card()])
        done = run_cli(self.db, "apply", "--json", json.dumps(payload, ensure_ascii=False))
        self.assertEqual(done.returncode, 0, done.stderr)

    def block(self):
        """Подраздел «Репетиция B0» из написанного отчёта."""
        self.write_report()
        text = self.text()
        start = text.index("### Репетиция B0")
        return text[start:text.index("\n## ", start)]

    def test_recorded_rehearsal_is_shown_with_card_statuses(self):
        self.criteria_mission()
        self.rehearse([{"card_id": "card-1", "status": "future-card-ready",
                        "detail": "инструмент проверен, oracle не запускался"}])
        block = self.block()
        self.assertIn("| Требуется | да", block)
        self.assertIn("| Записана |", block)
        self.assertIn(f"`{BASE}`", block)               # база, на которой шла репетиция
        self.assertIn("| Действует | да", block)
        self.assertIn("`card-1`", block)
        self.assertIn("future-card-ready", block)       # код статуса из details.results
        self.assertIn("инструмент проверен", block)
        self.assertIn("прогонов oracle: 0 из 5", block)

    def test_absent_rehearsal_is_named_as_missing(self):
        self.criteria_mission()
        block = self.block()
        self.assertIn("| Требуется | да", block)        # нужна обычной миссии v2
        self.assertIn("записи нет", block)
        self.assertIn("rehearsal_result", block)
        self.assertIn("статусов карточек", block)
        self.assertNotIn("| Действует | да", block)

    def test_blocked_rehearsal_is_not_in_force(self):
        self.criteria_mission()
        self.rehearse([{"card_id": "card-1", "status": "blocked", "ran": True,
                        "detail": "oracle упал на базе миссии"}])
        block = self.block()
        self.assertIn("нет: заблокированы карточки `card-1`", block)
        self.assertIn("заблокирована (blocked)", block)
        self.assertIn("| Прогон oracle |", block)
        self.assertIn("прогонов oracle: 1 из 5", block)

    def test_rehearsal_older_than_the_new_plan_is_stale(self):
        self.criteria_mission()
        self.rehearse([{"card_id": "card-1", "status": "future-card-ready"}])
        self.repropose()                                # перевыдача обнуляет прежнюю запись
        block = self.block()
        self.assertIn("| Действует | нет: запись старше последнего принятого плана", block)
        self.assertIn("перевыдача плана обнулила её", block)

    def test_bootstrap_mission_needs_no_rehearsal(self):
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.new_mission("proj-a", "Черновые документы", BASE, "mission-a", bootstrap=True)
        self.store.apply_result(self.answer("proj-a", cards=[card(code_change=False)],
                                            plan=bootstrap_plan()))
        block = self.block()
        self.assertIn("| Требуется | нет: миссия планировочная (bootstrap)", block)
        self.assertNotIn("| Действует | да", block)

    def test_bootstrap_mission_with_criteria_needs_no_rehearsal(self):
        # README: репетиция нужна обычной миссии v2, bootstrap от неё свободна —
        # даже при критериях последнего плана. Отчёт повторяет правило движка.
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.new_mission("proj-a", "Черновые документы", BASE, "mission-a", bootstrap=True)
        self.store.apply_result(self.answer("proj-a", cards=[{**v2_card(), "code_change": False}],
                                            plan=bootstrap_plan(), criteria=CRITERIA))
        # Сверка с движком: его гейт репетицию для этой миссии не требует.
        with closing(sqlite3.connect(self.db)) as conn:
            conn.row_factory = sqlite3.Row
            engine_required = _rehearsal_state(conn, "mission-a")["required"]
        self.assertFalse(engine_required)
        block = self.block()
        self.assertIn("| Требуется | нет: миссия планировочная (bootstrap)", block)
        self.assertNotIn("| Требуется | да", block)

    def test_reissued_plan_without_criteria_needs_no_rehearsal(self):
        # Перевыдача плана без критериев: критерии берутся только от последнего
        # плана, старые уже не действуют — репетиция не требуется.
        self.criteria_mission()
        template = template_of(self.store.next_prompt("proj-a"))
        payload = {key: template[key] for key in ("project_id", "mission_id", "step_id")}
        payload.update(type="mission_proposal", goal="Та же цель", cards=[card()])
        done = run_cli(self.db, "apply", "--json", json.dumps(payload, ensure_ascii=False))
        self.assertEqual(done.returncode, 0, done.stderr)
        # Сверка с движком: после перевыдачи без критериев его гейт уже не требует.
        with closing(sqlite3.connect(self.db)) as conn:
            conn.row_factory = sqlite3.Row
            engine_required = _rehearsal_state(conn, "mission-a")["required"]
        self.assertFalse(engine_required)
        block = self.block()
        self.assertIn("| Требуется | нет: у последнего принятого плана нет критериев миссии",
                      block)
        self.assertNotIn("| Требуется | да", block)
        self.assertIn("Критериев миссии нет", self.text())


class TestLegacyReport(TempDirTestCase):
    """Отчёт по миссии версии 0.1.0: ход карточек — только в истории."""

    def setUp(self):
        super().setUp()
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript(LEGACY_SQL)
        database.migrate(self.db)

    def test_legacy_mission_report_names_history_as_the_card_record(self):
        # completed и stopped в базе: писать «план ещё не принят» — неправда,
        # карточки этой миссии сохранились только в истории.
        report_file = self.db.with_name("orch.report.md")
        for project, status in (("legacy-done", "completed"), ("legacy-active", "stopped")):
            with self.subTest(project=project, status=status):
                mission = Store(self.db).status(project)["mission"]
                self.assertEqual(mission["status"], status)
                self.assertIsNone(mission["base_sha"])
                done = run_cli(self.db, "report", "--project", project)
                self.assertEqual(done.returncode, 0, done.stderr)
                text = report_file.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
                self.assertIn(f"\n## {report.SECTIONS[2]}\n", text)
                self.assertIn("Карточек и попыток в базе нет: миссия версии 0.1.0", text)
                self.assertIn("сохранились только в истории и таймлайне отчёта", text)
                report_file.unlink()   # отчёт одного проекта не заменяет чужой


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

    def test_new_event_codes_render_as_russian_titles(self):
        timeline = [{"id": index, "created_at": "2027-01-01T10:00:00+00:00", "event_type": code,
                     "stage_from": "executor", "stage_to": "executor", "details": {}, "answer": None}
                    for index, code in enumerate(NEW_EVENT_CODES, start=1)]
        text = report.render({"project": {"id": "p", "name": "Проект", "repo_url": "u"},
                              "mission": {"mission_id": "m", "status": "active", "stage": "executor"},
                              "phase": None, "timeline": timeline, "timeline_truncated": False,
                              "security_issues": [], "next_action": ""},
                             created_at=datetime(2027, 1, 1, tzinfo=timezone.utc))
        for code in NEW_EVENT_CODES:
            self.assertIn(report.EVENT_TITLES[code], text)
            self.assertNotIn(f"`{code}`", text)

    def test_report_name_is_derived_from_the_database(self):
        self.assertEqual(report.report_name(Path("orch.db")), "orch.report.md")
        self.assertEqual(report.report_name("/tmp/base/проект.db"), "проект.report.md")


if __name__ == "__main__":
    unittest.main()


class TestReportOutcomeNotes(StoreTestCase):
    """Карточка 12 (требование 8): отчёт не записан — причина в ответе, а не тишина."""

    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")

    def test_long_out_name_exits_2_without_traceback(self):
        name = "a" * 300 + ".md"
        done = run_cli(self.db, "report", "--project", "proj-a", "--out", self.dir / name)
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("слишком длинное", done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_running_mission_is_silent(self):
        # Идущая миссия отчёта не пишет и причины не называет: её смотрят командой status.
        self.assertEqual(cli._report_after_finish(self.store, "proj-a"), {})

    def test_foreign_file_next_to_database_gives_reason(self):
        self.store.stop_mission("proj-a", "тест")
        report.report_path(self.db).write_text("чужой файл\n", encoding="utf-8")
        outcome = cli._report_after_finish(self.store, "proj-a")
        self.assertNotIn("report", outcome)
        self.assertIn("не записан", outcome["report_note"])
        self.assertEqual(report.report_path(self.db).read_text(encoding="utf-8"), "чужой файл\n")

    def test_finished_mission_writes_report(self):
        self.store.stop_mission("proj-a", "тест")
        outcome = cli._report_after_finish(self.store, "proj-a")
        self.assertEqual(Path(outcome["report"]), report.report_path(self.db))

    def test_answer_of_previous_mission_names_the_next_one(self):
        outcome = cli._report_after_finish(self.store, "proj-a", mission_id="mission-old")
        self.assertIn("уже идёт следующая миссия mission-a", outcome["report_note"])

    def test_phase_without_missions_gives_reason(self):
        self.assertIsNone(self.store.phase_status("proj-a", phase_id="phase-none")["phase"])
        outcome = cli._report_after_finish(self.store, "proj-a", phase_id="phase-none")
        self.assertIn("в фазе phase-none не было миссий", outcome["report_note"])
