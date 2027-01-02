"""Командная строка. Каждая команда — отдельный процесс, как у владельца."""

from __future__ import annotations

import errno
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from arena_orchestrator.cli import main
from arena_orchestrator.database import initialize
from arena_orchestrator.errors import UnconfirmedWriteError
from arena_orchestrator.store import Store
from arena_orchestrator.validation import placeholder
from support import (BASE, LEGACY_SQL, PREVIOUS_SQL, REPO, ROOT, StoreTestCase, TempDirTestCase, dump, files_in, fill,
                     finish, new_issue, run_cli, start_cli)

UNRESOLVED = {"verdict": "rework", "remarks": ["Нет теста"], "critical_security_issues": [new_issue("Токен в логе")]}
QUESTION = {"verdict": "clarification", "clarification_question": "Нужна ли точка?"}

# Программа, которую убили, когда она успела записать половину файла.
KILLED_WHILE_WRITING = """
import builtins, os, sys
from arena_orchestrator import cli

def open_and_die_writing(*args, **options):
    file = builtins.open(*args, **options)
    write = file.write
    def write_half(text):
        write(text[:len(text) // 2])
        file.flush()
        os._exit(9)
    file.write = write_half
    return file

cli.open = open_and_die_writing
cli.main(sys.argv[1:])
"""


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
        repeated = self.ok_json("apply", "--file", rework)
        self.assertEqual((repeated["duplicate"], repeated["paused"]), (True, True))
        self.ok("resume", "--project", "proj-a")
        self.ok("apply", "--file", self.answer_file("попытка 2"))

        stale = self.answer_file("старый pass")
        stale_bytes = stale.read_bytes()  # после отказа файл уходит в rejected/ (D-015)
        self.ok("apply", "--file", self.answer_file("вопрос", **QUESTION))
        self.refused("apply", "--file", stale, text="устарел")
        self.ok("apply", "--file", self.answer_file("разъяснение"))
        stale.write_bytes(stale_bytes)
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
        # 8 применённых ответов + событие invalid_answer_corrected проверки pass (D-015).
        self.assertEqual(sum(event["answer"] is not None for event in history), 9)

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
        # Проигравший стопу ответ после остановки уходит в карантин уже после
        # stopped_by_owner (D-015), поэтому свежее событие может быть его отказом.
        kinds = [event["event_type"] for event in self.store.history("proj-a")]
        self.assertIn(kinds[0], ("stopped_by_owner", "invalid_answer_detected"))
        self.assertIn("stopped_by_owner", kinds)

    def test_projects_advance_side_by_side(self):
        for project in ("proj-a", "proj-b", "proj-c"):
            self.start(project=project, mission=f"m-{project}")
        self.store.create_project("Новый", REPO, "proj-d")
        answers = [self.answer("proj-a", summary="Готово A"), self.answer("proj-b", summary="Готово B")]
        before = {project: self.store.history(project) for project in ("proj-a", "proj-b", "proj-c", "proj-d")}
        results = self.race(*self.answer_files(*answers), ("pause", "--project", "proj-c"),
                            ("new-mission", "--project", "proj-d", "--goal", "Цель D", "--base-sha", BASE))
        self.assertEqual([result.returncode for result in results], [0] * 4, [result.stderr for result in results])
        added = {}
        for project, old in before.items():
            event, *rest = self.store.history(project)
            self.assertEqual(rest, old)  # у каждого проекта прибавилось ровно одно, своё событие
            added[project] = event["event_type"], event["answer"]
        self.assertEqual(added, {"proj-a": ("executor_result_applied", answers[0]),
                                 "proj-b": ("executor_result_applied", answers[1]),
                                 "proj-c": ("paused", None), "proj-d": ("mission_started", None)})
        self.assertEqual([self.stage(project) for project in added],
                         ["awaiting_auditor", "awaiting_auditor", "awaiting_executor", "mission_proposal"])

    def test_competing_migrate_upgrades_once(self):
        for sql, journal in ((LEGACY_SQL, "DELETE"), (LEGACY_SQL, "WAL"), (PREVIOUS_SQL, "TRUNCATE")):
            with self.subTest(journal=journal):
                path = self.dir / f"{journal}.db"
                with closing(sqlite3.connect(path)) as conn:
                    conn.executescript(sql)
                    conn.execute(f"PRAGMA journal_mode = {journal}")
                original = dump(path)
                if journal != "WAL":  # все процессы дошли до блокировки, и только потом один её получил
                    results = self.race(*[("migrate",)] * 3, db=path)
                    self.assertEqual([result.returncode for result in results], [0] * 3,
                                     [result.stderr for result in results])
                else:
                    # WAL выключается, только когда базу никто больше не открыл, и SQLite здесь не ждёт.
                    # Поэтому проигравший может получить и код 3 «база занята»: README велит повторить.
                    results = [finish(process) for process in [start_cli(path, "migrate") for _ in range(3)]]
                    for result in results:
                        self.assertIn(result.returncode, (0, 3), result.stderr)
                    results.append(run_cli(path, "migrate"))
                    self.assertEqual(results[-1].returncode, 0, results[-1].stderr)
                reports = [json.loads(result.stdout) for result in results if result.returncode == 0]
                self.assertEqual(sum(report["migrated"] for report in reports), 1)
                backups = list(self.dir.glob(f"{journal}.db.backup-*"))
                self.assertEqual([dump(backup) for backup in backups], [original])
                if sql is LEGACY_SQL:
                    events = [event["event_type"] for event in Store(path).history("legacy-active")]
                    self.assertEqual(events.count("stopped_by_migration"), 1)
                else:
                    self.assertEqual(Store(path).status("mixed")["security_issues"][-1]["concerns"], "unclear")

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
                        ["new-mission", "--goal", "x", "--base-sha", BASE],
                        ["label-set", "--role", "reviewer", "--label", "ORC-REV-01"]):
            with self.subTest(command=command[0]):
                self.refused(*command, text="--project")
        self.assertEqual(self.ok_json("pause", "--project", "proj-a")["mission_id"], "mission-a")
        self.assertEqual(self.ok_json("status")["project"]["id"], "proj-b")

    def test_reading_without_project_needs_a_selection(self):
        self.prepare()
        for command in ("status", "history", "prompt", "project-show", "label-show"):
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
        answer = json.dumps(fill(self.ok("prompt", "--project", "proj-a"), goal="@"))
        (self.dir / "deep.json").write_text(answer.replace('"@"', "[" * 200_000 + "]" * 200_000), encoding="utf-8")
        (self.dir / "number.json").write_text('{"attempt": ' + "9" * 6000 + "}", encoding="utf-8")
        (self.dir / "surrogate.json").write_text(answer.replace("@", "\\ud800"), encoding="utf-8")
        (self.dir / "fence.json").write_text("```json\n{}\n```", encoding="utf-8")
        for name in ("нет.json", "", "deep.json", "number.json", "surrogate.json", "fence.json"):
            with self.subTest(name=name):
                self.refused("apply", "--file", self.dir / name, text="Отказ")
        # D-015: битые файлы уходят в rejected/ с коррекциями (≤3 — дальше пауза,
        # поэтому fence.json остался на месте), но ни один ответ не применён и
        # шаг не продвинулся.
        rejected = self.dir / "rejected"
        for name in ("deep.json", "number.json", "surrogate.json"):
            self.assertTrue((rejected / name).is_file(), name)
        self.assertTrue((self.dir / "fence.json").is_file())
        history = self.ok_json("history", "--project", "proj-a", "--limit", "1000")
        self.assertTrue(all(event["answer"] is None for event in history))
        self.assertTrue(self.ok_json("status", "--project", "proj-a")["mission"]["paused"])
        self.ok("resume", "--project", "proj-a")
        self.assertIn('"type": "mission_proposal"', self.ok("prompt", "--project", "proj-a"))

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

    def test_repeat_after_lost_output_is_safe(self):
        answer, project = self.dir / "ответ.json", ("--project", "proj-a")
        (self.dir / "read-only").touch()
        for command, code, text in (
                (["init"], 0, '"created": false'),
                (["project-create", "--name", "Проект", "--repo", REPO, "--id", "proj-a"], 2, "уже существует"),
                (["new-mission", *project, "--goal", "Цель", "--base-sha", BASE], 2, "уже есть активная миссия"),
                (["apply", "--file", answer], 0, '"duplicate": true'),
                (["pause", *project], 2, "уже приостановлена"),
                (["resume", *project], 2, "не приостановлена"),
                (["stop", *project, "--reason", "Проверка"], 2, "нет активной миссии")):
            with self.subTest(command=command[0]):
                if command[0] == "apply":
                    self.answer_file("ответ")
                with open(self.dir / "read-only", "rb") as unwritable:  # вывод в такой файл не удастся
                    lost = run_cli(self.db, *command, stdout=unwritable)
                self.assertEqual(lost.returncode, 4, lost.stderr)
                self.assertIn("изменения записаны", lost.stderr)
                self.assertNotIn("Traceback", lost.stderr)
                done = dump(self.db)
                repeated = run_cli(self.db, *command)
                self.assertEqual(repeated.returncode, code, repeated.stderr)
                self.assertIn(text, repeated.stdout + repeated.stderr)
                self.assertEqual(dump(self.db), done)

    def test_unknown_outcome_has_its_own_exit_codes(self):
        for error, code, text in ((KeyboardInterrupt, 130, "status и history"),
                                  (UnconfirmedWriteError("сбой записи"), 5, "Результат неизвестен: сбой записи")):
            with self.subTest(code=code), mock.patch.object(Store, "list_projects", side_effect=error), \
                    redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
                self.assertEqual(main(["--db", str(self.db), "project-list"]), code)
                self.assertEqual(out.getvalue(), "")
                self.assertIn(text, err.getvalue())

    def test_failed_commit_has_its_own_exit_code(self):
        self.prepare()
        with closing(sqlite3.connect(self.db)) as conn:  # ссылку в никуда SQLite обнаружит только при COMMIT
            conn.executescript(
                "CREATE TABLE broken (id TEXT REFERENCES projects (id) DEFERRABLE INITIALLY DEFERRED);"
                "CREATE TRIGGER failure AFTER INSERT ON events BEGIN INSERT INTO broken VALUES ('нет'); END;")
        before = dump(self.db)
        self.refused("pause", "--project", "proj-a", code=5, text="SQLite не подтвердила запись")
        self.assertEqual(dump(self.db), before)

    def test_busy_database_has_its_own_exit_code(self):
        initialize(self.db)
        with Store(self.db)._write():
            self.refused("project-create", "--name", "Проект", "--repo", REPO, code=3, text="занята")


class TestSaving(CliTestCase):
    """``--out``: файл появляется сразу целиком или не появляется, а чужие данные остаются целы."""

    PUBLISH = "os.rename" if os.name == "nt" else "os.link"  # чем система даёт черновику имя

    def setUp(self):
        super().setUp()
        self.prepare()
        self.prompt, self.saved = self.ok("prompt", "--project", "proj-a"), self.dir / "промпт.txt"
        self.before = files_in(self.dir)

    def drafts(self):
        return list(self.dir.glob("prompt-*.partial"))

    def save(self):
        """Та же команда внутри теста: в отдельный процесс сбой не подставить."""
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            code = main(["--db", str(self.db), "prompt", "--project", "proj-a", "--out", str(self.saved)])
        self.report = json.loads(out.getvalue() or "{}")
        return code, err.getvalue()

    def assert_saved(self):
        self.assertEqual(self.save(), (0, ""))
        self.assertEqual(self.saved.read_text(encoding="utf-8-sig") + "\n", self.prompt)
        self.assertEqual((self.drafts(), self.report), ([], {"saved": str(self.saved)}))

    def assert_draft_reported(self, message, *expected):
        """Черновик на месте, а владельцу названы его имя, причина и чем он опасен."""
        draft, = self.drafts()
        for text in (f"Остался черновик {draft}: ", *expected):
            self.assertIn(text, message)
        return draft

    def test_killed_while_saving_leaves_no_half_of_the_prompt(self):
        killed = subprocess.run([sys.executable, "-c", KILLED_WHILE_WRITING, "--db", str(self.db),
                                 "prompt", "--project", "proj-a", "--out", str(self.saved)], cwd=ROOT, timeout=60)
        self.assertEqual(killed.returncode, 9)
        self.assertFalse(self.saved.exists())
        self.assertEqual(len(self.drafts()), 1)  # черновик не спутать с промптом
        self.ok("prompt", "--project", "proj-a", "--out", self.saved)
        self.assertEqual(self.saved.read_text(encoding="utf-8-sig") + "\n", self.prompt)

    def test_failure_leaves_nothing_and_the_command_can_be_repeated(self):
        for broken, error in (("os.fsync", OSError(errno.ENOSPC, "диск полон")),
                              (self.PUBLISH, OSError(errno.EIO, "сбой диска"))):
            with self.subTest(broken=broken):
                with mock.patch(broken, side_effect=error):
                    self.assertEqual(self.save(), (2, f"Отказ: Не удалось сохранить {self.saved}: {error.strerror}.\n"))
                self.assertEqual(files_in(self.dir), self.before)
        self.assert_saved()

    def test_file_system_without_hard_links(self):
        for number in (errno.EPERM, errno.ENOSYS, errno.EOPNOTSUPP):  # так об этом сообщают разные системы
            with self.subTest(errno=number), mock.patch("os.link", side_effect=OSError(number, "нет ссылок")):
                if os.name == "nt":  # программа обходится без них
                    self.assert_saved()
                    self.saved.unlink()
                    continue
                code, message = self.save()
                self.assertEqual(code, 2)
                self.assertIn("нет жёстких ссылок", message)
                self.assertIn("без --out", message)
                self.assertEqual(files_in(self.dir), self.before)

    def test_file_that_appears_at_the_last_moment_survives(self):
        publish = getattr(os, self.PUBLISH.removeprefix("os."))

        def foreign_first(draft, name):
            Path(name).write_text("Чужие данные", encoding="utf-8")
            publish(draft, name)  # настоящая операция: отказать должна сама система

        with mock.patch(self.PUBLISH, foreign_first):
            code, message = self.save()
        self.assertEqual(code, 2)
        self.assertIn("не будет перезаписан", message)
        self.assertEqual(self.saved.read_text(encoding="utf-8"), "Чужие данные")
        self.assertEqual(self.drafts(), [])

    # Чем кончается сохранение, если готового файла нет: сбой, код выхода и начало сообщения.
    NOT_SAVED = ((OSError(errno.ENOSPC, "диск полон"), 2, "Отказ: Не удалось сохранить "),
                 (KeyboardInterrupt(), 130, "Прервано. "))

    def test_interrupted_saving_leaves_nothing(self):
        with mock.patch("os.fsync", side_effect=KeyboardInterrupt):
            code, message = self.save()
        self.assertEqual((code, files_in(self.dir)), (130, self.before))
        self.assertNotIn("черновик", message)
        self.assert_saved()

    def test_draft_that_could_not_be_deleted_is_reported(self):
        locked = mock.patch("os.remove", side_effect=PermissionError(errno.EACCES, "нет прав"))
        reason = "удалить его не удалось (нет прав)"
        for error, expected, start in self.NOT_SAVED:
            with self.subTest(code=expected), locked, mock.patch("os.fsync", side_effect=error):
                code, message = self.save()
                self.assertEqual((code, self.saved.exists()), (expected, False))
                self.assertTrue(message.startswith(start), message)
                self.assert_draft_reported(message, reason, "не передавайте его агенту").unlink()
        with locked:
            if os.name == "nt":  # черновик целиком стал готовым файлом, удалять нечего
                self.assert_saved()
                return
            self.assertEqual(self.save(), (0, ""))
        self.assertEqual(self.report["saved"], str(self.saved))
        draft = self.assert_draft_reported(self.report["warning"], reason, "правка одного меняет и другой")
        self.assertTrue(draft.samefile(self.saved))
        draft.unlink()  # так и советует программа: сохранённый файл остаётся
        self.assertEqual(self.saved.read_text(encoding="utf-8") + "\n", self.prompt)

    def test_interrupted_while_deleting_the_draft(self):
        """Ctrl+C ровно тогда, когда программа удаляет черновик: он назван, а о готовом файле сказано."""
        remove, saved = os.remove, f"Прервано. Файл {self.saved} сохранён."

        def remove_and_interrupt(path):
            remove(path)
            raise KeyboardInterrupt

        for name, removal, stays in (("удалить не успели", KeyboardInterrupt(), True),
                                     ("уже удалён", remove_and_interrupt, False)):
            with self.subTest(name), mock.patch("os.remove", side_effect=removal):
                if os.name == "nt":  # черновик целиком стал готовым файлом, удалять нечего
                    self.assert_saved()
                else:
                    code, message = self.save()
                    self.assertEqual((code, message.startswith(saved)), (130, True), message)
                    self.assertEqual(self.saved.read_text(encoding="utf-8") + "\n", self.prompt)
                    if stays:
                        left = self.assert_draft_reported(message, "удаление прервали", "правка одного меняет и другой")
                        left.unlink()
                    else:
                        self.assertEqual((message, self.drafts()), (saved + "\n", []))
                self.saved.unlink()
            for error, code, start in self.NOT_SAVED:  # сначала не удалось сохранить, потом прервали и удаление
                with self.subTest(name, code=code), mock.patch("os.fsync", side_effect=error), \
                        mock.patch("os.remove", side_effect=removal):
                    result, message = self.save()
                    self.assertEqual((result, message.startswith(start), self.saved.exists()), (code, True, False))
                    if stays:
                        self.assert_draft_reported(message, "удаление прервали", "не передавайте его агенту").unlink()
                    self.assertEqual(files_in(self.dir), self.before)
        self.assert_saved()

    def test_draft_changed_by_someone_else_is_reported_and_not_deleted(self):
        publish, foreign = getattr(os, self.PUBLISH.removeprefix("os.")), "Чужие данные".encode()

        def foreign_write(draft, name, error=None):
            if error is None:
                publish(draft, name)
            with open(draft, "ab") as file:
                file.write(foreign)
            if error:
                raise error

        reason = "его изменила другая программа"
        for error, expected, start in self.NOT_SAVED:
            with self.subTest(code=expected), \
                    mock.patch(self.PUBLISH, lambda draft, name: foreign_write(draft, name, error)):
                code, message = self.save()
                self.assertEqual((code, self.saved.exists()), (expected, False))
                self.assertTrue(message.startswith(start), message)
                draft = self.assert_draft_reported(message, reason, "не передавайте его агенту")
                self.assertTrue(draft.read_bytes().endswith(foreign))
                draft.unlink()
        if os.name == "nt":
            return  # у готового файла там одно имя, черновика уже нет
        with mock.patch(self.PUBLISH, foreign_write):
            self.assertEqual(self.save(), (0, ""))
        draft = self.assert_draft_reported(self.report["warning"], reason, "изменился и он")
        for path in (draft, self.saved):
            self.assertTrue(path.read_bytes().endswith(foreign))

    def test_competing_processes_save_one_whole_file(self):
        running = [start_cli(self.db, "prompt", "--project", "proj-a", "--out", self.saved) for _ in range(6)]
        results = [finish(process) for process in running]
        self.assertEqual(sorted(result.returncode for result in results), [0, *[2] * 5],
                         [result.stderr for result in results])
        self.assertEqual(sum("не будет перезаписан" in result.stderr for result in results), 5)
        self.assertEqual(self.saved.read_text(encoding="utf-8-sig") + "\n", self.prompt)
        self.assertEqual(self.drafts(), [])


class TestIssueCommands(CliTestCase):
    def test_owner_reads_the_issue_and_sets_its_type(self):
        self.prepare()
        text_card = {"id": "card-1", "title": "Отчёт", "description": "Описать", "criteria": ["Полный"],
                     "code_change": False}
        self.ok("apply", "--file", self.answer_file("план", cards=[text_card]))
        result = self.answer_file("отчёт", summary="ОПРАВДАНИЕ")
        self.ok("apply", "--file", result)
        found = {"verdict": "rework", "critical_security_issues": [new_issue("Чей-то токен, źródło: ёж", "unclear")]}
        self.ok("apply", "--file", self.answer_file("проверка", **found))
        about = ("--project", "proj-a", "--issue", "sec-1")

        saved = self.dir / "история.json"
        self.assertEqual(self.ok_json("history", *about, "--for-auditor", "--out", saved), {"saved": str(saved)})
        record = json.loads(saved.read_text(encoding="utf-8-sig"))
        self.assertEqual(record, self.ok_json("history", *about, "--for-auditor"))
        self.assertEqual(record["issue"]["description"], "Чей-то токен, źródło: ёж")
        self.assertNotIn("ОПРАВДАНИЕ", saved.read_text(encoding="utf-8-sig"))
        self.refused("history", *about, "--out", saved, text="не будет перезаписан")
        step_id = record["steps"][0]["step_id"]
        step = self.ok_json("history", "--project", "proj-a", "--step", step_id)
        self.assertEqual(step["events"][0]["answer"], json.loads(result.read_text(encoding="utf-8")))
        for one in ((), ("--step", step_id)):
            self.assertIn("ОПРАВДАНИЕ", self.ok("history", "--project", "proj-a", *one))
            self.assertNotIn("ОПРАВДАНИЕ", self.ok("history", "--project", "proj-a", *one, "--for-auditor"))
        self.refused("history", "--project", "proj-a", "--step", step_id, "--limit", "5", text="--limit")

        self.refused("issue-type", "--issue", "sec-1", "--concerns", "text", "--reason", "Причина", text="--project")
        self.refused("issue-type", *about, "--concerns", "unclear", "--reason", "Причина", text="--concerns")
        changed = self.ok_json("issue-type", *about, "--concerns", "text", "--reason", "Токен из примера")
        self.assertEqual((changed["concerns"], changed["concerns_reason"]), ("text", "Токен из примера"))
        self.assertIn("Причину прочитают агенты, в том числе независимый аудитор", changed["next_action"])
        self.assertIn("| sec-1, why the owner set this type: Токен из примера\n",
                      self.ok("prompt", "--project", "proj-a"))
        self.refused("issue-explain", *about, text="--reason")
        self.refused("issue-explain", *about, "--concerns", "text", "--reason", "Причина", text="--concerns")
        explained = self.ok_json("issue-explain", *about, "--reason", "Токен отозван, źródło: ёж")
        self.assertEqual({name: value for name, value in explained.items() if value != changed.get(name)},
                         {"owner_explanation": "Токен отозван, źródło: ёж", "next_action": explained["next_action"]})
        self.assertIn("| sec-1, owner explanation: Токен отозван, źródło: ёж\n",
                      self.ok("prompt", "--project", "proj-a"))
        for command in ("issue-type", "issue-explain"):  # кто прочитает слова владельца
            self.assertIn("независимый аудитор", " ".join(self.ok(command, "--help").split()))
        changed = self.ok_json("issue-type", *about, "--concerns", "both", "--reason", "Токен есть и в app.py")
        self.assertEqual((changed["concerns"], changed["added_issue"]["concerns"]), ("text", "code"))
        self.refused("issue-type", *about, "--concerns", "both", "--reason", "Ещё раз", text="уже есть: sec-2")

    def test_type_named_by_an_agent_is_confirmed_only_explicitly(self):
        self.prepare()
        self.ok("apply", "--file", self.answer_file("план"))
        self.ok("apply", "--file", self.answer_file("код"))
        self.ok("apply", "--file", self.answer_file("проверка", verdict="rework",
                                                    critical_security_issues=[new_issue("Токен в app.py")]))
        same = ("issue-type", "--project", "proj-a", "--issue", "sec-1", "--concerns", "code",
                "--reason", "Токен отозван")
        self.refused(*same, text="повторите команду с --confirm")
        self.assertIn("агент", self.ok_json("status", "--project", "proj-a")["security_issues"][0]["concerns_set_by"])
        confirmed = self.ok_json(*same, "--confirm")
        self.assertEqual(confirmed["concerns_set_by"], "владелец; это его решение, а не проверка")
        self.refused(*same, "--confirm", text="это ваше решение")


class TestValidate(CliTestCase):
    """T1.2: validate проверяет ответ как apply, но ничего не применяет."""

    def _write(self, name, payload):
        path = self.dir / name
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=2)
        path.write_text(text, encoding="utf-8")
        return path

    def _db_bytes(self):
        return Path(self.db).read_bytes()

    def test_valid_answer_ok_and_database_byte_identical(self):
        self.prepare()
        file = self.answer_file("предложение")
        before = self._db_bytes()
        result = run_cli(self.db, "validate", "--file", file)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(result.stdout, "OK\n")
        self.assertEqual(self._db_bytes(), before)
        # Ответ не применён проверкой: следующий apply принимает его как новый.
        applied = self.ok_json("apply", "--file", file)
        self.assertEqual((applied["applied"], applied["duplicate"]), (True, False))

    def test_malformed_json_reports_first_error_with_line_column_and_snippet(self):
        self.prepare()
        broken = self._write("broken.json",
                             '{\n  "type": "mission_proposal",\n  "goal": "незакрытая строка\n}\n')
        before = self._db_bytes()
        result = run_cli(self.db, "validate", "--file", broken)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("Traceback", result.stderr)
        self.assertRegex(result.stderr, r"строка 3, столбец \d+")
        self.assertIn("незакрытая строка", result.stderr)
        self.assertIn("^", result.stderr)
        self.assertEqual(self._db_bytes(), before)

    def test_schema_typo_names_the_field_with_context(self):
        self.prepare()
        self.ok("apply", "--file", self.answer_file("предложение"))
        answer = fill(self.ok("prompt", "--project", "proj-a"))
        answer["sumary"] = "опечатка вместо summary"
        file = self._write("executor.json", answer)
        before = self._db_bytes()
        result = run_cli(self.db, "validate", "--file", file)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("неизвестные поля: sumary", result.stderr)
        self.assertIn("Допустимые поля", result.stderr)
        self.assertRegex(result.stderr, r"Место ошибки \(строка \d+, столбец \d+\)")
        self.assertEqual(self._db_bytes(), before)

    def test_placeholder_refused_and_fenced_answer_accepted(self):
        self.prepare()
        answer = fill(self.ok("prompt", "--project", "proj-a"))
        fenced = self._write("fenced.json",
                             "```json\n" + json.dumps(answer, ensure_ascii=False) + "\n```")
        before = self._db_bytes()
        result = run_cli(self.db, "validate", "--file", fenced)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "OK"))
        with_placeholder = {**answer, "goal": placeholder("цель миссии")}
        file = self._write("placeholder.json", with_placeholder)
        self.refused("validate", "--file", file, text="незаполненные заглушки")
        self.assertEqual(self._db_bytes(), before)

    def test_validate_from_json_argument_and_stdin(self):
        self.prepare()
        raw = json.dumps(fill(self.ok("prompt", "--project", "proj-a")), ensure_ascii=False)
        before = self._db_bytes()
        self.assertEqual(run_cli(self.db, "validate", "--json", raw).stdout, "OK\n")
        self.assertEqual(run_cli(self.db, "validate", stdin=raw.encode("utf-8")).stdout, "OK\n")
        self.assertEqual(self._db_bytes(), before)
        self.assertTrue(self.ok_json("apply", "--json", raw)["applied"])


class TestInvalidAnswerCorrection(CliTestCase):
    """D-015: отказ валидации в ручном apply — карантин rejected/ и коррекция без попытки."""

    def _executor_step(self):
        self.prepare()
        self.ok("apply", "--file", self.answer_file("предложение"))
        return fill(self.ok("prompt", "--project", "proj-a"))

    def _write_answer(self, name, payload):
        path = self.dir / name
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=2)
        path.write_text(text, encoding="utf-8")
        return path

    def _events(self, event_type):
        history = self.ok_json("history", "--project", "proj-a", "--limit", "1000")
        return [event for event in history if event["event_type"] == event_type]

    def _rejected(self):
        return self.db.absolute().parent / "rejected"

    def _outbox(self):
        return self.db.absolute().parent / "outbox"

    def test_invalid_apply_quarantines_and_issues_correction(self):
        valid = self._executor_step()
        step_id = valid["step_id"]
        invalid = {**valid, "unexpected_field": 1}
        path = self._write_answer("executor.json", invalid)
        self.refused("apply", "--file", path, text="неизвестные поля: unexpected_field")
        self.assertFalse(path.exists())  # файл ушёл в карантин, а не остался молча в inbox
        quarantined = self._rejected() / "executor.json"
        self.assertEqual(json.loads(quarantined.read_text(encoding="utf-8")), invalid)
        reason = json.loads((self._rejected() / "executor.error.json").read_text(encoding="utf-8-sig"))
        self.assertIn("неизвестные поля: unexpected_field", reason["reason"])
        self.assertEqual(reason["expected_filename"], f"answer-{step_id}.json")
        self.assertEqual(reason["expected_type"], "executor_result")
        self.assertIn("summary", reason["allowed_fields"])
        self.assertIn("sha", reason["allowed_fields"])
        self.assertNotIn("result_text", reason["allowed_fields"])
        self.assertEqual(reason["step_id"], step_id)
        self.assertEqual(reason["correction_number"], 1)
        self.assertFalse(reason["attempt_consumed"])
        error_text = (self._rejected() / "executor.error.txt").read_text(encoding="utf-8-sig")
        self.assertIn(f"Ожидаемое имя файла: answer-{step_id}.json", error_text)
        self.assertIn("Допустимые поля:", error_text)
        correction = self._outbox() / f"correction-{step_id}-1.txt"
        text = correction.read_text(encoding="utf-8-sig")
        self.assertIn("Correction 1 of 3", text)
        self.assertIn("неизвестные поля: unexpected_field", text)  # ошибка из валидации, не слова владельца
        self.assertIn(f"answer-{step_id}.json", text)
        self.assertIn(step_id, text)
        detected, issued = self._events("invalid_answer_detected"), self._events("correction_issued")
        self.assertEqual((len(detected), len(issued)), (1, 1))
        self.assertEqual(issued[0]["details"]["correction_number"], 1)
        self.assertFalse(issued[0]["details"]["attempt_consumed"])
        # Шаг и попытка те же: исправленный ответ принимается следующим apply.
        self.assertEqual(fill(self.ok("prompt", "--project", "proj-a"))["step_id"], step_id)
        applied = self.ok_json("apply", "--file", self._write_answer("good.json", valid))
        self.assertTrue(applied["applied"])
        self.assertEqual(len(self._events("invalid_answer_corrected")), 1)

    def test_broken_json_apply_quarantines_and_issues_correction(self):
        valid = self._executor_step()
        path = self._write_answer("broken.json", '{\n  "summary": "незакрытая строка\n}\n')
        self.refused("apply", "--file", path, text="Некорректный JSON")
        self.assertTrue((self._rejected() / "broken.json").is_file())
        reason = json.loads((self._rejected() / "broken.error.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(reason["step_id"], valid["step_id"])  # единственный открытый шаг
        self.assertEqual(reason["correction_number"], 1)
        self.assertTrue((self._outbox() / f"correction-{valid['step_id']}-1.txt").is_file())

    def test_third_correction_pauses_step_with_escalation(self):
        valid = self._executor_step()
        invalid = {**valid, "unexpected_field": 1}
        for number in (1, 2, 3):
            self.refused("apply", "--file", self._write_answer("executor.json", invalid),
                         text="коррекция 3 из 3" if number == 3 else "неизвестные поля")
        for number in (1, 2, 3):
            self.assertTrue((self._outbox() / f"correction-{valid['step_id']}-{number}.txt").is_file())
        third = sorted(self._events("correction_issued"), key=lambda event: event["id"])[-1]
        self.assertTrue(third["details"]["paused_after_correction"])
        self.assertEqual(third["details"]["escalation"], "owner")
        self.assertTrue(self.ok_json("status", "--project", "proj-a")["mission"]["paused"])
        # В паузе валидный ответ не карантинится: файл на месте, после resume применяется.
        good = self._write_answer("executor.json", valid)
        self.refused("apply", "--file", good, text="приостановлен")
        self.assertTrue(good.is_file())
        self.assertEqual(len(self._events("invalid_answer_detected")), 3)
        self.ok("resume", "--project", "proj-a")
        self.assertTrue(self.ok_json("apply", "--file", good)["applied"])
        self.assertEqual(len(self._events("invalid_answer_corrected")), 1)


class TestHandoff(CliTestCase):
    """T2.1: handoff печатает короткую карточку владельцу, техпромпт — файлом в outbox."""

    def _step_id(self):
        prompt = self.ok("prompt", "--project", "proj-a")
        return re.search(r"Step \(step_id\): (\S+)", prompt).group(1)

    def _prompt_file(self, step_id):
        return Path(self.db).absolute().parent / "outbox" / f"prompt-{step_id}.txt"

    def test_card_is_short_and_tech_prompt_file_is_created(self):
        self.prepare()
        self.ok("apply", "--file", self.answer_file("предложение"))  # открытый шаг — Executor
        tech = self.ok("prompt", "--project", "proj-a")
        step_id = re.search(r"Step \(step_id\): (\S+)", tech).group(1)
        before = Path(self.db).read_bytes()
        card = self.ok("handoff", "--project", "proj-a")
        # Карточка короткая и не содержит технический промпт целиком.
        self.assertLess(len(card), len(tech))
        self.assertNotIn('"files_changed"', card)
        self.assertIn("Executor", card)
        self.assertIn("card-1", card)
        self.assertIn("попытка 1", card)
        self.assertIn(step_id, card)
        self.assertRegex(card, r"AO-EXECUTOR-\d+")
        self.assertIn("Стартовая фраза", card)
        self.assertIn("Больше ничего делать не нужно", card)
        self.assertNotIn("supabase-local-bridge", card)  # режим доступа не задан
        # Полный техпромпт лежит файлом в outbox рядом с базой, путь — в карточке.
        file = self._prompt_file(step_id)
        self.assertTrue(file.is_file())
        self.assertIn(str(file), card)
        self.assertEqual(" ".join(file.read_text(encoding="utf-8-sig").split()), " ".join(tech.split()))
        # База не изменилась.
        self.assertEqual(Path(self.db).read_bytes(), before)

    def test_direct_handoff_card_is_unchanged(self):
        self.prepare()
        self.ok("project-set", "--project", "proj-a", "--access-mode", "direct", "--host-name", "DESKTOP-DIRECT1")
        step_id = self._step_id()
        file = self._prompt_file(step_id)
        card = self.ok("handoff", "--project", "proj-a")
        # Для direct сохраняется весь прежний текст карточки, а не только путь.
        self.assertEqual(card, (
            "Агент: Reviewer (этап mission_proposal)\n"
            "Проект: Проект (proj-a); миссия: mission-a\n"
            f"Шаг: {step_id}\n"
            "Чат: назовите новый чат «AO-REVIEWER-01» "
            "(или переиспользуйте чат с таким названием, если он уже есть).\n"
            "Стартовая фраза для чата:\n"
            f"Ты — Reviewer у оркестратора, шаг {step_id}. Открой файл «{file}» — там полный технический промпт для тебя.\n"
            "Выполни его точно и верни один JSON-объект ответа.\n"
            f"Полный технический промпт: {file}\n"
            "Больше ничего делать не нужно: агент сам заберёт промпт из этого файла.\n"
        ))
        self.assertNotIn("supabase-local-bridge", card)
        self.assertNotIn("через мост", card)
        self.assertNotIn("DESKTOP-DIRECT1", card)
        self.assertTrue(file.is_file())

    def test_bridge_handoff_starter_has_link_instructions_and_pc_path(self):
        self.prepare()
        # Регистр и внешние пробелы обрабатываются так же, как в техпромпте.
        self.ok("project-set", "--project", "proj-a", "--host-name", "DESKTOP-TEST1",
                "--access-mode", "  ThRoUgH ThE BrIdGe  ")
        # Bridge-проект принимает прямой apply --file только под каноническим именем (D-010).
        proposal = fill(self.ok("prompt", "--project", "proj-a"))
        proposal_file = self.dir / f"answer-{proposal['step_id']}.json"
        proposal_file.write_text(json.dumps(proposal, ensure_ascii=False), encoding="utf-8")
        self.ok("apply", "--file", proposal_file)  # открытый шаг — Executor
        tech = self.ok("prompt", "--project", "proj-a")
        step_id = re.search(r"Step \(step_id\): (\S+)", tech).group(1)
        file = self._prompt_file(step_id)
        before = Path(self.db).read_bytes()
        card = self.ok("handoff", "--project", "proj-a")
        starter = card.split("Стартовая фраза для чата:\n", 1)[1].split("\nПолный технический промпт:", 1)[0]
        self.assertEqual(starter.count("\n"), 1)  # стартовая фраза по-прежнему из двух строк
        self.assertIn("https://github.com/Creative36711/supabase-local-bridge", starter)
        self.assertIn("DESKTOP-TEST1", starter)
        self.assertIn("README.md и AGENTS.md", starter)
        self.assertIn("через мост открой указанный файл промпта из outbox на ПК", starter)
        self.assertIn("Если мост недоступен, скажи об этом прямо", starter)
        self.assertIn(str(file), starter)
        self.assertIn(f"Полный технический промпт: {file}", card)
        self.assertEqual(" ".join(file.read_text(encoding="utf-8-sig").split()), " ".join(tech.split()))
        self.assertEqual(Path(self.db).read_bytes(), before)
        # Повтор использует тот же файл и снова выдаёт полную стартовую фразу.
        original = file.read_bytes()
        again = self.ok("handoff", "--project", "proj-a")
        self.assertIn("не перезаписывался", again)
        self.assertIn("https://github.com/Creative36711/supabase-local-bridge", again)
        self.assertIn(str(file), again)
        self.assertEqual(file.read_bytes(), original)
        self.assertEqual(Path(self.db).read_bytes(), before)

    def test_bridge_handoff_without_host_still_explains_access(self):
        self.prepare()
        self.ok("project-set", "--project", "proj-a", "--access-mode", "through the bridge")
        step_id = self._step_id()
        card = self.ok("handoff", "--project", "proj-a")
        starter = card.split("Стартовая фраза для чата:\n", 1)[1].split("\nПолный технический промпт:", 1)[0]
        self.assertIn("ПК владельца", starter)
        self.assertIn("https://github.com/Creative36711/supabase-local-bridge", starter)
        self.assertIn("outbox", starter)
        self.assertIn(str(self._prompt_file(step_id)), starter)

    def test_unrecognized_access_mode_does_not_add_bridge(self):
        self.prepare()
        self.ok("project-set", "--project", "proj-a", "--access-mode", "not through the bridge")
        card = self.ok("handoff", "--project", "proj-a")
        self.assertNotIn("supabase-local-bridge", card)
        self.assertNotIn("через мост", card)

    def test_step_label_is_substituted_instead_of_suggested_name(self):
        self.prepare()  # открыт шаг Reviewer
        self.ok("label-set", "--project", "proj-a", "--role", "reviewer", "--label", "AO-REV-01")
        self.ok("project-select", "proj-a")
        card = self.ok("handoff")  # проект — выбранный, как у prompt
        self.assertIn("AO-REV-01", card)
        self.assertIn("переиспользуйте чат с этой меткой", card)
        self.assertNotIn("AO-REVIEWER-", card)

    def test_repeat_handoff_reuses_file_and_refuses_foreign_content(self):
        self.prepare()
        file = self._prompt_file(self._step_id())
        self.ok("handoff", "--project", "proj-a")
        created = file.read_bytes()
        again = self.ok("handoff", "--project", "proj-a")
        self.assertIn("не перезаписывался", again)
        self.assertEqual(file.read_bytes(), created)
        file.write_text("чужие данные", encoding="utf-8")
        self.refused("handoff", "--project", "proj-a", text="уже существует")
        self.assertEqual(file.read_text(encoding="utf-8"), "чужие данные")

    def test_tech_prompt_mentions_optional_bridge(self):
        self.prepare()
        tech = self.ok("prompt", "--project", "proj-a")
        self.assertIn("https://github.com/Creative36711/supabase-local-bridge", tech)
        self.assertIn("it is optional", " ".join(tech.split()))


class TestDocumentation(unittest.TestCase):
    def test_readme_mentions_every_command(self):
        readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
        # У длинного имени описание стоит на следующей строке.
        listed = re.findall(r"^    ([a-z-]+)(?: |$)", run_cli("x.db", "--help").stdout, re.MULTILINE)
        self.assertGreater(len(listed), 15)
        # Все недостающие команды называются сразу; текст README в сообщение не попадает.
        missing = [command for command in listed if command not in readme]
        self.assertEqual(missing, [], "README не называет команды: " + ", ".join(missing))


if __name__ == "__main__":
    unittest.main()
