"""Общие части тестов: временные базы и ответы агентов. Сеть не нужна, данные вымышленные."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from arena_orchestrator.database import initialize
from arena_orchestrator.errors import OrchestratorError
from arena_orchestrator.store import Store

ROOT = Path(__file__).resolve().parents[1]
REPO = "https://example.invalid/fictional-widget"
BASE = "b0" * 20
LEGACY_SQL = (ROOT / "tests" / "legacy_0_1_0.sql").read_text(encoding="utf-8")  # база версии 0.1.0
PREVIOUS_SQL = (ROOT / "tests" / "legacy_0_2_1.sql").read_text(encoding="utf-8")  # база версии 0.2.1
SAME_SCHEMA_SQL = (ROOT / "tests" / "legacy_0_3_0.sql").read_text(encoding="utf-8")  # база версии 0.3.0
EXPLAINED_SQL = (ROOT / "tests" / "legacy_0_3_1.sql").read_text(encoding="utf-8")  # база версии 0.3.1


def card(card_id="card-1", code_change=True, criteria=("greet() возвращает «Привет»",)):
    return {"id": card_id, "title": f"Карточка {card_id}", "description": f"Описание {card_id}",
            "criteria": list(criteria), "code_change": code_change}


def new_issue(description, concerns="code"):
    return {"description": description, "concerns": concerns}


def template_of(prompt):
    """Шаблон ответа — единственный JSON, который начинается в промпте с начала строки."""
    return json.loads(prompt[prompt.index("\n{\n"):prompt.index("\n}\n") + 2])


def fill(prompt, **changes):
    """Ответить на промпт, как это сделал бы агент: заполнить шаблон, при желании изменив поля."""
    answer = template_of(prompt)
    answer.update(_FILLERS[answer["type"]](answer, prompt, changes.get("verdict", "pass")))
    answer.update(changes)
    return answer


def _fill_executor(answer, prompt, verdict):
    if "result_text" in answer:
        return {"summary": "Готово", "result_text": "Текст результата"}
    return {"summary": "Готово", "files_changed": ["widget.py"], "branch": "work", "pushed": True,
            "sha": hashlib.sha1(answer["step_id"].encode()).hexdigest()}  # у каждого шага свой коммит


def _fill_auditor(answer, prompt, verdict):
    def confirmed(items):
        return [{**item, "basis": "Проверено запуском"} for item in items] if verdict == "pass" else []
    checked = {"sha": re.search(r"Checked SHA: (\w+)", prompt).group(1)} if "sha" in answer else {}
    compared = {"unavailable_commits": []} if "unavailable_commits" in answer else {}
    # Rework обязан нести непустой blocking_findings (любая попытка, любая
    # карточка): подмешиваем один валидный finding по умолчанию; явный
    # blocking_findings в changes у теста перекрывает его через update в fill().
    findings = ([{"id": "finding-1", "file": "widget.py",
                  "symptom": "Дефект в работе виджета",
                  "failing_check": "аудиторская проверка результата",
                  "required_fix": "Исправить дефект"}]
                if verdict == "rework" else [])
    return {
        **checked,
        **compared,
        "blocking_findings": findings,
        "verdict": verdict,
        "criteria_results": [{**item, "result": "met", "basis": "Тесты прошли"}
                             for item in answer["criteria_results"]],
        "remarks": [],
        "resolved_remarks": confirmed(answer["resolved_remarks"]),
        "clarification_question": None,
        "critical_security_issues": [],
        "resolved_security_issues": confirmed(answer["resolved_security_issues"]),
    }


_FILLERS = {
    "mission_proposal": lambda answer, prompt, verdict: {"goal": "Добавить приветствие", "cards": [card()]},
    "executor_result": _fill_executor,
    "auditor_result": _fill_auditor,
    "clarification_answer": lambda answer, prompt, verdict: {"answer": "Да, достаточно одной строки."},
    "final_acceptance": lambda answer, prompt, verdict: {
        "decision": "accept", "remarks": [], "critical_security_issues": [],
        "card_reviews": [{**item, "result": "confirmed", "basis": "Проверил diff"}
                         for item in answer["card_reviews"]],
        # Открытые миноры миссии (D-11) шаблон требует диспозиции по каждому;
        # обычный путь проверки отклоняет их как некритичные.
        **({"minor_dispositions": [{"issue": item["issue"], "disposition": "dismiss",
                                     "basis": "Минор не блокирует приёмку"}
                                    for item in answer["minor_dispositions"]]}
           if "minor_dispositions" in answer else {})},
}


def dump(path):
    """Всё логическое содержимое базы — чтобы сравнить состояние до и после операции."""
    with closing(sqlite3.connect(path)) as conn:
        return list(conn.iterdump())


def files_in(directory):
    """Имена и точное содержимое файлов каталога."""
    return {path.name: path.read_bytes() for path in Path(directory).iterdir() if path.is_file()}


class TempDirTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.dir = Path(temporary.name)
        self.db = self.dir / "orch.db"


class StoreTestCase(TempDirTestCase):
    """Готовая пустая база и короткие операции над проектом ``proj-a``."""

    def setUp(self):
        super().setUp()
        initialize(self.db)
        self.store = Store(self.db)

    def start(self, cards=None, project="proj-a", mission="mission-a"):
        """Проект с миссией, предложение Reviewer уже принято."""
        self.store.create_project("Проект", f"{REPO}-{project}", project)
        self.store.new_mission(project, "Добавить приветствие", BASE, mission)
        self.apply(project, cards=cards or [card()])

    def answer(self, project="proj-a", **changes):
        return fill(self.store.next_prompt(project), **changes)

    def apply(self, project="proj-a", **changes):
        return self.store.apply_result(self.answer(project, **changes))

    def stage(self, project="proj-a"):
        return self.store.status(project)["mission"]["stage"]

    def issues(self, project="proj-a"):
        return {issue["id"]: issue["status"] for issue in self.store.status(project)["security_issues"]}

    def assert_refused(self, action, text="", error=OrchestratorError):
        """Отказ с понятным текстом, после которого база точно такая же, как до него."""
        before = dump(self.db)
        with self.assertRaises(error) as caught:
            action()
        self.assertIn(text, str(caught.exception))
        self.assertEqual(dump(self.db), before)

    def assert_answer_refused(self, payload, text="", error=OrchestratorError):
        self.assert_refused(lambda: self.store.apply_result(payload), text, error)


def run_cli(db, *args, **options):
    """Запустить программу отдельным процессом. Её вывод — всегда UTF-8, в Windows со строками ``CR LF``."""
    return finish(start_cli(db, *args, **options))


def start_cli(db, *args, env=None, stdout=subprocess.PIPE, stdin=b""):
    process = subprocess.Popen(
        [sys.executable, "-m", "arena_orchestrator", "--db", str(db), *map(str, args)],
        cwd=ROOT, env={**os.environ, **(env or {})}, stdin=subprocess.PIPE, stdout=stdout,
        stderr=subprocess.PIPE)
    process.input = stdin
    return process


def finish(process):
    out, err = ((stream or b"").decode("utf-8").replace("\r\n", "\n")
                for stream in process.communicate(process.input, timeout=60))
    return subprocess.CompletedProcess(process.args, process.returncode, out, err)
