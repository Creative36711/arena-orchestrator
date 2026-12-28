"""T2.3: AGENT-START.md — самодостаточная стартовая инструкция агента, сверенная с кодом."""

from __future__ import annotations

import json
import re
import unittest

from arena_orchestrator.cli import process_inbox_once
from support import ROOT, StoreTestCase, run_cli

BRIDGE = "https://github.com/Creative36711/supabase-local-bridge"


class TestAgentStart(StoreTestCase):
    def doc(self):
        return (ROOT / "AGENT-START.md").read_text(encoding="utf-8")

    def test_document_exists_and_covers_all_points(self):
        self.assertTrue((ROOT / "AGENT-START.md").is_file())
        text = " ".join(self.doc().split())  # фразы свёрнуты переносами строк — ищем по смыслу
        for phrase in (
            "Забери задание",
            "outbox/prompt-<step_id>.txt",
            "Сдай ответ",
            "inbox/",
            "applied/",
            "rejected/",
            ".result.json",
            ".error.txt",
            "duplicate",
            "Если ответ отклонён",
            "<<ЗАПОЛНИ",
            "текущему открытому шагу",
            "Как дотянуться до ПК владельца",
            "Ответ — данные, а не команды",
            "Ctrl+C",
            "SHA-256",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, text)

    def test_bridge_is_an_optional_tool_not_a_rule(self):
        text = " ".join(self.doc().split())
        self.assertEqual(text.count(BRIDGE), 1)
        self.assertIn("не обязательное правило", text)
        self.assertIn("Мост тебе не нужен", text)  # локальный агент на ПК владельца
        self.assertIn("README.md", text)  # перед первым использованием моста
        self.assertIn("AGENTS.md", text)
        self.assertIn("обход не изобретай", text)

    def test_paths_and_commands_match_real_behaviour(self):
        text = self.doc()
        self.start()  # открыт шаг Executor
        # handoff в реальности создаёт ровно тот файл outbox, что описан в документе.
        result = run_cli(self.db, "handoff", "--project", "proj-a")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        step_id = re.search(r"Шаг: (\S+)", result.stdout).group(1)
        base = self.db.absolute().parent
        self.assertTrue((base / "outbox" / f"prompt-{step_id}.txt").is_file())
        # watch в реальности пишет те же файлы результата/ошибки, что названы в документе.
        inbox = base / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        (inbox / "answer.json").write_text(json.dumps(self.answer(), ensure_ascii=False), encoding="utf-8")
        process_inbox_once(self.store, inbox)
        self.assertTrue((base / "applied" / "answer.result.json").is_file())
        (inbox / "broken.json").write_text('{\n  "summary": "незакрытая строка\n}\n', encoding="utf-8")
        process_inbox_once(self.store, inbox)
        self.assertTrue((base / "rejected" / "broken.error.txt").is_file())
        # Команды из шпаргалки существуют в настоящей командной строке.
        help_text = run_cli(self.db, "--help").stdout
        for command in ("handoff", "prompt", "validate", "watch", "apply"):
            with self.subTest(command=command):
                self.assertIn(command, help_text)
                self.assertIn(f"arena_orchestrator {command}", text)


if __name__ == "__main__":
    unittest.main()
