"""Командная строка. Каждая команда — отдельный процесс, как у владельца."""

from __future__ import annotations

import io
import json
import os
import re
import sqlite3
import time
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from arena_orchestrator.cli import main
from arena_orchestrator.database import initialize
from arena_orchestrator.errors import UnconfirmedWriteError
from arena_orchestrator.store import Store
from support import BASE, REPO, StoreTestCase, TempDirTestCase, dump, fill, finish, run_cli, start_cli

UNRESOLVED = {"verdict": "rework", "remarks": ["Нет теста"], "critical_security_issues": ["Токен в логе"]}
QUESTION = {"verdict": "clarification", "clarification_question": "Нужна ли точка?"}


class CliTestCase(TempDirTestCase):
    def ok(self, *args, **options):
        result = run_cli(self.db, *args, **options)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return result.stdout

    def ok_json(self, *args, **options):
        return json.loads(self.ok(*args, **options))

    def refused(self, *args, code=2, text="", **options):
        result = run_cli(self.db, *args, **options)
        self.assertEqual((result.returncode, result.stdout), (code, ""), result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn(text, result.stderr)

    def answer_file(self, name, **changes):
        """Скопировать промпт, получить ответ «агента» и сохранить его в файл."""
        path = self.dir / f"{name}.json"
        path.write_text(json.dumps(fill(self.ok("prompt", "--project", "proj-a"), **changes), ensure_ascii=False),
                        encoding="utf-8")
        return path

    def prepare(self):
        self.ok("init")
        self.ok("project-create", "--name", "Проект", "--repo", REPO, "--id", "proj-a")
        self.ok("new-mission", "--project", "proj-a", "--goal", "Приветствие", "--base-sha", BASE, "--id", "mission-a")


class TestManualScenario(CliTestCase):
    def test_owner_runs_the_whole_mission(self):
        self.db = self.dir / "данные" / "база.db"
        self.prepare()
        self.ok("project-select", "proj-a")
        self.ok("apply", "--file", self.answer_file("предложение"))
        self.ok("apply", "--file", self.answer_file("попытка 1"))
        rework = self.answer_file("доработка", **UNRESOLVED)
        self.assertEqual(self.ok_json("apply", "--file", rework)["opened_security_issues"], ["sec-1"])
        self.assertIn("Токен в логе", self.ok("prompt"))

        self.ok("pause", "--project", "proj-a")
        self.refused("prompt", text="приостановлен")
        self.ok("resume", "--project", "proj-a")
        self.ok("apply", "--file", self.answer_file("попытка 2"))

        stale = self.answer_file("старый pass")
        self.ok("apply", "--file", self.answer_file("вопрос", **QUESTION))
        self.refused("apply", "--file", stale, text="устарел")
        self.ok("apply", "--file", self.answer_file("разъяснение"))
        self.refused("apply", "--file", stale, text="устарел")
        repeated = self.ok_json("apply", "--file", rework)
        self.assertEqual((repeated["applied"], repeated["duplicate"]), (False, True))
        self.assertIn("Нового перехода нет", repeated["message"])

        self.refused("apply", "--file", self.answer_file("без закрытия", resolved_security_issues=[]), text="sec-1")
        self.assertEqual(self.ok_json("apply", "--file", self.answer_file("pass"))["closed_security_issues"], ["sec-1"])
        self.ok("apply", "--file", self.answer_file("приёмка"))
        status = self.ok_json("status")
        self.assertEqual((status["mission"]["status"], status["security_issues"][0]["status"]), ("completed", "closed"))
        history = self.ok_json("history", "--limit", "1000")
        self.assertEqual(sum(event["answer"] is not None for event in history), 8)

        self.ok("new-mission", "--project", "proj-a", "--goal", "Дальше", "--base-sha", status["mission"]["result_sha"])
        self.ok("stop", "--project", "proj-a", "--reason", "Проверка остановки")
        self.assertEqual(self.ok_json("history", "--limit", "1000")[2:], history)


class TestCompetingProcesses(StoreTestCase):
    def race(self, *commands, db=None):
        """Запустить команды так, чтобы все они ждали одну блокировку, и затем отпустить её."""
        db = db or self.db
        with closing(sqlite3.connect(db, isolation_level=None)) as holder:
            holder.execute("BEGIN IMMEDIATE")
            running = [start_cli(db, *command) for command in commands]
            time.sleep(1.5)
        return [finish(process) for process in running]

    def answer_files(self, *answers):
        for number, answer in enumerate(answers):
            (self.dir / f"{number}.json").write_text(json.dumps(answer), encoding="utf-8")
        return [("apply", "--file", self.dir / f"{number}.json") for number in range(len(answers))]

    def test_one_step_accepts_one_of_competing_answers(self):
        self.start()
        self.apply()
        results = self.race(*self.answer_files(
            self.answer(), self.answer(verdict="rework", remarks=["Нет теста"]), self.answer(**QUESTION)))
        self.assertEqual(sorted(result.returncode for result in results), [0, 2, 2],
                         [result.stderr for result in results])
        self.assertEqual(sum("устарел" in result.stderr for result in results), 2)
        winner = next(json.loads(result.stdout) for result in results if result.returncode == 0)
        self.assertEqual(self.stage(), winner["stage"])
        self.assertEqual(sum(event["event_type"].startswith("auditor_") for event in self.store.history("proj-a")), 1)

    def test_same_answer_from_several_processes_makes_one_transition(self):
        self.start()
        results = self.race(*self.answer_files(self.answer()) * 3)
        self.assertEqual([result.returncode for result in results], [0] * 3, [result.stderr for result in results])
        self.assertEqual(sorted(json.loads(result.stdout)["duplicate"] for result in results), [False, True, True])
        self.assertEqual(self.stage(), "awaiting_auditor")

    def test_stop_and_answer_do_not_mix(self):
        self.start()
        answer, stop = self.race(*self.answer_files(self.answer()), ("stop", "--project", "proj-a", "--reason", "Стоп"))
        self.assertEqual(stop.returncode, 0, stop.stderr)
        self.assertIn(answer.returncode, (0, 2))
        self.assertEqual(self.stage(), "stopped")
        self.assertEqual(self.store.history("proj-a")[0]["event_type"], "stopped_by_owner")

    def test_init_race_keeps_one_database(self):
        path = self.dir / "new.db"
        results = self.race(*[("init",)] * 3, db=path)
        self.assertEqual([result.returncode for result in results], [0] * 3, [result.stderr for result in results])
        self.assertEqual(sum(json.loads(result.stdout)["created"] for result in results), 1)


class TestTargetProject(CliTestCase):
    def test_changing_commands_ignore_the_selected_project(self):
        self.prepare()
        self.ok("project-create", "--name", "Другой", "--repo", f"{REPO}-b", "--id", "proj-b")
        self.ok("project-select", "proj-b")  # мог выполнить другой процесс
        for command in (["pause"], ["resume"], ["stop", "--reason", "x"],
                        ["new-mission", "--goal", "x", "--base-sha", BASE]):
            with self.subTest(command=command[0]):
                self.refused(*command, text="--project")
        self.assertEqual(self.ok_json("pause", "--project", "proj-a")["mission_id"], "mission-a")
        self.assertEqual(self.ok_json("status")["project"]["id"], "proj-b")

    def test_reading_without_project_needs_a_selection(self):
        self.prepare()
        for command in ("status", "history", "prompt", "project-show"):
            self.refused(command, text="Проект не выбран")
        self.refused("status", "--project", "нет такого", text="не найден")
        self.assertEqual(self.ok_json("project-show", "proj-a")["id"], "proj-a")
        self.ok("project-select", "proj-a")
        self.assertEqual(self.ok_json("project-show")["id"], "proj-a")

    def test_empty_arguments_do_not_mean_defaults(self):
        self.prepare()
        self.ok("project-select", "proj-a")
        self.refused("status", "--project", "", text="не найден")
        default, before = self.db, dump(self.db)
        self.db = ""  # так выглядит незаданная переменная в скрипте
        for command in (["init"], ["project-create", "--name", "Не туда", "--repo", REPO]):
            self.refused(*command, text="--db", env={"ORCHESTRATOR_DB": str(default)})
        self.assertEqual(dump(default), before)


class TestInputAndOutput(CliTestCase):
    def test_output_is_utf8_in_any_locale(self):
        for encoding in ("cp1250", "cp1252", "cp1251", "ascii"):
            with self.subTest(encoding=encoding):
                self.db = self.dir / f"{encoding}.db"
                env = {"PYTHONIOENCODING": encoding}
                self.ok("init", env=env)
                created = self.ok_json("project-create", "--name", "Żółw и ёж", "--repo", REPO, env=env)
                self.assertEqual(created["name"], "Żółw и ёж")
                self.assertEqual(len(self.ok_json("project-list", env=env)), 1)
                self.assertIn("создать новую базу", self.ok("--help", env=env))
                self.refused("status", "--project", "x", text="не найден", env=env)

    @unittest.skipIf(os.name == "nt", "в Windows аргументы не проходят через кодировку")
    def test_garbled_argument_is_refused_instead_of_saved(self):
        self.ok("init")
        self.refused("project-create", "--name", "Ёж", "--repo", REPO, text="недопустимый символ",
                     env={"PYTHONUTF8": "0", "LC_ALL": "C"})
        self.assertEqual(self.ok_json("project-list"), [])

    def test_answer_from_stdin_file_and_argument(self):
        self.prepare()
        raw = json.dumps(fill(self.ok("prompt", "--project", "proj-a"), goal="Zażółć — привет"), ensure_ascii=False)
        self.refused("apply", stdin=raw.encode("cp1251", "replace"), text="UTF-8")
        self.refused("apply", stdin=raw.encode("ascii", "replace"), text="--file")
        self.refused("apply", stdin=b"", text="пуст")
        file = self.dir / "utf-16.json"  # так сохраняет «>» в Windows PowerShell 5.1
        file.write_text(raw, encoding="utf-16")
        self.assertTrue(self.ok_json("apply", "--file", file)["applied"])
        self.assertTrue(self.ok_json("apply", stdin=raw.encode("utf-8-sig"))["duplicate"])
        self.assertTrue(self.ok_json("apply", "--json", raw)["duplicate"])
        self.assertEqual(self.ok_json("history", "--project", "proj-a")[0]["answer"]["goal"], "Zażółć — привет")

    def test_bad_answer_files_are_refused_without_traceback(self):
        self.prepare()
        before = dump(self.db)
        (self.dir / "deep.json").write_text("[" * 200_000, encoding="utf-8")
        (self.dir / "number.json").write_text('{"attempt": ' + "9" * 6000 + "}", encoding="utf-8")
        (self.dir / "surrogate.json").write_text(
            json.dumps(fill(self.ok("prompt", "--project", "proj-a"), goal="\ud800")), encoding="utf-8")
        (self.dir / "fence.json").write_text("```json\n{}\n```", encoding="utf-8")
        for name in ("нет.json", "", "deep.json", "number.json", "surrogate.json", "fence.json"):
            with self.subTest(name=name):
                self.refused("apply", "--file", self.dir / name, text="Отказ")
        self.assertEqual(dump(self.db), before)

    def test_bad_database_paths_are_refused_without_traceback(self):
        notes = self.dir / "notes.txt"
        notes.write_text("Заметки", encoding="utf-8")
        for path in (self.dir, notes, notes / "orch.db", self.dir / "нет.db", self.dir / ("x" * 300)):
            with self.subTest(path=path.name[:20]):
                self.db = path
                self.refused("status", "--project", "x", text="Отказ")
        self.assertEqual([path.name for path in self.dir.iterdir()], ["notes.txt"])

    def test_help_with_percent_in_database_path(self):
        self.assertIn("100%d", self.ok("--help", env={"ORCHESTRATOR_DB": str(self.dir / "100%d" / "%s.db")}))

    def test_goal_file_and_saved_prompt(self):
        self.ok("init")
        self.ok("project-create", "--name", "Проект", "--repo", REPO, "--id", "proj-a")
        goal = self.dir / "цель.txt"
        goal.write_text('Первая строка\nВторая "в кавычках"\n', encoding="utf-8-sig")
        self.ok("new-mission", "--project", "proj-a", "--goal-file", goal, "--base-sha", BASE)
        saved = self.dir / "промпт.txt"
        self.assertEqual(self.ok_json("prompt", "--project", "proj-a", "--out", saved), {"saved": str(saved)})
        text = saved.read_text(encoding="utf-8-sig")
        self.assertIn('| Первая строка\n| Вторая "в кавычках"\n', text)
        self.assertEqual(self.ok("prompt", "--project", "proj-a").splitlines()[:-1], text.splitlines())
        saved.write_text("Заметки владельца", encoding="utf-8")
        self.refused("prompt", "--project", "proj-a", "--out", saved, text="не будет перезаписан")
        self.assertEqual(saved.read_text(encoding="utf-8"), "Заметки владельца")

    @unittest.skipUnless(os.path.exists("/dev/full"), "нужно устройство /dev/full")
    def test_failed_output_is_reported_after_the_change(self):
        self.prepare()
        file = self.answer_file("предложение")
        with open("/dev/full", "wb") as full:
            result = run_cli(self.db, "apply", "--file", file, stdout=full)
        self.assertEqual(result.returncode, 4)
        self.assertIn("изменения записаны", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertTrue(self.ok_json("apply", "--file", file)["duplicate"])  # безопасная проверка — повтор

    def test_unknown_outcome_has_its_own_exit_codes(self):
        for error, code, text in ((KeyboardInterrupt, 130, "status и history"),
                                  (UnconfirmedWriteError("сбой записи"), 5, "Результат неизвестен: сбой записи")):
            with self.subTest(code=code), mock.patch.object(Store, "list_projects", side_effect=error), \
                    redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
                self.assertEqual(main(["--db", str(self.db), "project-list"]), code)
                self.assertEqual(out.getvalue(), "")
                self.assertIn(text, err.getvalue())

    def test_busy_database_has_its_own_exit_code(self):
        initialize(self.db)
        with Store(self.db)._write():
            self.refused("project-create", "--name", "Проект", "--repo", REPO, code=3, text="занята")


class TestDocumentation(unittest.TestCase):
    def test_readme_mentions_every_command(self):
        readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
        listed = re.findall(r"^    ([a-z-]+) ", run_cli("x.db", "--help").stdout, re.MULTILINE)
        self.assertGreater(len(listed), 10)
        for command in listed:
            self.assertIn(command, readme)


if __name__ == "__main__":
    unittest.main()
