"""T3.3: inventory — только чтение; состав совпадает со status, сортировка по статусу."""

from __future__ import annotations

import unittest
from pathlib import Path

from support import REPO, StoreTestCase, new_issue, run_cli

FEEDBACK_ONE = {
    "tool": "file-bridge", "version": "1", "expected": "безопасно", "actual": "падает",
    "basis": "КРИТИЧНЫЙ ФОЛБЭК НЕДОСТУПЕН", "severity": "critical", "concerns": "code",
}
FEEDBACK_TWO = {
    "tool": "shell-runner", "version": "2", "expected": "код 0", "actual": "код 1",
    "basis": "ВТОРОЕ КРИТИЧНОЕ НАБЛЮДЕНИЕ", "severity": "critical", "concerns": "code",
}
FINAL_ISSUE = "Дыра в финальной проверке"


class TestInventory(StoreTestCase):
    def _open_project(self):
        """Проект с открытой проблемой из финала и двумя критичными наблюдениями."""
        self.start()
        self.apply(tool_feedback=[FEEDBACK_ONE, FEEDBACK_TWO])
        self.apply(verdict="rework", remarks=["Нет теста"], critical_security_issues=[new_issue("Утечка токена")])
        self.apply()  # executor, попытка 2
        self.apply()  # auditor pass закрывает проблему rework
        rejected = self.apply(decision="reject", remarks=["Итог не работает"],
                              critical_security_issues=[new_issue(FINAL_ISSUE)])
        self.assertEqual(rejected["stop_kind"], "final_rejected")
        return rejected

    def test_inventory_matches_status_composition(self):
        self._open_project()
        status = self.store.status("proj-a")
        inventory = self.store.inventory("proj-a")
        self.assertEqual([item["id"] for item in inventory["security_issues"]],
                         [item["id"] for item in status["security_issues"] if item["status"] == "open"])
        self.assertEqual([item["id"] for item in inventory["tool_feedback"]],
                         [item["id"] for item in status["tool_feedback"]["critical"]])
        self.assertEqual(len(inventory["security_issues"]), 1)
        self.assertEqual(len(inventory["tool_feedback"]), 2)
        issue = inventory["security_issues"][0]
        self.assertEqual(issue["description"], FINAL_ISSUE)
        self.assertEqual(issue["mission_id"], "mission-a")
        self.assertIn("issue-type --confirm", issue["closes"])  # тип назвал агент

        output = run_cli(self.db, "inventory", "--project", "proj-a").stdout
        self.assertIn(issue["id"], output)
        self.assertIn(FINAL_ISSUE, output)
        self.assertIn("decision=resolved", output)  # чем закрывается feedback
        for record in inventory["tool_feedback"]:
            self.assertIn(record["id"], output)
            self.assertIn(record["tool"], output)
            self.assertIn(record["expected"], output)
            self.assertIn(record["actual"], output)

    def test_inventory_sorts_open_before_reviewed(self):
        # Feedback без связанной проблемы: open, а после triage — reviewed
        # (идёт к закрытию, поэтому в инвентаре ниже открытого).
        self.start()
        self.apply(tool_feedback=[FEEDBACK_ONE, FEEDBACK_TWO])  # executor сделан, аудитора ещё не было
        first, second = self.store.inventory("proj-a")["tool_feedback"]
        self.assertEqual([item["status"] for item in (first, second)], ["open", "open"])
        self.store.triage_feedback("proj-a", first["id"], "reviewed", "посмотрел, пока открыто",
                                   impact_check="миссию не блокирует вне своей миссии")
        inventory = self.store.inventory("proj-a")
        self.assertEqual([item["status"] for item in inventory["tool_feedback"]], ["open", "reviewed"])
        self.assertEqual([item["id"] for item in inventory["tool_feedback"]], [second["id"], first["id"]])
        output = run_cli(self.db, "inventory", "--project", "proj-a").stdout
        observations = output.split("Наблюдения", 1)[1]  # id могут упоминаться и в проблемах
        self.assertLess(observations.index(second["id"]), observations.index(first["id"]))

    def test_inventory_is_read_only(self):
        self._open_project()
        before = Path(self.db).read_bytes()
        self.store.inventory("proj-a")
        output = run_cli(self.db, "inventory", "--project", "proj-a")
        self.assertEqual(output.returncode, 0)
        self.assertEqual(Path(self.db).read_bytes(), before)

    def test_empty_project_is_not_an_error(self):
        self.store.create_project("Проект", f"{REPO}-fresh", "proj-fresh")
        inventory = self.store.inventory("proj-fresh")
        self.assertEqual((inventory["security_issues"], inventory["tool_feedback"]), ([], []))
        result = run_cli(self.db, "inventory", "--project", "proj-fresh")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Открытых критичных проблем и наблюдений нет", result.stdout)


if __name__ == "__main__":
    unittest.main()
