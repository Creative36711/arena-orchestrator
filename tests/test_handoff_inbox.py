"""Путь inbox выводится из пути файла промпта без настройки проекта."""

from __future__ import annotations

import hashlib
import json
import re
import unittest
from pathlib import Path

from arena_orchestrator.files import PROMPT_PART_CHARS
from support import BASE, REPO, TempDirTestCase, fill, run_cli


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


class TestBridgeRecipe(TempDirTestCase):
    """card-9 (stage4-recovery-v1): рецепт доставки в стартовой фразе, карточка коррекции, starter-файл."""

    def ok(self, *args):
        result = run_cli(self.db, *args)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        return result.stdout

    def prepare(self, access="through the bridge", host="DESKTOP-TEST1"):
        self.ok("init")
        self.ok("project-create", "--name", "Проект", "--repo", REPO, "--id", "proj-a")
        self.ok("project-set", "--project", "proj-a", "--access-mode", access, "--host-name", host)
        self.ok("new-mission", "--project", "proj-a", "--goal", "Приветствие", "--base-sha", BASE,
                "--id", "mission-a")

    def open_executor(self):
        """Ответить на предложение Reviewer: открытый шаг становится Executor."""
        proposal = fill(self.ok("prompt", "--project", "proj-a"))
        path = self.dir / f"answer-{proposal['step_id']}.json"
        path.write_text(json.dumps(proposal, ensure_ascii=False), encoding="utf-8")
        self.ok("apply", "--file", str(path))

    def card(self):
        return self.ok("handoff", "--project", "proj-a")

    def starter(self, card):
        return card.split("Стартовая фраза для чата:\n", 1)[1].split("\nВыполни его точно", 1)[0]

    def step_of(self, card):
        return re.search(r"Шаг: (\S+)", card).group(1)

    def outbox(self):
        return self.db.absolute().parent / "outbox"

    def test_starter_is_one_line_and_names_its_file(self):
        self.prepare()
        card = self.card()
        starter = self.starter(card)
        self.assertNotIn("\n", starter)
        saved = self.outbox() / f"starter-{self.step_of(card)}.txt"
        self.assertIn(f"«{saved}»", starter)
        self.assertEqual(saved.read_bytes().decode("utf-8-sig").strip(), starter)
        # Повтор того же шага обновляет файл и не падает.
        saved.write_text("старое", encoding="utf-8")
        again = self.card()
        self.assertEqual(self.starter(again), starter)
        self.assertEqual(saved.read_bytes().decode("utf-8-sig").strip(), starter)

    def test_delivery_command_is_one_line_with_real_paths(self):
        self.db = self.dir / "it's" / "base.db"  # апостроф в пути удваивается
        self.prepare()
        card = self.card()
        starter = self.starter(card)
        step_id = self.step_of(card)
        answer = self.db.absolute().parent / "inbox" / f"answer-{step_id}.json"
        self.assertIn("with a(s, h) as (values ($ans$<весь текст файла>$ans$::text, '<SHA-256 файла>'))", starter)
        self.assertIn("'path', '" + answer.as_posix().replace("'", "''") + "'", starter)
        self.assertIn("p_host := 'DESKTOP-TEST1'", starter)
        self.assertIn(f"p_title := '{step_id}: ответ'", starter)
        self.assertIn("validate --file", starter)
        self.assertIn("it''''s", starter)  # путь с апострофом: PowerShell и SQL, каждый удвоил
        self.assertIn("$LASTEXITCODE", starter)
        self.assertIn("OK и 0", starter)
        self.assertIn("relay_blobs", starter)
        self.assertIn("запасной путь", starter)
        self.assertIn("не жди владельца", starter)
        self.assertIn("3–5 строк", starter)
        self.assertNotIn("operator", starter)  # помощник из примечания в репозиторий не входит

    def test_executor_rules_only_for_executor(self):
        self.prepare()
        self.open_executor()
        executor = self.starter(self.card())
        self.assertIn("сразу после push", executor)
        self.assertIn("git fetch origin", executor)
        self.assertIn("без --hard", executor)
        reviewer_dir = self.dir / "reviewer"
        reviewer_dir.mkdir()
        self.db = reviewer_dir / "base.db"
        self.prepare()
        reviewer = self.starter(self.card())
        self.assertNotIn("сразу после push", reviewer)
        self.assertIn("validate --file", reviewer)

    def test_drive_route_comes_first_inside_bridge_route_two(self):
        self.prepare()
        starter = " ".join(self.starter(self.card()).split())
        drive = starter.index("Google Drive .txt")
        self.assertLess(starter.index("2) через мост"), drive)
        self.assertLess(drive, starter.index("3) мост pull"))
        for phrase in ("google_drive.initiate_resumable_upload", "parent_id null", "drive-put.ps1",
                       "-Keep", "download_file", "delete_file", "загрузка не завершилась",
                       "--check-file для целого файла", "offset/len не длиннее 3000",
                       "probe", "pull", "substring-окна", "hash-0"):
            self.assertIn(phrase, starter)
        # Пункты 0) и 1) по-прежнему до моста.
        self.assertLess(starter.index("0) файл прикреплён"), starter.index("2) через мост"))

    def test_chat_line_reuses_old_chat_only_for_same_step(self):
        self.prepare()
        self.ok("label-set", "--project", "proj-a", "--role", "reviewer", "--label", "AO-REV-01")
        card = self.card()
        self.assertIn("переиспользуйте чат с этой меткой, только если в нём уже начат этот же шаг", card)
        self.assertIn("новый чистый чат", " ".join(self.starter(card).split()))

    def test_non_bridge_card_prints_validate_line(self):
        self.prepare(access="not through the bridge")
        card = self.card()
        answer = self.db.absolute().parent / "inbox" / f"answer-{self.step_of(card)}.json"
        check = next(line for line in card.splitlines() if line.startswith("Проверка ответа: "))
        self.assertIn("validate", check)
        self.assertIn(f'--file "{answer}"', check)
        self.assertIn(f'--db "{self.db.absolute()}"', check)
        self.assertNotIn("execute_query", card)

    def test_correction_card_points_to_correction_file(self):
        self.prepare()
        self.open_executor()
        step_id = self.step_of(self.card())
        inbox = self.db.absolute().parent / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        broken = inbox / f"answer-{step_id}.json"
        broken.write_text("{не json", encoding="utf-8")
        run_cli(self.db, "apply", "--file", str(broken))  # отказ формы: выдаётся коррекция
        correction = self.outbox() / f"correction-{step_id}-1.txt"
        self.assertTrue(correction.is_file())
        card = self.card()
        self.assertIn("тот же чат, в котором уже работает этот шаг, — новый не создавать", card)
        self.assertIn("Коррекция ответа: 1 из 3", card)
        raw = correction.read_bytes()
        starter = self.starter(card)
        self.assertIn(f"«{correction}»", starter)
        self.assertIn(f"SIZE={len(raw)} байт, SHA256={hashlib.sha256(raw).hexdigest()}", starter)
        self.assertNotIn("Полный технический промпт", card)
        self.assertEqual(card.count("Чат:"), 1)


if __name__ == "__main__":
    unittest.main()
