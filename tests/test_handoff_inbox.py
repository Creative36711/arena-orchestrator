"""Путь inbox выводится из пути файла промпта без настройки проекта."""

from __future__ import annotations

import hashlib
import json
import re
import unittest
from pathlib import Path

from arena_orchestrator.files import PROMPT_PART_CHARS
from support import BASE, REPO, TempDirTestCase, run_cli


class TestHandoffInbox(TempDirTestCase):
    def ok(self, *args):
        result = run_cli(self.db, *args)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        return result.stdout

    def prepare(self):
        self.ok("init")
        self.ok("project-create", "--name", "Проект", "--repo", REPO, "--id", "proj-a")
        self.ok("new-mission", "--project", "proj-a", "--goal", "Приветствие", "--base-sha", BASE,
                "--id", "mission-a")

    def assert_inbox_derived_from_prompt(self, card):
        prefix = "Полный технический промпт: "
        prompt = Path(next(line[len(prefix):] for line in card.splitlines() if line.startswith(prefix)))
        inbox = prompt.parent.with_name("inbox")
        self.assertTrue(prompt.is_file())
        self.assertEqual(inbox, self.db.absolute().parent / "inbox")
        self.assertIn(f"Inbox для JSON-ответов: {inbox}", card)
        self.assertLess(card.index(f"{prefix}{prompt}"), card.index(f"Inbox для JSON-ответов: {inbox}"))

    def test_default_handoff_needs_no_project_setting(self):
        self.db = self.dir / "nested" / "base.db"
        self.prepare()
        self.assert_inbox_derived_from_prompt(self.ok("handoff", "--project", "proj-a"))

    def test_long_cyrillic_prompt_parts_manifest_and_first_mismatch(self):
        """Длинный кириллический промпт: части, манифест и отказ при расхождении (D-013/D-020)."""
        goal_file = self.dir / "goal.txt"
        goal_file.write_text("Очень длинное кириллическое задание владельца про доставку. " * 500,
                             encoding="utf-8")
        self.ok("init")
        self.ok("project-create", "--name", "Проект", "--repo", REPO, "--id", "proj-a")
        self.ok("project-set", "--project", "proj-a", "--access-mode", "through the bridge",
                "--host-name", "DESKTOP-TEST1")
        self.ok("new-mission", "--project", "proj-a", "--goal-file", str(goal_file),
                "--base-sha", BASE, "--id", "mission-a")
        card = self.ok("handoff", "--project", "proj-a")
        step_id = re.search(r"Шаг: (\S+)", card).group(1)
        stem = f"prompt-{step_id}"
        outbox = self.db.absolute().parent / "outbox"
        whole = outbox / f"{stem}.txt"
        parts = sorted(outbox.glob(f"{stem}.part*.txt"))
        self.assertGreaterEqual(len(parts), 4)
        # Части: не длиннее порога (и не длиннее 3500), каждая целиком помещается
        # в один ответ коннектора после JSON-экранирования кириллицы.
        texts = []
        for part in parts:
            text = part.read_text(encoding="utf-8")
            texts.append(text)
            self.assertLessEqual(len(text), PROMPT_PART_CHARS)
            self.assertLessEqual(len(text), 3500)
            self.assertLessEqual(len(json.dumps(text, ensure_ascii=True)), 10_000)
        # Сборка частей в порядке манифеста воспроизводит сохранённый файл
        # (utf-8-sig снимает BOM Windows при чтении целого файла).
        manifest = json.loads((outbox / f"{stem}.manifest.json").read_bytes())
        self.assertEqual([entry["name"] for entry in manifest["parts"]], [part.name for part in parts])
        self.assertEqual("".join(texts), whole.read_text(encoding="utf-8-sig"))
        raw = whole.read_bytes()
        self.assertEqual(manifest["size"], len(raw))
        self.assertEqual(manifest["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(manifest["part_chars"], PROMPT_PART_CHARS)
        for entry, part in zip(manifest["parts"], parts):
            payload = part.read_bytes()
            self.assertEqual((entry["size"], entry["sha256"]),
                             (len(payload), hashlib.sha256(payload).hexdigest()))
        # Проверка входа по манифесту проходит, а подмена части — отказ,
        # который называет первую точную часть расхождения.
        good = run_cli(self.db, "prompt", "--manifest", str(outbox / f"{stem}.manifest.json"))
        self.assertEqual((good.returncode, good.stderr), (0, ""), good.stderr)
        damaged = bytearray(parts[1].read_bytes())
        damaged[0] ^= 0xFF
        parts[1].write_bytes(bytes(damaged))
        refused = run_cli(self.db, "prompt", "--manifest", str(outbox / f"{stem}.manifest.json"))
        self.assertEqual(refused.returncode, 2)
        self.assertEqual(refused.stdout, "")
        self.assertIn("Промпт не принят", refused.stderr)
        self.assertIn(parts[1].name, refused.stderr)

    def test_bridge_handoff_prints_inbox_next_to_outbox(self):
        self.db = self.dir / "nested" / "base.db"
        self.prepare()
        self.ok("project-set", "--project", "proj-a", "--access-mode", "through the bridge",
                "--host-name", "DESKTOP-TEST1")
        card = self.ok("handoff", "--project", "proj-a")
        self.assert_inbox_derived_from_prompt(card)
        self.assertIn("https://github.com/Creative36711/supabase-local-bridge", card)
        self.assertIn("DESKTOP-TEST1", card)


if __name__ == "__main__":
    unittest.main()
