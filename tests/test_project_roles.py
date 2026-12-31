"""Карточка 1 Этапа 4: роли проекта и валидация allowed_paths в proposal v2.

1. Ролевые записи существуют для проекта ao-improvements с типом executor/audit/curator.
2. Валидатор proposal v2 отклоняет карточку с allowed_paths вне glob роли и принимает внутри.
3. Роль process_curator встроена и разрешает только skills- и docs-процессные пути.
"""

from __future__ import annotations

import unittest

from arena_orchestrator.answers import (
    BUILTIN_PROCESS_CURATOR, ROLE_TYPES, check_card_role, require_role_allowed_paths,
)
from arena_orchestrator.errors import ValidationError
from arena_orchestrator.store import _add_event
from support import BASE, REPO, StoreTestCase, card, dump, fill


def v2_card(card_id="card-1", allowed_paths=None, role_id=None):
    result = {
        **card(card_id),
        "covers": ["c1"],
        "negative_case": "Негативный случай",
        "allowed_paths": list(allowed_paths or ["arena_orchestrator/answers.py"]),
        "context_files": ["docs/process/PLAN.md"],
        "commands": ["python3 -m unittest tests.test_project_roles"],
    }
    if role_id is not None:
        result["role_id"] = role_id
    return result


class TestRoleTypes(unittest.TestCase):
    def test_role_types_are_defined(self):
        self.assertIn("executor", ROLE_TYPES)
        self.assertIn("audit", ROLE_TYPES)
        self.assertIn("curator", ROLE_TYPES)


class TestBuiltinProcessCurator(unittest.TestCase):
    def test_builtin_role_has_correct_structure(self):
        self.assertEqual(BUILTIN_PROCESS_CURATOR["id"], "process_curator")
        self.assertEqual(BUILTIN_PROCESS_CURATOR["role_type"], "curator")
        self.assertIn("skills/**", BUILTIN_PROCESS_CURATOR["allowed_paths"])
        self.assertIn("docs/process/**", BUILTIN_PROCESS_CURATOR["allowed_paths"])
        self.assertTrue(BUILTIN_PROCESS_CURATOR["built_in"])


class TestRequireRoleAllowedPaths(unittest.TestCase):
    def test_card_path_within_role_glob_is_accepted(self):
        role = {"id": "dev", "allowed_paths": ["arena_orchestrator/**"]}
        # Не должно выбросить исключение.
        require_role_allowed_paths(["arena_orchestrator/answers.py"], role, "card-1")

    def test_card_path_outside_role_glob_is_refused(self):
        role = {"id": "dev", "allowed_paths": ["arena_orchestrator/**"]}
        with self.assertRaises(ValidationError) as ctx:
            require_role_allowed_paths(["docs/process/PLAN.md"], role, "card-1")
        self.assertIn("card-1", str(ctx.exception))
        self.assertIn("dev", str(ctx.exception))

    def test_exact_match_is_accepted(self):
        role = {"id": "dev", "allowed_paths": ["arena_orchestrator/answers.py"]}
        require_role_allowed_paths(["arena_orchestrator/answers.py"], role, "card-1")

    def test_double_star_pattern_covers_subdirectory(self):
        role = {"id": "cur", "allowed_paths": ["skills/**"]}
        require_role_allowed_paths(["skills/onboarding/SKILL.md"], role, "card-1")

    def test_role_glob_rejects_wider_card_path(self):
        role = {"id": "dev", "allowed_paths": ["arena_orchestrator/answers.py"]}
        with self.assertRaises(ValidationError):
            require_role_allowed_paths(["arena_orchestrator/**"], role, "card-1")


class TestCheckCardRole(unittest.TestCase):
    def test_card_without_role_id_is_rejected(self):
        with self.assertRaises(ValidationError) as ctx:
            check_card_role({"id": "card-1", "allowed_paths": ["x.py"]}, [])
        self.assertIn("role_id", str(ctx.exception))

    def test_card_referencing_unknown_role_is_rejected(self):
        with self.assertRaises(ValidationError) as ctx:
            check_card_role({"id": "card-1", "role_id": "nonexistent",
                             "allowed_paths": ["x.py"]}, [])
        self.assertIn("nonexistent", str(ctx.exception))

    def test_card_with_valid_role_and_paths_is_accepted(self):
        roles = [{"id": "dev", "role_type": "executor",
                  "allowed_paths": ["arena_orchestrator/**"], "built_in": False}]
        result = check_card_role(
            {"id": "card-1", "role_id": "dev",
             "allowed_paths": ["arena_orchestrator/answers.py"]}, roles)
        self.assertEqual(result["id"], "dev")

    def test_card_with_valid_role_but_paths_outside_is_rejected(self):
        roles = [{"id": "dev", "role_type": "executor",
                  "allowed_paths": ["arena_orchestrator/**"], "built_in": False}]
        with self.assertRaises(ValidationError):
            check_card_role(
                {"id": "card-1", "role_id": "dev",
                 "allowed_paths": ["docs/external.md"]}, roles)


class TestStoreProjectRoles(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")

    def test_project_gets_builtin_curator_role_on_creation(self):
        roles = self.store.list_project_roles("proj-a")
        curator = next((r for r in roles if r["id"] == "process_curator"), None)
        self.assertIsNotNone(curator)
        self.assertEqual(curator["role_type"], "curator")
        self.assertTrue(curator["built_in"])

    def test_add_project_role(self):
        role = self.store.add_project_role(
            "proj-a", "dev-executor", "executor",
            ["arena_orchestrator/**", "tests/**"])
        self.assertEqual(role["id"], "dev-executor")
        self.assertEqual(role["role_type"], "executor")
        self.assertEqual(role["allowed_paths"], ["arena_orchestrator/**", "tests/**"])

    def test_duplicate_role_id_is_rejected(self):
        self.store.add_project_role("proj-a", "dev", "executor", ["src/**"])
        with self.assertRaises(ValidationError):
            self.store.add_project_role("proj-a", "dev", "executor", ["lib/**"])

    def test_invalid_role_type_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.store.add_project_role("proj-a", "bad", "invalid", ["src/**"])

    def test_list_roles_includes_builtin_and_custom(self):
        self.store.add_project_role("proj-a", "auditor", "audit", ["tests/**"])
        roles = self.store.list_project_roles("proj-a")
        ids = {r["id"] for r in roles}
        self.assertIn("process_curator", ids)
        self.assertIn("auditor", ids)


class TestProposalRoleValidation(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")
        # Добавить роль исполнителя с путями для tests/
        self.store.add_project_role(
            "proj-a", "dev", "executor",
            ["arena_orchestrator/**", "tests/**"])

    def _start_v2_with_role(self, allowed_paths, role_id):
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        proposal = fill(
            self.store.next_prompt("proj-a"),
            cards=[v2_card("card-1", allowed_paths, role_id)],
            criteria=[{"id": "c1", "text": "Роль и пути"}],
        )
        return proposal

    def test_card_within_role_is_accepted(self):
        proposal = self._start_v2_with_role(
            ["arena_orchestrator/answers.py"], "dev")
        applied = self.store.apply_result(proposal)
        self.assertTrue(applied["applied"])

    def test_card_outside_role_is_rejected(self):
        proposal = self._start_v2_with_role(
            ["docs/unauthorized.md"], "dev")
        with self.assertRaises(ValidationError) as ctx:
            self.store.apply_result(proposal)
        self.assertIn("dev", str(ctx.exception))

    def test_card_with_unknown_role_is_rejected(self):
        proposal = self._start_v2_with_role(
            ["arena_orchestrator/answers.py"], "nonexistent")
        with self.assertRaises(ValidationError) as ctx:
            self.store.apply_result(proposal)
        self.assertIn("nonexistent", str(ctx.exception))

    def test_curator_role_restricts_to_skills_and_docs(self):
        # process_curator built-in role — разрешает только skills/ и docs/process/
        proposal = self._start_v2_with_role(
            ["skills/onboarding/SKILL.md"], "process_curator")
        applied = self.store.apply_result(proposal)
        self.assertTrue(applied["applied"])

    def test_curator_role_rejects_paths_outside_scope(self):
        proposal = self._start_v2_with_role(
            ["arena_orchestrator/answers.py"], "process_curator")
        with self.assertRaises(ValidationError):
            self.store.apply_result(proposal)


if __name__ == "__main__":
    unittest.main()
