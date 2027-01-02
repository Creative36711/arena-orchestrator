"""Карточка 2 Этапа 4: skills-inbox, SKILL.md формат и потолок 15 активных скиллов.

1. skill_candidates из ответов агентов попадают в inbox-таблицу с информацией о миссии
2. skills-inbox показывает DUE ровно при 2 и более разных миссиях для одного slug
3. SKILL.md требует front-matter и verify-команду, и активных скиллов не более 15
"""

from __future__ import annotations

import sqlite3
import unittest
from contextlib import closing

from arena_orchestrator import database
from arena_orchestrator.answers import _read_skill_candidates
from arena_orchestrator.errors import ValidationError
from arena_orchestrator.store import Store, _validate_skill_md
from support import BASE, REPO, StoreTestCase, TempDirTestCase, run_cli


class TestSkillCandidatesParsing(unittest.TestCase):
    """Тесты парсинга skill_candidates из ответов агентов."""

    def test_empty_skill_candidates(self):
        self.assertEqual(_read_skill_candidates(None), [])
        self.assertEqual(_read_skill_candidates([]), [])

    def test_valid_skill_candidates(self):
        candidates = _read_skill_candidates([
            {"slug": "test-skill", "why": "Reason", "commands": ["cmd1"]}
        ])
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["slug"], "test-skill")
        self.assertEqual(candidates[0]["why"], "Reason")
        self.assertEqual(candidates[0]["commands"], ["cmd1"])

    def test_multiple_valid_candidates(self):
        candidates = _read_skill_candidates([
            {"slug": "skill-1", "why": "Reason 1", "commands": ["cmd1"]},
            {"slug": "skill-2", "why": "Reason 2", "commands": ["cmd2"]},
        ])
        self.assertEqual(len(candidates), 2)
        self.assertEqual(candidates[0]["slug"], "skill-1")
        self.assertEqual(candidates[1]["slug"], "skill-2")

    def test_duplicate_slug_rejected(self):
        with self.assertRaises(ValidationError) as ctx:
            _read_skill_candidates([
                {"slug": "dup", "why": "Reason 1", "commands": ["cmd1"]},
                {"slug": "dup", "why": "Reason 2", "commands": ["cmd2"]},
            ])
        self.assertIn("дубликат", str(ctx.exception))

    def test_missing_commands_rejected(self):
        with self.assertRaises(ValidationError):
            _read_skill_candidates([{"slug": "test", "why": "Reason"}])

    def test_missing_why_rejected(self):
        with self.assertRaises(ValidationError):
            _read_skill_candidates([{"slug": "test", "commands": ["cmd"]}])

    def test_missing_slug_rejected(self):
        with self.assertRaises(ValidationError):
            _read_skill_candidates([{"why": "Reason", "commands": ["cmd"]}])

    def test_empty_commands_rejected(self):
        with self.assertRaises(ValidationError):
            _read_skill_candidates([{"slug": "test", "why": "Reason", "commands": []}])

    def test_empty_why_rejected(self):
        with self.assertRaises(ValidationError):
            _read_skill_candidates([{"slug": "test", "why": "", "commands": ["cmd"]}])


class TestSkillMdValidation(unittest.TestCase):
    """Тесты валидации SKILL.md формата."""

    def test_valid_skill_md(self):
        skill_md = """---
slug: test-skill
title: Test Skill
description: A test skill
---

# Test Skill

verify: python -m pytest tests/test_something.py
"""
        _validate_skill_md(skill_md, "python -m pytest tests/test_something.py", "test-skill")

    def test_missing_front_matter(self):
        skill_md = "# Test Skill\n\nNo front-matter"
        with self.assertRaises(ValidationError) as ctx:
            _validate_skill_md(skill_md, "verify-cmd", "test-skill")
        self.assertIn("front-matter", str(ctx.exception))

    def test_unclosed_front_matter(self):
        skill_md = """---
slug: test-skill
title: Test
description: Desc

# Content without closing ---
"""
        with self.assertRaises(ValidationError) as ctx:
            _validate_skill_md(skill_md, "verify-cmd", "test-skill")
        self.assertIn("front-matter", str(ctx.exception))

    def test_missing_title(self):
        skill_md = """---
slug: test-skill
description: Desc
---

# Test Skill
"""
        with self.assertRaises(ValidationError) as ctx:
            _validate_skill_md(skill_md, "verify-cmd", "test-skill")
        self.assertIn("title", str(ctx.exception))

    def test_missing_description(self):
        skill_md = """---
slug: test-skill
title: Test
---

# Test Skill
"""
        with self.assertRaises(ValidationError) as ctx:
            _validate_skill_md(skill_md, "verify-cmd", "test-skill")
        self.assertIn("description", str(ctx.exception))

    def test_missing_slug_in_front_matter(self):
        skill_md = """---
title: Test
description: Desc
---

# Test Skill
"""
        with self.assertRaises(ValidationError) as ctx:
            _validate_skill_md(skill_md, "verify-cmd", "test-skill")
        self.assertIn("slug", str(ctx.exception))

    def test_missing_verify_command(self):
        skill_md = """---
slug: test-skill
title: Test
description: Desc
---

# Test Skill
"""
        with self.assertRaises(ValidationError) as ctx:
            _validate_skill_md(skill_md, "verify-cmd", "test-skill")
        self.assertIn("verify:", str(ctx.exception))

    def test_empty_skill_md(self):
        with self.assertRaises(ValidationError):
            _validate_skill_md("", "verify-cmd", "test-skill")

    def test_verify_command_mentioned_but_no_verify_entry(self):
        """SKILL.md без явной записи verify: отклоняется, даже если verify_command упоминается в тексте."""
        skill_md = """---
slug: test-skill
title: Test
description: Desc
---

# Test Skill

Этот документ упоминает verify-cmd в тексте, но не имеет явной записи verify:.
"""
        with self.assertRaises(ValidationError) as ctx:
            _validate_skill_md(skill_md, "verify-cmd", "test-skill")
        self.assertIn("verify:", str(ctx.exception))

    def test_empty_verify_entry_rejected(self):
        """finding-1: пустая запись verify: не проходит даже при непустой verify_command."""
        skill_md = """---
slug: test-skill
title: Test
description: Desc
---

verify:
"""
        with self.assertRaises(ValidationError) as ctx:
            _validate_skill_md(skill_md, "verify-cmd", "test-skill")
        self.assertIn("verify:", str(ctx.exception))

    def test_verify_entry_mismatch_rejected(self):
        """finding-1: запись verify:, не равная verify_command после strip, отклоняется."""
        skill_md = """---
slug: test-skill
title: Test
description: Desc
---

verify: other-cmd
"""
        with self.assertRaises(ValidationError) as ctx:
            _validate_skill_md(skill_md, "verify-cmd", "test-skill")
        self.assertIn("verify:", str(ctx.exception))

    def test_verify_entry_stripped_comparison(self):
        """Значение verify: и verify_command сравниваются после strip."""
        skill_md = (
            "---\nslug: test-skill\ntitle: Test\ndescription: Desc\n---\n\n"
            "verify:   verify-cmd  \n"
        )
        _validate_skill_md(skill_md, "  verify-cmd  ", "test-skill")


class TestSkillMdSlugAndFields(unittest.TestCase):
    """Требование 4: slug во front-matter = --slug; title и description непусты."""

    @staticmethod
    def doc(slug="test-skill", title="Test", description="Desc"):
        return (f"---\nslug: {slug}\ntitle: {title}\ndescription: {description}\n---\n\n"
                "verify: verify-cmd\n")

    def test_slug_mismatch_rejected(self):
        with self.assertRaises(ValidationError) as ctx:
            _validate_skill_md(self.doc(slug="other-skill"), "verify-cmd", "test-skill")
        self.assertIn("slug", str(ctx.exception))

    def test_empty_title_rejected(self):
        with self.assertRaises(ValidationError) as ctx:
            _validate_skill_md(self.doc(title=""), "verify-cmd", "test-skill")
        self.assertIn("title", str(ctx.exception))

    def test_empty_description_rejected(self):
        with self.assertRaises(ValidationError) as ctx:
            _validate_skill_md(self.doc(description=" "), "verify-cmd", "test-skill")
        self.assertIn("description", str(ctx.exception))

    def test_matching_slug_and_fields_accepted(self):
        _validate_skill_md(self.doc(), "verify-cmd", "test-skill")


class TestSkillPromoteCli(StoreTestCase):
    """skill-promote из командной строки: отказ с кодом 2 и без traceback."""

    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")
        self.path = self.dir / "SKILL.md"

    def promote(self, slug, text):
        self.path.write_text(text, encoding="utf-8")
        return run_cli(self.db, "skill-promote", "--project", "proj-a", "--slug", slug,
                       "--file", self.path, "--verify", "verify-cmd")

    def test_slug_mismatch_exits_2_without_traceback(self):
        done = self.promote("test-skill", "---\nslug: other-skill\ntitle: T\ndescription: D\n---\n"
                                          "verify: verify-cmd\n")
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("slug", done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_empty_description_exits_2(self):
        done = self.promote("test-skill", "---\nslug: test-skill\ntitle: T\ndescription:\n---\n"
                                          "verify: verify-cmd\n")
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("description", done.stderr)


class TestSkillsInbox(StoreTestCase):
    """Тесты skills-inbox с флагом DUE при 2+ миссиях."""

    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")

    def test_empty_inbox(self):
        inbox = self.store.skills_inbox("proj-a")
        self.assertEqual(len(inbox), 0)

    def test_add_skill_candidate_directly(self):
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        status = self.store.status("proj-a")
        step_id = status["mission"]["step_id"]
        self.store.add_skill_candidate(
            "proj-a", "test-skill", "mission-a", step_id, "Reason", ["cmd1"])
        inbox = self.store.skills_inbox("proj-a")
        self.assertEqual(len(inbox), 1)
        self.assertEqual(inbox[0]["slug"], "test-skill")
        self.assertFalse(inbox[0]["due"])  # только 1 миссия
        self.assertEqual(inbox[0]["mission_count"], 1)

    def test_due_at_two_missions(self):
        # Создаём две миссии (последовательно, завершая первую)
        self.store.new_mission("proj-a", "Цель 1", BASE, "mission-a")
        status = self.store.status("proj-a")
        step_id_a = status["mission"]["step_id"]

        # Добавляем кандидата из первой миссии
        self.store.add_skill_candidate(
            "proj-a", "test-skill", "mission-a", step_id_a, "Reason 1", ["cmd1"])

        # Завершаем первую миссию (останавливаем)
        self.store.stop_mission("proj-a", "Завершена для теста")

        # Создаём вторую миссию
        self.store.new_mission("proj-a", "Цель 2", BASE, "mission-b")
        status = self.store.status("proj-a")
        step_id_b = status["mission"]["step_id"]

        # Добавляем того же кандидата из второй миссии
        self.store.add_skill_candidate(
            "proj-a", "test-skill", "mission-b", step_id_b, "Reason 2", ["cmd2"])

        inbox = self.store.skills_inbox("proj-a")
        self.assertEqual(len(inbox), 1)
        self.assertEqual(inbox[0]["slug"], "test-skill")
        self.assertTrue(inbox[0]["due"])  # 2+ миссий
        self.assertEqual(inbox[0]["mission_count"], 2)

    def test_no_due_at_one_mission(self):
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        status = self.store.status("proj-a")
        step_id = status["mission"]["step_id"]
        self.store.add_skill_candidate(
            "proj-a", "test-skill", "mission-a", step_id, "Reason", ["cmd1"])
        inbox = self.store.skills_inbox("proj-a")
        self.assertFalse(inbox[0]["due"])

    def test_duplicate_candidate_rejected(self):
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        status = self.store.status("proj-a")
        step_id = status["mission"]["step_id"]
        self.store.add_skill_candidate(
            "proj-a", "test-skill", "mission-a", step_id, "Reason", ["cmd1"])
        with self.assertRaises(ValidationError) as ctx:
            self.store.add_skill_candidate(
                "proj-a", "test-skill", "mission-a", step_id, "Reason 2", ["cmd2"])
        self.assertIn("уже предложен", str(ctx.exception))


class TestSkillPromotion(StoreTestCase):
    """Тесты продвижения кандидатов в активные скиллы."""

    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")

    def test_promote_skill(self):
        # Создаём две миссии для DUE
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        status = self.store.status("proj-a")
        step_id = status["mission"]["step_id"]
        self.store.add_skill_candidate(
            "proj-a", "test-skill", "mission-a", step_id, "Reason", ["cmd1"])

        # Завершаем первую миссию
        self.store.stop_mission("proj-a", "Завершена")

        # Создаём вторую миссию
        self.store.new_mission("proj-a", "Цель 2", BASE, "mission-b")
        status = self.store.status("proj-a")
        step_id = status["mission"]["step_id"]
        self.store.add_skill_candidate(
            "proj-a", "test-skill", "mission-b", step_id, "Reason", ["cmd1"])

        skill_md = """---
slug: test-skill
title: Test Skill
description: A test skill
---

# Test Skill

verify: python -m pytest tests/test_something.py
"""
        promoted = self.store.promote_skill("proj-a", "test-skill", skill_md,
                                            "python -m pytest tests/test_something.py")
        self.assertTrue(promoted["promoted"])
        skills = self.store.list_skills("proj-a")
        self.assertEqual(len(skills), 1)
        self.assertEqual(skills[0]["slug"], "test-skill")

    def test_promote_nonexistent_candidate_rejected(self):
        skill_md = """---
slug: nonexistent
title: Test
description: Desc
---

verify: cmd
"""
        with self.assertRaises(ValidationError) as ctx:
            self.store.promote_skill("proj-a", "nonexistent", skill_md, "cmd")
        self.assertIn("не найден", str(ctx.exception))

    def test_promote_without_due_rejected(self):
        """promote_skill отклоняет кандидата, предложенного менее чем в 2 миссиях."""
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        status = self.store.status("proj-a")
        step_id = status["mission"]["step_id"]
        self.store.add_skill_candidate(
            "proj-a", "test-skill", "mission-a", step_id, "Reason", ["cmd1"])

        skill_md = """---
slug: test-skill
title: Test Skill
description: A test skill
---

verify: cmd
"""
        # Кандидат предложен только в 1 миссии, не DUE
        with self.assertRaises(ValidationError) as ctx:
            self.store.promote_skill("proj-a", "test-skill", skill_md, "cmd")
        self.assertIn("2+", str(ctx.exception))

    def test_promote_empty_verify_rejected(self):
        """finding-1: promote_skill не активирует SKILL.md с пустой записью verify:."""
        skill_md = """---
slug: test-skill
title: Test Skill
description: A test skill
---

verify:
"""
        # Кандидат предложен в 2 миссиях (DUE), но verify: пустая
        self.store.new_mission("proj-a", "Цель 1", BASE, "mission-a")
        step_id_a = self.store.status("proj-a")["mission"]["step_id"]
        self.store.add_skill_candidate("proj-a", "test-skill", "mission-a", step_id_a, "R1", ["cmd"])
        self.store.stop_mission("proj-a", "Завершена")
        self.store.new_mission("proj-a", "Цель 2", BASE, "mission-b")
        step_id_b = self.store.status("proj-a")["mission"]["step_id"]
        self.store.add_skill_candidate("proj-a", "test-skill", "mission-b", step_id_b, "R2", ["cmd"])

        with self.assertRaises(ValidationError):
            self.store.promote_skill("proj-a", "test-skill", skill_md, "cmd")
        self.assertEqual(self.store.list_skills("proj-a"), [])

    def test_promote_mismatched_verify_rejected(self):
        """finding-1: promote_skill не активирует SKILL.md с чужой verify-командой."""
        skill_md = """---
slug: test-skill
title: Test Skill
description: A test skill
---

verify: other-cmd
"""
        self.store.new_mission("proj-a", "Цель 1", BASE, "mission-a")
        step_id_a = self.store.status("proj-a")["mission"]["step_id"]
        self.store.add_skill_candidate("proj-a", "test-skill", "mission-a", step_id_a, "R1", ["cmd"])
        self.store.stop_mission("proj-a", "Завершена")
        self.store.new_mission("proj-a", "Цель 2", BASE, "mission-b")
        step_id_b = self.store.status("proj-a")["mission"]["step_id"]
        self.store.add_skill_candidate("proj-a", "test-skill", "mission-b", step_id_b, "R2", ["cmd"])

        with self.assertRaises(ValidationError):
            self.store.promote_skill("proj-a", "test-skill", skill_md, "cmd")
        self.assertEqual(self.store.list_skills("proj-a"), [])

    def test_fifteen_skills_cap(self):
        # Создаём первую миссию
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        status = self.store.status("proj-a")
        step_id_a = status["mission"]["step_id"]

        # Добавляем 15 кандидатов из первой миссии
        for i in range(15):
            slug = f"skill-{i}"
            self.store.add_skill_candidate(
                "proj-a", slug, "mission-a", step_id_a, "Reason", ["cmd"])

        # Завершаем первую миссию
        self.store.stop_mission("proj-a", "Завершена")

        # Создаём вторую миссию
        self.store.new_mission("proj-a", "Цель 2", BASE, "mission-b")
        status = self.store.status("proj-a")
        step_id_b = status["mission"]["step_id"]

        # Продвигаем 15 скиллов (каждый должен быть в 2+ миссиях для DUE)
        for i in range(15):
            slug = f"skill-{i}"
            self.store.add_skill_candidate(
                "proj-a", slug, "mission-b", step_id_b, "Reason", ["cmd"])
            skill_md = f"""---
slug: {slug}
title: Skill {i}
description: Description
---

verify: cmd
"""
            self.store.promote_skill("proj-a", slug, skill_md, "cmd")

        # 16-й скилл должен быть отклонён
        # Создаём третью миссию для 16-го кандидата
        self.store.stop_mission("proj-a", "Завершена")
        self.store.new_mission("proj-a", "Цель 16", BASE, "mission-c")
        status = self.store.status("proj-a")
        step_id_c = status["mission"]["step_id"]

        # Добавляем в mission-a и mission-c для DUE
        self.store.add_skill_candidate(
            "proj-a", "skill-16", "mission-a", step_id_a, "Reason", ["cmd"])
        self.store.add_skill_candidate(
            "proj-a", "skill-16", "mission-c", step_id_c, "Reason", ["cmd"])
        skill_md = """---
slug: skill-16
title: Skill 16
description: Description
---

verify: cmd
"""
        with self.assertRaises(ValidationError) as ctx:
            self.store.promote_skill("proj-a", "skill-16", skill_md, "cmd")
        self.assertIn("15", str(ctx.exception))

    def test_promote_already_active_skill_rejected(self):
        # Создаём две миссии для DUE
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        status = self.store.status("proj-a")
        step_id = status["mission"]["step_id"]
        self.store.add_skill_candidate(
            "proj-a", "test-skill", "mission-a", step_id, "Reason", ["cmd1"])

        self.store.stop_mission("proj-a", "Завершена")
        self.store.new_mission("proj-a", "Цель 2", BASE, "mission-b")
        status = self.store.status("proj-a")
        step_id = status["mission"]["step_id"]
        self.store.add_skill_candidate(
            "proj-a", "test-skill", "mission-b", step_id, "Reason", ["cmd1"])

        skill_md = """---
slug: test-skill
title: Test Skill
description: A test skill
---

verify: cmd
"""
        self.store.promote_skill("proj-a", "test-skill", skill_md, "cmd")
        with self.assertRaises(ValidationError) as ctx:
            self.store.promote_skill("proj-a", "test-skill", skill_md, "cmd")
        self.assertIn("уже активен", str(ctx.exception))


class TestSchema6MigrationSkills(TempDirTestCase):
    """Регрессия: миграция с схемы 6 должна создавать таблицы skill_candidates и skills."""

    def test_v6_migration_creates_skills_tables(self):
        database.initialize(self.db)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                conn.execute(
                    "INSERT INTO projects (id, name, repo_url, repo_folder, host_name, access_mode, created_at)"
                    " VALUES ('p', 'Project', ?, 'folder', 'host', 'direct', 'created')", (REPO,))
                conn.execute(
                    "INSERT INTO missions (id, project_id, owner_goal, base_sha, execution_mode, status, stage,"
                    " created_at, updated_at) VALUES ('m', 'p', 'goal', ?, 'sequential', 'completed', 'completed',"
                    " 'created', 'updated')", (BASE,))
                # Откатить к схеме 6: убрать таблицы схем 7, 8, 9.
                conn.execute("DROP TABLE IF EXISTS minor_remarks")
                conn.execute("DROP TABLE IF EXISTS project_roles")
                conn.execute("DROP TABLE IF EXISTS skill_candidates")
                conn.execute("DROP TABLE IF EXISTS skills")
                conn.execute("ALTER TABLE missions DROP COLUMN phase_id")
                conn.execute("DROP TABLE IF EXISTS phases")
                conn.execute("ALTER TABLE projects DROP COLUMN operator_note")
                conn.execute("PRAGMA user_version = 6")
        self.assertEqual(database.inspect(self.db), database.PREVIOUS6)

        report = database.migrate(self.db)
        self.assertTrue(report["migrated"])
        self.assertEqual(database.inspect(self.db), database.CURRENT)
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertIsNotNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'skill_candidates'").fetchone())
            self.assertIsNotNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'skills'").fetchone())
        # Store.skills_inbox не должен падать
        store = Store(self.db)
        inbox = store.skills_inbox("p")
        self.assertEqual(inbox, [])


class TestSchema7MigrationSkills(TempDirTestCase):
    """Регрессия: миграция с схемы 7 должна создавать таблицы skill_candidates и skills."""

    def test_v7_migration_creates_skills_tables(self):
        database.initialize(self.db)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                conn.execute(
                    "INSERT INTO projects (id, name, repo_url, repo_folder, host_name, access_mode, created_at)"
                    " VALUES ('p', 'Project', ?, 'folder', 'host', 'direct', 'created')", (REPO,))
                conn.execute(
                    "INSERT INTO missions (id, project_id, owner_goal, base_sha, execution_mode, status, stage,"
                    " created_at, updated_at) VALUES ('m', 'p', 'goal', ?, 'sequential', 'completed', 'completed',"
                    " 'created', 'updated')", (BASE,))
                # Откатить к схеме 7: убрать таблицы схем 8, 9.
                conn.execute("DROP TABLE IF EXISTS project_roles")
                conn.execute("DROP TABLE IF EXISTS skill_candidates")
                conn.execute("DROP TABLE IF EXISTS skills")
                conn.execute("ALTER TABLE projects DROP COLUMN operator_note")
                conn.execute("PRAGMA user_version = 7")
        self.assertEqual(database.inspect(self.db), database.PREVIOUS7)

        report = database.migrate(self.db)
        self.assertTrue(report["migrated"])
        self.assertEqual(database.inspect(self.db), database.CURRENT)
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertIsNotNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'skill_candidates'").fetchone())
            self.assertIsNotNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'skills'").fetchone())
        store = Store(self.db)
        inbox = store.skills_inbox("p")
        self.assertEqual(inbox, [])


class TestSchema8MigrationSkills(TempDirTestCase):
    """Регрессия: миграция с схемы 8 должна создавать таблицы skill_candidates и skills."""

    def test_v8_migration_creates_skills_tables(self):
        database.initialize(self.db)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                conn.execute(
                    "INSERT INTO projects (id, name, repo_url, repo_folder, host_name, access_mode, created_at)"
                    " VALUES ('p', 'Project', ?, 'folder', 'host', 'direct', 'created')", (REPO,))
                conn.execute(
                    "INSERT INTO missions (id, project_id, owner_goal, base_sha, execution_mode, status, stage,"
                    " created_at, updated_at) VALUES ('m', 'p', 'goal', ?, 'sequential', 'completed', 'completed',"
                    " 'created', 'updated')", (BASE,))
                # Откатить к схеме 8: убрать таблицы схемы 9.
                conn.execute("DROP TABLE IF EXISTS skill_candidates")
                conn.execute("DROP TABLE IF EXISTS skills")
                conn.execute("PRAGMA user_version = 8")
        self.assertEqual(database.inspect(self.db), database.PREVIOUS8)

        report = database.migrate(self.db)
        self.assertTrue(report["migrated"])
        self.assertEqual(database.inspect(self.db), database.CURRENT)
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertIsNotNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'skill_candidates'").fetchone())
            self.assertIsNotNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'skills'").fetchone())
        store = Store(self.db)
        inbox = store.skills_inbox("p")
        self.assertEqual(inbox, [])


if __name__ == "__main__":
    unittest.main()
