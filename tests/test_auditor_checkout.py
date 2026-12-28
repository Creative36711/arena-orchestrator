"""T3.4: аудитор не переключает ветки в общей рабочей папке владельца."""

from __future__ import annotations

import unittest

from support import BASE, REPO, StoreTestCase, card, fill

RULE_PARTS = (
    "do not switch branches in the owner's shared working folder",
    "git show, git diff, git log",
    "only in a separate temporary copy or",
    "never in the owner's working folder",
    "You\nonly view the repository; you do not change it.",
)


class TestAuditorNoSharedCheckout(StoreTestCase):
    def assert_rule(self, prompt):
        self.assertIn("Role: independent Auditor", prompt)
        for part in RULE_PARTS:
            with self.subTest(part=part):
                self.assertIn(part, prompt)
        self.assertEqual(prompt.count("Repository viewing rule"), 1)
        # Критерии аудита не тронуты: вердиктные правила на месте.
        self.assertIn("Verdict rules:", prompt)
        self.assertIn('"pass" — only if everything is confirmed', prompt)

    def test_sequential_auditor_prompt_has_the_rule(self):
        self.start()
        self.apply()  # executor выполнен, открыт шаг аудитора
        prompt = self.store.next_prompt("proj-a")
        self.assert_rule(prompt)
        # Существующий шаг проверки гармонизирован той же формулировкой.
        self.assertIn("only in your temporary copy, never in the", prompt)
        self.assertIn("git checkout --detach", prompt)

    def test_parallel_auditor_prompt_has_the_rule(self):
        self.store.create_project("Проект", f"{REPO}-par", "proj-par")
        self.store.new_mission("proj-par", "Цель", BASE, "mission-par", parallel=True)
        self.apply("proj-par", cards=[card("card-1"), card("card-2")])
        # Executor по первой карточке выполнен — её аудитор-промпт.
        self.store.apply_result(fill(self.store.next_prompt("proj-par", card_id="card-1")))
        prompt = self.store.next_prompt("proj-par", card_id="card-1")
        self.assert_rule(prompt)


if __name__ == "__main__":
    unittest.main()
