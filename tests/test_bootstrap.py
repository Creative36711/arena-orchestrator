"""Карточка 5 Этапа 2: планировочная (bootstrap) первая миссия проекта.

Bootstrap-миссия не выполняет код: Reviewer читает черновые документы по
путям из цели и возвращает план проекта (инварианты, варианты, фазы с
гейтами, первую миссию); карточки самой миссии текстовые, файлы репозитория
не меняются, result_sha остаётся базовым.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import unittest
from contextlib import closing, contextmanager
from pathlib import Path

from arena_orchestrator.errors import StateError, ValidationError
from support import BASE, REPO, ROOT, StoreTestCase, card, fill, run_cli, template_of


def bootstrap_plan():
    return {
        "invariants": ["Программа не меняет файлы в планировочной миссии"],
        "variants": ["Один проект — одна активная миссия"],
        "phases": [{"name": "Фаза 1", "gates": ["Целевые тесты зелёные"]}],
        "first_mission": {
            "goal": "Первая рабочая миссия проекта",
            "cards": [card("first-1")],
        },
    }


SKIPPED_DIRECTORIES = ("__pycache__", ".pytest_cache", ".mypy_cache")


def repository_digest(root: Path = ROOT):
    """Отпечаток файлов репозитория: путь и SHA-256 содержимого, без служебных каталогов.

    Планировочная миссия не должна менять файлы проекта, а не «только свою
    базу». Отпечаток берётся до и после потока, поэтому он не зависит от того,
    что уже лежит в рабочем каталоге, и не требует git. ``root`` существует для
    самопроверки: тот же отпечаток по временному каталогу доказывает, что
    проверка замечает изменение и появление файла.
    """
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if ".git" in relative.parts or any(part in SKIPPED_DIRECTORIES for part in relative.parts):
            continue
        if not path.is_file():
            continue
        digest.update(str(relative).replace("\\", "/").encode("utf-8"))
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


@contextmanager
def tracked_connections():
    """Перехватить открытия sqlite3 на время блока и удержать ссылки на соединения.

    Ссылки удерживаются намеренно: sqlite3 закрывает соединение при сборке мусора,
    поэтому без удержания проверка «все закрыты» была бы зелёной случайно, а не
    потому, что код закрыл соединение сам.
    """
    original = sqlite3.connect
    opened = []

    def connect(*args, **options):
        connection = original(*args, **options)
        opened.append(connection)
        return connection

    sqlite3.connect = connect
    try:
        yield opened
    finally:
        sqlite3.connect = original


def still_open(connections):
    """Номера соединений, которые не закрыты: закрытое соединение отвергает запрос."""
    result = []
    for number, connection in enumerate(connections):
        try:
            connection.execute("select 1")
        except sqlite3.ProgrammingError:  # «Cannot operate on a closed database»
            continue
        result.append(number)
    return result


class BootstrapCase(StoreTestCase):
    """Проект proj-a и общий планировочный поток bootstrap для нескольких проверок."""

    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")

    def start_bootstrap(self):
        self.store.new_mission(
            "proj-a", "Черновые документы: docs/draft.md, docs/ideas.md",
            BASE, "mission-a", bootstrap=True)

    def proposal(self, **changes):
        return fill(self.store.next_prompt("proj-a"), **changes)

    def text_card(self):
        return card(code_change=False)

    def run_bootstrap_flow(self):
        """Планировочный поток целиком: от цели миссии до завершённой миссии."""
        self.start_bootstrap()
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("Bootstrap (planning-only) mission", prompt)

        template = template_of(prompt)
        self.assertIn("plan", template)
        self.assertEqual(template["plan"]["phases"][0]["gates"], [template["plan"]["phases"][0]["gates"][0]])
        self.assertFalse(template["cards"][0]["code_change"])
        self.assertTrue(self.store.status("proj-a")["mission"]["bootstrap"])

        applied = self.store.apply_result(
            self.proposal(cards=[self.text_card()], plan=bootstrap_plan()))
        self.assertTrue(applied["applied"])
        self.assertEqual(self.stage(), "awaiting_executor")

        # Шаг исполнителя — текстовый: результата коммита здесь нет по построению.
        executor_template = template_of(self.store.next_prompt("proj-a"))
        self.assertIn("result_text", executor_template)
        self.assertNotIn("sha", executor_template)

        self.apply("proj-a")  # executor (текст)
        self.apply("proj-a")  # auditor
        self.apply("proj-a")  # final acceptance
        mission = self.store.status("proj-a")["mission"]
        self.assertEqual(mission["status"], "completed")
        self.assertEqual(mission["result_sha"], BASE)

        # План сохранён в событии принятого proposal и в самом ответе. Соединение
        # закрывается явно: `with sqlite3.connect(...)` коммитит, но не закрывает,
        # а Windows не удаляет orch.db, пока файл открыт (WinError 32 в очистке
        # TemporaryDirectory после теста).
        with closing(sqlite3.connect(self.db)) as conn:
            event = conn.execute(
                "SELECT details_json FROM events WHERE mission_id = 'mission-a'"
                " AND event_type = 'mission_proposal_applied'").fetchone()[0]
            expected_plan = bootstrap_plan()
            expected_plan["phases"][0]["gates_version"] = 1  # фаза плана разбирается как phase-create
            self.assertEqual(json.loads(event)["plan"], expected_plan)


class TestBootstrap(BootstrapCase):
    def test_bootstrap_flow_is_planning_only_and_changes_no_files(self):
        self.run_bootstrap_flow()

    def test_bootstrap_proposal_requires_plan(self):
        self.start_bootstrap()
        payload = self.proposal(cards=[self.text_card()])
        del payload["plan"]

        self.assert_answer_refused(payload, "plan", ValidationError)
        self.assertEqual(self.stage(), "mission_proposal")

    def test_bootstrap_proposal_with_code_card_is_refused(self):
        self.start_bootstrap()
        payload = self.proposal(cards=[card()], plan=bootstrap_plan())

        self.assert_answer_refused(payload, "bootstrap", ValidationError)
        self.assertEqual(self.stage(), "mission_proposal")

    def test_bootstrap_plan_phases_need_gates(self):
        self.start_bootstrap()
        plan = bootstrap_plan()
        plan["phases"] = [{"name": "Фаза без гейтов"}]
        payload = self.proposal(cards=[self.text_card()], plan=plan)

        self.assert_answer_refused(payload, "gates", ValidationError)

    def test_bootstrap_plan_first_mission_needs_cards(self):
        self.start_bootstrap()
        plan = bootstrap_plan()
        plan["first_mission"]["cards"] = []
        payload = self.proposal(cards=[self.text_card()], plan=plan)

        self.assert_answer_refused(payload, "first_mission.cards", ValidationError)

    def test_bootstrap_is_only_the_first_mission(self):
        self.store.new_mission("proj-a", "Обычная цель", BASE, "mission-a")
        self.assert_refused(
            lambda: self.store.new_mission("proj-a", "Цель", BASE, "mission-b", bootstrap=True),
            "bootstrap", StateError)

        self.store.stop_mission("proj-a", "остановлена владельцем")
        self.assert_refused(
            lambda: self.store.new_mission("proj-a", "Цель", BASE, "mission-b", bootstrap=True),
            "bootstrap", StateError)

    def test_normal_mission_has_no_plan_and_rejects_it(self):
        self.store.new_mission("proj-a", "Обычная цель", BASE, "mission-a")
        prompt = self.store.next_prompt("proj-a")
        self.assertNotIn("Bootstrap (planning-only)", prompt)
        self.assertNotIn("plan", template_of(prompt))
        self.assertFalse(self.store.status("proj-a")["mission"]["bootstrap"])

        payload = fill(prompt, plan=bootstrap_plan())
        self.assert_answer_refused(payload, "только в планировочной", ValidationError)

    def test_cli_bootstrap_flag(self):
        created = run_cli(
            self.db, "new-mission", "--project", "proj-a",
            "--goal", "Документы: docs/draft.md", "--base-sha", BASE,
            "--id", "mission-a", "--bootstrap")
        self.assertEqual(created.returncode, 0, created.stderr)
        mission = self.store.status("proj-a")["mission"]
        self.assertTrue(mission["bootstrap"])
        self.assertEqual(mission["stage"], "mission_proposal")


class TestBootstrapLeavesRepositoryAlone(BootstrapCase):
    """Критерий 3: планировочная миссия не трогает файлы репозитория.

    Отпечаток репозитория берётся до и после всего потока bootstrap, поэтому
    проверка видит любой файл, который миссия могла бы записать, — а не только
    заявленный в карточке. Шаг Executor в такой миссии текстовый: поля коммита
    и непустой files_changed отклоняются, так что кодовая работа через bootstrap
    невозможна по построению.
    """

    def test_bootstrap_flow_leaves_repository_files_unchanged(self):
        before = repository_digest()
        self.run_bootstrap_flow()
        self.assertEqual(repository_digest(), before, "планировочная миссия изменила файлы репозитория")

    def test_repository_digest_notices_a_changed_file(self):
        # Самопроверка отпечатка: он обязан меняться от изменения и от появления файла.
        probe = self.dir / "probe"
        probe.mkdir()
        (probe / "one.txt").write_text("1", encoding="utf-8")
        before = repository_digest(probe)
        (probe / "one.txt").write_text("2", encoding="utf-8")
        self.assertNotEqual(repository_digest(probe), before)
        self.assertEqual(repository_digest(probe), repository_digest(probe))
        (probe / "two.txt").write_text("3", encoding="utf-8")
        self.assertNotEqual(repository_digest(probe), before)

    def test_bootstrap_executor_answer_cannot_claim_a_commit(self):
        self.start_bootstrap()
        self.store.apply_result(self.proposal(cards=[self.text_card()], plan=bootstrap_plan()))
        prompt = self.store.next_prompt("proj-a")
        for changes in ({"sha": BASE, "branch": "work", "pushed": True},
                        {"files_changed": ["docs/draft.md"]}):
            with self.subTest(changes=sorted(changes)):
                self.assert_answer_refused(fill(prompt, **changes), "карточка не меняет код",
                                           ValidationError)
        self.assertEqual(self.stage(), "awaiting_executor")


class TestBootstrapConnectionLifetime(BootstrapCase):
    """Регрессия по замечанию приёмки: Windows не удаляет orch.db, пока файл открыт.

    Утёкшее соединение роняло очистку TemporaryDirectory (PermissionError
    [WinError 32]) уже после теста, поэтому падал не тот тест, в котором была
    ошибка, и только на Windows. Проверки ниже одинаковы на всех платформах:
    соединения перехватываются и удерживаются, а закрытость спрашивается у самого
    соединения. Со старым `with sqlite3.connect(...)` (коммит без закрытия) обе
    проверки краснеют и на Linux, где удаление открытого файла молча удаётся.
    """

    def test_bootstrap_flow_closes_every_connection(self):
        with tracked_connections() as opened:
            self.run_bootstrap_flow()
        self.assertNotEqual(opened, [])  # соединения действительно открывались
        self.assertEqual(still_open(opened), [], "соединение осталось открытым до очистки каталога")

    def test_refused_bootstrap_proposal_closes_every_connection(self):
        # Отказ — тоже путь планировочного потока: соединения закрываются и на ошибке.
        with tracked_connections() as opened:
            self.start_bootstrap()
            payload = self.proposal(cards=[self.text_card()])
            del payload["plan"]
            self.assert_answer_refused(payload, "plan", ValidationError)
        self.assertEqual(still_open(opened), [], "соединение осталось открытым после отказа")

    def test_bootstrap_flow_leaves_database_deletable(self):
        # Прямой аналог WinError 32: на Windows удаление открытого файла не проходит.
        # Без удержания соединений проверка ловит именно незакрытый файл, а не GC.
        self.run_bootstrap_flow()
        self.db.unlink()


if __name__ == "__main__":
    unittest.main()
