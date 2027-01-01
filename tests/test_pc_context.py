"""T3.1: необязательный контекст ПК проекта в промптах всех ролей (UI-PILOT-04)."""

from __future__ import annotations

import json
import sqlite3
import unittest
from contextlib import closing

from arena_orchestrator import database
from arena_orchestrator.answers import KINDS
from arena_orchestrator.errors import ValidationError
from support import BASE, REPO, StoreTestCase, new_issue, run_cli, template_of

AUDITS = (
    {"verdict": "clarification", "clarification_question": "Вопрос?"},
    {"verdict": "rework", "remarks": ["Замечание"], "critical_security_issues": [new_issue("Утечка")]},
    {},
)

BLOCK = (
    "Local PC context (for convenience):\n"
    "- PC host: DESKTOP-FHOJ58S\n"
    r"- Repository folder on the PC: C:\work\widget" "\n"
    "- Access mode: through the bridge\n"
    "- The optional bridge from the files section is how to reach this PC in this mode."
)


class TestPcContext(StoreTestCase):
    def walk(self):
        """Пройти все стадии, отдавая промпт каждой до ответа на него."""
        audits = iter(AUDITS)
        while self.store.status("proj-a")["mission"]["status"] == "active":
            prompt = self.store.next_prompt("proj-a")
            kind = template_of(prompt)["type"]
            yield kind, prompt
            self.apply(**(next(audits) if kind == "auditor_result" else {}))

    def test_prompt_without_pc_context_is_byte_identical(self):
        self.start()  # proj-a без контекста ПК, открыт шаг Executor
        before = self.store.next_prompt("proj-a")
        self.assertNotIn("Local PC context", before)
        # Заголовок ровно прежний: после строки репозитория сразу миссия.
        self.assertIn(f"Project repository — the only one: {REPO}-proj-a\nMission: mission-a\n", before)
        # Задать и снять контекст — промпт снова байт-в-байт прежний.
        self.store.set_project_pc_context("proj-a", {"host_name": "DESKTOP-TEST1"})
        self.assertIn("- PC host: DESKTOP-TEST1", self.store.next_prompt("proj-a"))
        self.store.set_project_pc_context("proj-a", {"host_name": ""})
        self.assertEqual(self.store.next_prompt("proj-a"), before)

    def test_pc_context_block_appears_in_all_roles(self):
        self.store.create_project("Проект", "https://example.invalid/r", "proj-a",
                                  repo_folder=r"C:\work\widget", host_name="DESKTOP-FHOJ58S",
                                  access_mode="through the bridge")
        self.store.new_mission("proj-a", "Добавить приветствие", BASE, "mission-a")
        seen = set()
        for kind, prompt in self.walk():
            seen.add(kind)
            with self.subTest(kind=kind):
                self.assertIn(BLOCK, prompt)
                # Ссылка на мост остаётся единственной — из общего раздела файлов.
                self.assertEqual(prompt.count("supabase-local-bridge"), 1)
        self.assertEqual(seen, set(KINDS))

    def test_partial_context_shows_only_given_fields(self):
        self.store.create_project("Проект", "https://example.invalid/r", "proj-a", host_name="DESKTOP-ONLY1")
        self.store.new_mission("proj-a", "Добавить приветствие", BASE, "mission-a")
        prompt = self.store.next_prompt("proj-a")
        self.assertIn("Local PC context (for convenience):\n- PC host: DESKTOP-ONLY1\nMission:", prompt)
        self.assertNotIn("Repository folder", prompt)
        self.assertNotIn("Access mode:", prompt)

    def test_secrets_are_refused(self):
        for kwargs in ({"host_name": "password=123"},
                       {"repo_folder": "https://user:pass@example.invalid/repo"},
                       {"access_mode": "api_token=abc"},
                       {"host_name": "токен123"}):
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(ValidationError, "секрет"):
                self.store.create_project("Проект", REPO, "proj-secret", **kwargs)
        self.start()
        with self.assertRaisesRegex(ValidationError, "секрет"):
            self.store.set_project_pc_context("proj-a", {"access_mode": "мой пароль"})

    def test_cli_create_set_and_clear(self):
        created = run_cli(self.db, "project-create", "--name", "Проект", "--repo", REPO, "--id", "proj-a",
                          "--host-name", "DESKTOP-CLI1", "--repo-folder", r"D:\repos\widget",
                          "--access-mode", "direct")
        self.assertEqual(created.returncode, 0, created.stderr)
        project = json.loads(created.stdout)
        self.assertEqual((project["host_name"], project["repo_folder"], project["access_mode"]),
                         ("DESKTOP-CLI1", r"D:\repos\widget", "direct"))
        # Подсказка про секреты есть в --help именно там, где поля задаются.
        help_text = run_cli(self.db, "project-create", "--help").stdout
        self.assertIn("--repo-folder", help_text)
        self.assertIn("Не указывайте пароли", " ".join(help_text.split()))
        # project-set: пустая строка снимает только названное поле.
        cleared = run_cli(self.db, "project-set", "--project", "proj-a", "--host-name", "")
        self.assertEqual(cleared.returncode, 0, cleared.stderr)
        project = json.loads(cleared.stdout)
        self.assertIsNone(project["host_name"])
        self.assertEqual(project["repo_folder"], r"D:\repos\widget")
        # Без полей — явный отказ; с секретом — отказ с причиной, без traceback.
        refused = run_cli(self.db, "project-set", "--project", "proj-a")
        self.assertEqual(refused.returncode, 2)
        self.assertIn("Укажите хотя бы одно поле", refused.stderr)
        secret = run_cli(self.db, "project-set", "--project", "proj-a", "--access-mode", "token=xyz")
        self.assertEqual(secret.returncode, 2)
        self.assertIn("секрет", secret.stderr)
        self.assertNotIn("Traceback", secret.stderr)

    def test_schema4_database_migrates_to_current(self):
        path = self.dir / "old.db"
        database.initialize(path)
        with closing(sqlite3.connect(path)) as conn:
            # Сначала убрать объекты схем 9, 8, 7 и 6, затем контекст ПК (схема 5).
            conn.execute("DROP TABLE IF EXISTS skill_candidates")
            conn.execute("DROP TABLE IF EXISTS skills")
            conn.execute("DROP TABLE IF EXISTS project_roles")
            conn.execute("DROP TABLE minor_remarks")
            conn.execute("ALTER TABLE missions DROP COLUMN phase_id")
            conn.execute("DROP TABLE phases")
            conn.execute("ALTER TABLE projects DROP COLUMN operator_note")
            for column in ("repo_folder", "host_name", "access_mode"):
                conn.execute(f"ALTER TABLE projects DROP COLUMN {column}")
            conn.execute("PRAGMA user_version = 4")
            conn.commit()
        self.assertEqual(database.inspect(path), database.PREVIOUS4)
        self.assertTrue(database.migrate(path)["migrated"])
        self.assertEqual(database.inspect(path), database.CURRENT)
        with closing(sqlite3.connect(path)) as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(projects)")}
        self.assertTrue({"repo_folder", "host_name", "access_mode"} <= columns)


if __name__ == "__main__":
    unittest.main()
