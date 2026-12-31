"""Протокол доставки промптов (D-013): SIZE/SHA в карточке и стартовой фразе,
резка длинного промпта на части с манифестом, проверка целостности."""

from __future__ import annotations

import hashlib
import json
import os
import re
import unittest
from pathlib import Path

from arena_orchestrator.files import PROMPT_PART_CHARS, PROMPT_SPLIT_CHARS, sha256_hex, split_prompt
from support import BASE, REPO, TempDirTestCase, run_cli


def saved_bytes(text: str) -> bytes:
    """То же правило сохранения, что и в программе: rstrip + перевод строк, BOM на Windows."""
    encoding = "utf-8-sig" if os.name == "nt" else "utf-8"
    return f"{text.rstrip()}\n".replace("\n", os.linesep).encode(encoding)


class PromptDeliveryTestCase(TempDirTestCase):
    def ok(self, *args, **options):
        result = run_cli(self.db, *args, **options)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        return result.stdout

    def refused(self, *args, code=2, **options):
        result = run_cli(self.db, *args, **options)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertEqual(result.stdout, "")
        return result.stderr

    def prepare(self, *, bridge=True, goal="Приветствие"):
        self.ok("init")
        self.ok("project-create", "--name", "Проект", "--repo", REPO, "--id", "proj-a")
        if bridge:
            self.ok("project-set", "--project", "proj-a", "--access-mode", "through the bridge",
                    "--host-name", "DESKTOP-TEST1")
        self.ok("new-mission", "--project", "proj-a", "--goal", goal, "--base-sha", BASE, "--id", "mission-a")

    def prepare_long(self):
        """Миссия с целью длиннее лимита резки: промпт гарантированно больше PROMPT_SPLIT_CHARS."""
        goal_file = self.dir / "goal.txt"
        goal_file.write_text("Очень длинное задание владельца. " * 700, encoding="utf-8")
        self.ok("init")
        self.ok("project-create", "--name", "Проект", "--repo", REPO, "--id", "proj-a")
        self.ok("project-set", "--project", "proj-a", "--access-mode", "through the bridge",
                "--host-name", "DESKTOP-TEST1")
        self.ok("new-mission", "--project", "proj-a", "--goal-file", str(goal_file),
                "--base-sha", BASE, "--id", "mission-a")

    def prompt_text(self) -> str:
        return self.ok("prompt", "--project", "proj-a")

    def outbox(self) -> Path:
        return self.db.absolute().parent / "outbox"

    def card_values(self, card: str):
        size = int(re.search(r"SIZE=(\d+) байт", card).group(1))
        digest = re.search(r"SHA256=([0-9a-f]{64})", card).group(1)
        return size, digest


class TestSplitHelpers(unittest.TestCase):
    def test_split_keeps_order_and_content(self):
        text = "привет" * 5000  # 15000 символов
        parts = split_prompt(text)
        self.assertEqual("".join(parts), text)
        self.assertTrue(all(len(part) <= PROMPT_PART_CHARS for part in parts))
        self.assertGreaterEqual(len(parts), 4)

    def test_split_15000_chars_exact(self):
        text = "abc" * 5000  # 15000 символов ровно
        parts = split_prompt(text)
        self.assertEqual([len(part) for part in parts[:-1]],
                         [PROMPT_PART_CHARS] * (len(text) // PROMPT_PART_CHARS))
        self.assertEqual("".join(parts), text)

    def test_sha256_hex_matches_hashlib(self):
        data = b"prompt bytes"
        self.assertEqual(sha256_hex(data), hashlib.sha256(data).hexdigest())

    def test_split_limit_chars(self):
        text = "x" * (PROMPT_SPLIT_CHARS + 1)
        self.assertTrue(all(len(p) <= PROMPT_PART_CHARS for p in split_prompt(text)))


class TestHandoffDeliveryBlock(PromptDeliveryTestCase):
    def test_size_and_sha_match_file_bytes(self):
        self.prepare()
        prompt = self.prompt_text()
        card = self.ok("handoff", "--project", "proj-a")
        size, digest = self.card_values(card)
        step_id = re.search(r"Шаг: (\S+)", card).group(1)
        file = self.outbox() / f"prompt-{step_id}.txt"
        raw = file.read_bytes()
        self.assertEqual(size, len(raw))
        self.assertEqual(digest, hashlib.sha256(raw).hexdigest())
        self.assertEqual(raw, saved_bytes(prompt))
        # Те же значения — в стартовой фразе агента.
        self.assertIn(f"SIZE={size}", card)
        self.assertIn(f"SHA256={digest}", card)

    def test_starter_has_delivery_block(self):
        self.prepare()
        card = self.ok("handoff", "--project", "proj-a")
        starter = card.split("Стартовая фраза для чата:\n", 1)[1].split("\nПолный технический промпт:", 1)[0]
        self.assertIn("SIZE=", starter)
        self.assertIn("SHA256=", starter)
        # Запрет скрейпинга вывода команд.
        self.assertIn("Не собирай промпт из вывода команд", starter)
        self.assertIn("ps/relay_tasks", starter)
        # Приоритет маршрутов доставки.
        for phrase in ("файл напрямую", "мост pull", "Drive .txt", "manifest.json"):
            self.assertIn(phrase, starter)
        # Свежий чистый чат для Auditor и Reviewer.
        self.assertIn("новый чистый чат", " ".join(starter.split()))
        # Несовпадение SIZE/SHA — стоп, а не выполнение.
        self.assertIn("STOP", starter)

    def test_short_prompt_is_not_split(self):
        self.prepare()
        self.ok("handoff", "--project", "proj-a")
        names = sorted(p.name for p in self.outbox().iterdir())
        self.assertFalse(any(".manifest.json" in name or ".part" in name for name in names))
        self.assertEqual(len(list(self.outbox().glob("prompt-*.txt"))), 1)


class TestLongPromptSplit(PromptDeliveryTestCase):
    def test_15000_char_prompt_split_and_manifest(self):
        self.prepare_long()
        prompt = self.prompt_text()
        # Печать добавляет перевод строки в конец: сравниваем с промптом без него.
        prompt = prompt[:-1] if prompt.endswith("\n") else prompt
        self.assertGreater(len(prompt), PROMPT_SPLIT_CHARS)
        card = self.ok("handoff", "--project", "proj-a")
        match = re.search(r"Шаг: (\S+)", card)
        step_id = match.group(1)
        stem = f"prompt-{step_id}"
        outbox = self.outbox()
        whole = outbox / f"{stem}.txt"
        self.assertTrue(whole.is_file())
        # Части: не больше лимита символов, склейка — ровно текст промпта.
        parts = sorted(outbox.glob(f"{stem}.part*.txt"))
        self.assertGreaterEqual(len(parts), 4)
        self.assertEqual("".join(p.read_text(encoding="utf-8") for p in parts), prompt)
        for part in parts:
            self.assertLessEqual(len(part.read_text(encoding="utf-8")), PROMPT_PART_CHARS)
        # Манифест: имена, размеры и SHA256 частей и целого файла.
        manifest = json.loads((outbox / f"{stem}.manifest.json").read_bytes())
        self.assertEqual(manifest["file"], whole.name)
        self.assertEqual(manifest["size"], len(whole.read_bytes()))
        self.assertEqual(manifest["sha256"], hashlib.sha256(whole.read_bytes()).hexdigest())
        self.assertEqual(manifest["part_chars"], PROMPT_PART_CHARS)
        self.assertEqual(manifest["chars"], len(prompt))
        self.assertEqual([p["name"] for p in manifest["parts"]], [p.name for p in parts])
        for entry, part in zip(manifest["parts"], parts):
            payload = part.read_bytes()
            self.assertEqual(entry["size"], len(payload))
            self.assertEqual(entry["sha256"], hashlib.sha256(payload).hexdigest())
        # Карточка сообщает о резке и называет манифест; SIZE/SHA — целого файла.
        size, digest = self.card_values(card)
        self.assertEqual(size, len(whole.read_bytes()))
        self.assertEqual(digest, hashlib.sha256(whole.read_bytes()).hexdigest())
        self.assertIn(f"{stem}.manifest.json", card)

    def test_repeat_handoff_reuses_parts_and_manifest(self):
        self.prepare_long()
        self.ok("handoff", "--project", "proj-a")
        before = {p.name: p.read_bytes() for p in self.outbox().iterdir()}
        again = self.ok("handoff", "--project", "proj-a")
        after = {p.name: p.read_bytes() for p in self.outbox().iterdir()}
        self.assertEqual(before, after)
        self.assertIn("не перезаписывался", again)


class TestPromptCheck(PromptDeliveryTestCase):
    def test_prompt_check_ok(self):
        self.prepare()
        self.ok("handoff", "--project", "proj-a")
        file = next(self.outbox().glob("prompt-*.txt"))
        raw = file.read_bytes()
        result = run_cli(self.db, "prompt", "--check-file", str(file),
                         "--size", str(len(raw)), "--sha256", hashlib.sha256(raw).hexdigest())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("OK"))

    def test_prompt_check_size_mismatch_refused(self):
        self.prepare()
        self.ok("handoff", "--project", "proj-a")
        file = next(self.outbox().glob("prompt-*.txt"))
        raw = file.read_bytes()
        stderr = self.refused("prompt", "--check-file", str(file),
                              "--size", str(len(raw) + 1), "--sha256", hashlib.sha256(raw).hexdigest())
        self.assertIn("SIZE", stderr)
        self.assertIn("Промпт не принят", stderr)

    def test_prompt_check_sha_mismatch_refused(self):
        self.prepare()
        self.ok("handoff", "--project", "proj-a")
        file = next(self.outbox().glob("prompt-*.txt"))
        raw = file.read_bytes()
        stderr = self.refused("prompt", "--check-file", str(file),
                              "--size", str(len(raw)), "--sha256", "0" * 64)
        self.assertIn("SHA256", stderr)
        self.assertIn("Промпт не принят", stderr)

    def test_prompt_check_manifest_ok(self):
        self.prepare_long()
        self.ok("handoff", "--project", "proj-a")
        manifest = next(self.outbox().glob("*.manifest.json"))
        result = run_cli(self.db, "prompt", "--manifest", str(manifest))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("OK"))

    def test_prompt_check_manifest_detects_corrupt_part(self):
        self.prepare_long()
        self.ok("handoff", "--project", "proj-a")
        part = sorted(self.outbox().glob("*.part*.txt"))[0]
        payload = bytearray(part.read_bytes())
        payload[0] ^= 0xFF
        part.write_bytes(bytes(payload))
        manifest = next(self.outbox().glob("*.manifest.json"))
        stderr = self.refused("prompt", "--manifest", str(manifest))
        self.assertIn("Промпт не принят", stderr)
        self.assertIn(part.name, stderr)

    def test_prompt_check_rejects_ambiguous_arguments(self):
        self.prepare()
        file = self.outbox() / "prompt.txt"
        self.refused("prompt", "--check-file", str(file), "--manifest", str(file))


class TestVerifiedReception(PromptDeliveryTestCase):
    """card-1 (stage4-recovery-v1): маршруты по месту агента, окна, запрет перепечатки, STOP с окном."""

    def starter(self, card: str) -> str:
        return card.split("Стартовая фраза для чата:\n", 1)[1].split("\nПолный технический промпт:", 1)[0]

    def test_files_section_qualifies_routes_and_forbids_retyping(self):
        self.prepare()
        prompt = " ".join(self.prompt_text().split())
        for phrase in ("Route by location", "readable in this environment", "--check-file <file>",
                       "attached the prompt file", "offset/len", "no longer than 3000",
                       "Do not re-type windows", "hand-build base64",
                       "name the window", "file -> upload to shared storage -> download"):
            self.assertIn(phrase, prompt)

    def test_files_section_pull_and_drive_only_for_disk_channels(self):
        self.prepare()
        prompt = " ".join(self.prompt_text().split())
        self.assertIn("only when the channel puts the file on disk without the model's involvement", prompt)

    def test_starter_route_order_and_window_stop(self):
        self.prepare()
        starter = " ".join(self.starter(self.ok("handoff", "--project", "proj-a")).split())
        order = [starter.index(marker) for marker in
                 ("0) файл прикреплён", "1) файл напрямую", "2) через мост", "3) мост pull")]
        self.assertEqual(order, sorted(order))
        self.assertIn("offset/len", starter)
        self.assertIn("не длиннее 3000", starter)
        self.assertIn("Окна не перепечатывай в файлы и не собирай base64 вручную", starter)
        self.assertIn("назови номер окна", starter)
        self.assertIn("фактическом несовпадении", starter)

    def test_direct_card_has_no_recipe(self):
        self.prepare(bridge=False)
        self.ok("project-set", "--project", "proj-a", "--access-mode", "direct")
        starter = self.starter(self.ok("handoff", "--project", "proj-a"))
        self.assertNotIn("offset/len", starter)
        self.assertNotIn("STOP", starter)


if __name__ == "__main__":
    unittest.main()
