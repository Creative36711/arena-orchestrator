"""Карточка 1 Этапа 4: роли проекта и валидация allowed_paths в proposal v2.

1. Ролевые записи существуют для проекта ao-improvements с типом executor/audit/curator.
2. Валидатор proposal v2 отклоняет карточку с allowed_paths вне glob роли и принимает внутри.
3. Роль process_curator встроена и разрешает только skills- и docs-процессные пути.
"""

from __future__ import annotations

import json
import sqlite3
import unittest
from contextlib import closing

from arena_orchestrator.answers import (
    BUILTIN_PROCESS_CURATOR, ROLE_TYPES, check_card_role, read_final_acceptance,
    require_role_allowed_paths,
)
from arena_orchestrator.errors import ValidationError
from arena_orchestrator.store import _add_event
from support import BASE, REPO, StoreTestCase, card, dump, fill, template_of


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

    def test_card_with_missing_role_id_is_rejected_when_paths_outside_roles(self):
        # Remark-4: карточка без role_id (ключ отсутствует) с allowed_paths
        # вне всех ролей должна быть отклонена.
        card = v2_card("card-1", ["docs/unauthorized.md"])
        # Удалить role_id если он есть
        card.pop("role_id", None)
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        proposal = fill(
            self.store.next_prompt("proj-a"),
            cards=[card],
            criteria=[{"id": "c1", "text": "Роль и пути"}],
        )
        with self.assertRaises(ValidationError) as ctx:
            self.store.apply_result(proposal)
        self.assertIn("role_id", str(ctx.exception))

    def test_card_with_null_role_id_is_rejected_when_paths_outside_roles(self):
        # Remark-4: карточка с role_id=null с allowed_paths вне всех ролей
        # должна быть отклонена.
        card_data = v2_card("card-1", ["docs/unauthorized.md"])
        # Явно установить role_id в None (а не пропустить ключ)
        card_data["role_id"] = None
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        proposal = fill(
            self.store.next_prompt("proj-a"),
            cards=[card_data],
            criteria=[{"id": "c1", "text": "Роль и пути"}],
        )
        with self.assertRaises(ValidationError) as ctx:
            self.store.apply_result(proposal)
        self.assertIn("role_id", str(ctx.exception))

    def test_missing_role_id_allowed_only_on_explicit_legacy_path(self):
        # Явный legacy-путь: вызывающий код не передаёт роли вовсе
        # (roles=None) — карточка без role_id проходит, как раньше. Как только
        # роли переданы, та же карточка обязана назвать роль проекта.
        from arena_orchestrator.answers import read_proposal

        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        payload = fill(
            self.store.next_prompt("proj-a"),
            cards=[v2_card("card-1", ["arena_orchestrator/answers.py"])],
            criteria=[{"id": "c1", "text": "Роль и пути"}],
        )
        parsed = read_proposal(payload)
        self.assertNotIn("role_id", parsed["cards"][0])
        with self.assertRaises(ValidationError) as ctx:
            read_proposal(payload, roles=self.store.list_project_roles("proj-a"))
        self.assertIn("role_id", str(ctx.exception))


class TestRevisionRoleValidation(StoreTestCase):
    """Remark-5 аудитора попытки 2: revise_card сохраняет и валидирует role_id.

    Ревизия v2-карточки идёт двумя путями Reviewer — clarification (вопрос
    Auditor) и feedback (блокирующий executor_feedback). Оба обязаны:
    наследовать role_id старой карточки, когда ревизия его не называет, и
    отклонять ревизию с несуществующей ролью, ролью null или путями вне роли.
    """

    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.add_project_role(
            "proj-a", "dev", "executor",
            ["arena_orchestrator/**", "tests/**"])

    def _start_v2(self):
        """Миссия принята с карточкой v2 (роль dev), открыт шаг Executor."""
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        proposal = fill(
            self.store.next_prompt("proj-a"),
            cards=[v2_card("card-1", ["arena_orchestrator/answers.py"], "dev")],
            criteria=[{"id": "c1", "text": "Роль и пути"}],
        )
        self.assertTrue(self.store.apply_result(proposal)["applied"])
        self.assertEqual(self.stage(), "awaiting_executor")
        # Выдача первого промпта фиксирует границу плана (как в test_feedback_channel).
        self.store.issue_prompt("proj-a")

    def _to_clarification(self):
        self._start_v2()
        self.assertTrue(self.apply(
            files_changed=["arena_orchestrator/answers.py"])["applied"])  # executor_result
        self.assertEqual(self.stage(), "awaiting_auditor")
        self.assertTrue(self.apply(
            verdict="clarification",
            clarification_question="Какой файл править?")["applied"])
        self.assertEqual(self.stage(), "awaiting_clarification")

    def _to_feedback(self):
        self._start_v2()
        template = template_of(self.store.next_prompt("proj-a"))
        payload = {key: template[key] for key in
                   ("type", "project_id", "mission_id", "step_id", "card_id", "attempt")}
        payload.update(type="executor_feedback", kind="question",
                       message="Какой формат выхода нужен?", blocking=True)
        self.assertTrue(self.store.apply_result(payload)["applied"])
        self.assertEqual(self.stage(), "awaiting_feedback")

    def _resolution(self, revised):
        prompt = self.store.next_prompt("proj-a")
        template = template_of(prompt)
        if template["type"] == "feedback_resolution":
            # У support.fill нет filler для feedback_resolution — собираем вручную,
            # как resolution_payload в test_feedback_channel.
            return {**template, "resolution": "revise_card",
                    "answer": "Правлю карточку.", "card": revised}
        return fill(prompt, resolution="revise_card",
                    answer="Правлю карточку.", card=revised)

    def _stored_card(self):
        # Тело карточки в status не отдаётся (там только сводка) — читаем
        # cards_json, как stored_cards в test_proposal_v2.
        with closing(sqlite3.connect(self.db)) as conn:
            row = conn.execute(
                "SELECT cards_json FROM missions WHERE id = 'mission-a'").fetchone()
        return next(card for card in json.loads(row[0]) if card["id"] == "card-1")

    def test_clarification_revision_with_nonexistent_role_is_rejected(self):
        self._to_clarification()
        payload = self._resolution(
            v2_card("card-1", ["arena_orchestrator/answers.py"], "nonexistent"))
        self.assert_answer_refused(payload, "nonexistent", ValidationError)
        self.assertEqual(self.stage(), "awaiting_clarification")

    def test_clarification_revision_with_paths_outside_role_is_rejected(self):
        self._to_clarification()
        payload = self._resolution(
            v2_card("card-1", ["docs/unauthorized.md"], "dev"))
        self.assert_answer_refused(payload, "dev", ValidationError)
        self.assertEqual(self.stage(), "awaiting_clarification")

    def test_clarification_revision_with_null_role_is_rejected(self):
        self._to_clarification()
        revised = v2_card("card-1", ["arena_orchestrator/answers.py"], "dev")
        revised["role_id"] = None
        self.assert_answer_refused(
            self._resolution(revised), "role_id", ValidationError)
        self.assertEqual(self.stage(), "awaiting_clarification")

    def test_clarification_revision_preserves_role_id(self):
        self._to_clarification()
        # Ревизия без role_id наследует роль старой карточки (dev).
        payload = self._resolution(v2_card("card-1", ["arena_orchestrator/store.py"]))
        self.assertTrue(self.store.apply_result(payload)["applied"])
        stored = self._stored_card()
        self.assertEqual(stored["role_id"], "dev")
        self.assertEqual(stored["version"], 2)

    def test_feedback_revision_with_nonexistent_role_is_rejected(self):
        self._to_feedback()
        payload = self._resolution(
            v2_card("card-1", ["arena_orchestrator/answers.py"], "nonexistent"))
        self.assert_answer_refused(payload, "nonexistent", ValidationError)
        self.assertEqual(self.stage(), "awaiting_feedback")

    def test_feedback_revision_with_paths_outside_role_is_rejected(self):
        self._to_feedback()
        payload = self._resolution(
            v2_card("card-1", ["docs/unauthorized.md"], "dev"))
        self.assert_answer_refused(payload, "dev", ValidationError)
        self.assertEqual(self.stage(), "awaiting_feedback")

    def test_feedback_revision_preserves_role_id(self):
        self._to_feedback()
        payload = self._resolution(v2_card("card-1", ["arena_orchestrator/store.py"]))
        self.assertTrue(self.store.apply_result(payload)["applied"])
        stored = self._stored_card()
        self.assertEqual(stored["role_id"], "dev")
        self.assertEqual(stored["version"], 2)


class TestFixCardRoleValidation(unittest.TestCase):
    """Тот же валидатор ролей применяется к fix-карточкам финального возврата:
    return_for_rework не должен быть третьим путём в обход proposal/revise."""

    ROLES = [{"id": "dev", "role_type": "executor", "built_in": False,
              "min_commands": [],
              "allowed_paths": ["arena_orchestrator/**", "tests/**"]}]
    CRITERIA = [{"id": "c1", "text": "Роль и пути"}]

    def _payload(self, fix_card):
        return {
            "type": "final_acceptance", "project_id": "proj-a",
            "mission_id": "mission-a", "step_id": "step-x",
            "decision": "reject",
            "card_reviews": [{"card_id": "card-1", "result": "not_confirmed",
                              "basis": "Проверка не пройдена"}],
            "remarks": ["Исправить замечание финала"],
            "critical_security_issues": [],
            "return_for_rework": True,
            "fix_cards": [fix_card],
        }

    def _fix_card(self, allowed_paths, role_id="dev"):
        result = {
            **card("fix-1"),
            "covers_remarks": [0],
            "covers": ["c1"],
            "negative_case": "Негативный случай",
            "allowed_paths": list(allowed_paths),
            "context_files": [],
            "commands": ["python3 -m unittest tests.test_stage4_roles"],
        }
        if role_id is not None:
            result["role_id"] = role_id
        return result

    def _read(self, fix_card, roles):
        return read_final_acceptance(
            self._payload(fix_card), card_ids=["card-1"], open_issue_ids=[],
            concerns=("code",), mission_criteria=self.CRITERIA, roles=roles)

    def test_fix_card_with_role_inside_paths_is_accepted(self):
        result = self._read(self._fix_card(["arena_orchestrator/answers.py"]), self.ROLES)
        self.assertEqual(result["fix_cards"][0]["role_id"], "dev")

    def test_fix_card_without_role_id_is_rejected_when_roles_supplied(self):
        with self.assertRaises(ValidationError) as ctx:
            self._read(self._fix_card(["arena_orchestrator/answers.py"], role_id=None),
                       self.ROLES)
        self.assertIn("role_id", str(ctx.exception))

    def test_fix_card_with_paths_outside_role_is_rejected(self):
        with self.assertRaises(ValidationError) as ctx:
            self._read(self._fix_card(["docs/unauthorized.md"]), self.ROLES)
        self.assertIn("dev", str(ctx.exception))

    def test_fix_card_without_role_id_allowed_on_legacy_path(self):
        # roles=None — явный legacy-путь без ролевой проверки.
        result = self._read(self._fix_card(["docs/unauthorized.md"], role_id=None), None)
        self.assertEqual(result["fix_cards"][0]["id"], "fix-1")

if __name__ == "__main__":
    unittest.main()
