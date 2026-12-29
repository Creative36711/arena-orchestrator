"""Карточка 4 Этапа 2: команда next-mission без цели владельца.

next-mission создаёт миссию с базой из принятого итогового SHA последней
completed-миссии проекта; её первый шаг — proposal Reviewer. Если принятой
миссии ещё нет, команда отказывает и ничего не создаёт.
"""

from __future__ import annotations

import json
import unittest

from arena_orchestrator.errors import StateError
from support import BASE, REPO, StoreTestCase, fill, run_cli


class TestNextMission(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")

    def complete_mission(self, mission):
        """Довести миссию от new_mission до completed; вернуть её итоговый SHA."""
        self.store.new_mission("proj-a", "Добавить приветствие", BASE, mission)
        for _ in range(4):  # proposal, executor, auditor, final acceptance
            self.store.apply_result(fill(self.store.next_prompt("proj-a")))
        mission_status = self.store.status("proj-a")["mission"]
        self.assertEqual(mission_status["status"], "completed")
        return mission_status["result_sha"]

    def test_base_sha_is_last_accepted_integrated_sha(self):
        first_sha = self.complete_mission("mission-a")
        second_sha = self.complete_mission("mission-b")
        self.assertNotEqual(first_sha, second_sha)

        position = self.store.next_mission("proj-a", "mission-c")
        self.assertEqual(position["mission_id"], "mission-c")

        status = self.store.status("proj-a")["mission"]
        self.assertEqual(status["mission_id"], "mission-c")
        self.assertEqual(status["base_sha"], second_sha)
        self.assertEqual(status["owner_goal"], "")

    def test_first_step_is_reviewer_proposal(self):
        self.complete_mission("mission-a")

        position = self.store.next_mission("proj-a", "mission-b")
        self.assertEqual(position["stage"], "mission_proposal")
        self.assertEqual(position["role"], "reviewer")
        self.assertEqual(position["status"], "active")

        prompt = self.store.next_prompt("proj-a")
        self.assertIn("Reviewer — mission planning", prompt)
        self.assertIn("No owner goal", prompt)

        # Первый шаг проходится обычным proposal, как у миссии с целью владельца.
        self.apply("proj-a")
        self.assertEqual(self.stage(), "awaiting_executor")

    def test_next_mission_is_refused_without_accepted_mission(self):
        self.assert_refused(
            lambda: self.store.next_mission("proj-a", "mission-b"),
            "нет принятой (completed) миссии", StateError)

        # Остановленная миссия принятой не считается.
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        self.store.stop_mission("proj-a", "остановлена владельцем")
        self.assert_refused(
            lambda: self.store.next_mission("proj-a", "mission-b"),
            "нет принятой (completed) миссии", StateError)

    def test_next_mission_is_refused_while_mission_is_active(self):
        self.complete_mission("mission-a")
        self.store.next_mission("proj-a", "mission-b")

        self.assert_refused(
            lambda: self.store.next_mission("proj-a", "mission-c"),
            "уже есть активная миссия", StateError)

    def test_cli_next_mission_needs_no_goal_or_base_sha(self):
        refused = run_cli(self.db, "next-mission", "--project", "proj-a")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("нет принятой (completed) миссии", refused.stderr + refused.stdout)

        # С целью или явной базой команда не вызывается: у неё этих аргументов нет.
        with_goal = run_cli(self.db, "next-mission", "--project", "proj-a", "--goal", "Цель")
        self.assertNotEqual(with_goal.returncode, 0)

        result_sha = self.complete_mission("mission-a")
        created = run_cli(self.db, "next-mission", "--project", "proj-a", "--id", "mission-b")
        self.assertEqual(created.returncode, 0, created.stderr)
        self.assertEqual(json.loads(created.stdout)["mission_id"], "mission-b")
        self.assertEqual(self.store.status("proj-a")["mission"]["base_sha"], result_sha)


if __name__ == "__main__":
    unittest.main()
