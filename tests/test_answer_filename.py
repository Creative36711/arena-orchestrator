"""D-010: каноническое имя файла ответа answer-<step_id>.json.

Bridge-проект: точный ожидаемый путь — в промпте и в карточке handoff, прямой
validate/apply --file принимает новый ответ только под каноническим именем,
а watch продолжает разбирать файлы inbox со старыми именами. Проекты без
bridge-режима промпт и приём ответов не меняют.
"""

from __future__ import annotations

import json
import re
import unittest

from arena_orchestrator.cli import process_inbox_once
from arena_orchestrator.store import Store
from support import BASE, REPO, TempDirTestCase, fill, run_cli, template_of


class TestAnswerFilename(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.db = self.dir / "nested" / "base.db"
        self.prepare(bridge=True)

    def ok(self, *args):
        result = run_cli(self.db, *args)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        return result.stdout

    def prepare(self, *, bridge):
        self.ok("init")
        create = ["project-create", "--name", "Проект", "--repo", REPO, "--id", "proj-a"]
        if bridge:
            create += ["--access-mode", "through the bridge", "--host-name", "DESKTOP-TEST1"]
        self.ok(*create)
        self.ok("new-mission", "--project", "proj-a", "--goal", "Приветствие", "--base-sha", BASE,
                "--id", "mission-a")

    def prompt(self):
        return self.ok("prompt", "--project", "proj-a")

    def expected_path(self, step_id):
        return self.db.absolute().parent / "inbox" / f"answer-{step_id}.json"

    def answer_file(self, name, payload):
        path = self.dir / name
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def test_bridge_prompt_contains_exact_expected_path(self):
        prompt = self.prompt()
        step_id = template_of(prompt)["step_id"]
        # Точный путь файла ответа напечатан в промпте, имя каноническое,
        # в чат — только подтверждение одной строкой (D-010).
        self.assertIn(str(self.expected_path(step_id)), prompt)
        self.assertIn("canonical answer-<step_id>.json derived", prompt)
        self.assertIn("only a one-line confirmation that the file has been written", prompt)

    def test_non_bridge_prompt_unchanged_and_any_name_accepted(self):
        self.db = self.dir / "plain" / "base.db"
        self.prepare(bridge=False)
        prompt = self.prompt()
        step_id = template_of(prompt)["step_id"]
        self.assertNotIn(str(self.expected_path(step_id)), prompt)
        self.assertNotIn("one-line confirmation", prompt)
        # Без bridge-режима прежний приём по любому имени файла работает.
        path = self.answer_file("answer.json", fill(prompt))
        self.assertEqual(self.ok("validate", "--file", str(path)).strip(), "OK")
        self.assertTrue(json.loads(self.ok("apply", "--file", str(path)))["applied"])

    def test_handoff_card_prints_expected_path_next_to_outbox_path(self):
        card = self.ok("handoff", "--project", "proj-a")
        step_id = re.search(r"Шаг: (\S+)", card).group(1)
        lines = card.splitlines()
        prompt_line = next(i for i, line in enumerate(lines) if line.startswith("Полный технический промпт: "))
        # Ожидаемый путь ответа — сразу за путём техпромпта в outbox.
        self.assertTrue(lines[prompt_line + 1].startswith("Ожидаемый файл ответа: "), lines[prompt_line + 1])
        self.assertIn(str(self.expected_path(step_id)), lines[prompt_line + 1])

    def test_validate_and_apply_accept_only_canonical_name(self):
        prompt = self.prompt()
        payload = fill(prompt)
        step_id = payload["step_id"]
        canonical = f"answer-{step_id}.json"

        wrong = self.answer_file(f"executor-{step_id}.json", payload)
        for command in ("validate", "apply"):
            with self.subTest(command=command, name="wrong"):
                result = run_cli(self.db, command, "--file", str(wrong))
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(canonical, result.stderr)
        # Отказ ничего не применил: открыт тот же шаг.
        self.assertEqual(template_of(self.prompt())["step_id"], step_id)
        # Источник без имени файла (stdin/--json) каноническое имя не требует.
        self.assertEqual(self.ok("validate", "--json", json.dumps(payload, ensure_ascii=False)).strip(), "OK")

        right = self.answer_file(canonical, payload)
        self.assertEqual(self.ok("validate", "--file", str(right)).strip(), "OK")
        self.assertTrue(json.loads(self.ok("apply", "--file", str(right)))["applied"])
        self.assertNotEqual(template_of(self.prompt())["step_id"], step_id)

    def test_watch_still_accepts_legacy_name_in_inbox(self):
        # Старые имена в inbox продолжают разбираться watch (D-010): строгость
        # прямого validate/apply --file их не ломает.
        payload = fill(self.prompt())
        inbox = self.db.absolute().parent / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        (inbox / "old-answer.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        messages = process_inbox_once(Store(self.db), inbox)
        self.assertTrue(any("применён" in message for message in messages), messages)
        self.assertTrue((self.db.absolute().parent / "applied" / "old-answer.json").is_file())


if __name__ == "__main__":
    unittest.main()
