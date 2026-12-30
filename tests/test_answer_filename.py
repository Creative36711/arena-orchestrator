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
from pathlib import Path

from arena_orchestrator.cli import process_inbox_once
from arena_orchestrator.store import Store
from support import BASE, REPO, TempDirTestCase, card, fill, run_cli, template_of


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


class TestAnswerFilenameCollisions(TempDirTestCase):
    """D-010: имя ответа выводится только из step_id, поэтому чужой шаг и чужая
    миссия не могут занять этот файл, а приёмка inbox не затирает уже
    обработанный файл с тем же именем.

    Коллизия шагов: два открытых шага параллельной миссии — ответ карточки 1 под
    каноническим именем шага карточки 2 отклоняется с именем ожидаемого файла.
    Коллизия миссий: имя шага завершённой миссии отклоняется для шага следующей
    миссии того же проекта. Перезапись: живое (до развёртывания) имя
    ``executor-step-<step_id>.json`` разбирается watch, но второй файл с тем же
    именем получает суффикс — первый остаётся байт-в-байт прежним.
    """

    def setUp(self):
        super().setUp()
        self.db = self.dir / "nested" / "base.db"

    def ok(self, *args):
        result = run_cli(self.db, *args)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        return result.stdout

    def bridge_project(self, *, parallel=False):
        """Bridge-проект с миссией; возвращает Store для работы с шагами."""
        self.ok("init")
        self.ok("project-create", "--name", "Проект", "--repo", REPO, "--id", "proj-a",
                "--access-mode", "through the bridge", "--host-name", "DESKTOP-TEST1")
        args = ["new-mission", "--project", "proj-a", "--goal", "Приветствие",
                "--base-sha", BASE, "--id", "mission-a"]
        if parallel:
            args.append("--parallel")
        self.ok(*args)
        return Store(self.db)

    @property
    def inbox(self):
        return self.db.absolute().parent / "inbox"

    @property
    def applied(self):
        return self.db.absolute().parent / "applied"

    def write(self, name, payload):
        path = self.dir / name
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def test_prompt_prints_canonical_path_for_every_role(self):
        # Критерий 1: точный путь файла ответа есть в промпте каждой роли —
        # Reviewer (proposal и resolution), Executor и Auditor.
        store = self.bridge_project(parallel=True)
        proposal = store.next_prompt("proj-a")
        store.apply_result(fill(proposal, cards=[card("card-1"), card("card-2")]))
        executors = [store.next_prompt("proj-a", card_id=card_id) for card_id in ("card-1", "card-2")]
        store.apply_result(fill(executors[0]))
        auditor = store.next_prompt("proj-a", card_id="card-1")
        feedback = {key: template_of(executors[1])[key]
                    for key in ("type", "project_id", "mission_id", "step_id", "card_id", "attempt")}
        feedback.update(type="executor_feedback", kind="question",
                        message="Какой формат выхода нужен?", blocking=True)
        store.apply_result(feedback)
        resolution = store.next_prompt("proj-a", card_id="card-2")

        prompts = {"reviewer-proposal": proposal, "executor-card-1": executors[0],
                   "executor-card-2": executors[1], "auditor": auditor,
                   "reviewer-resolution": resolution}
        steps = set()
        for role, prompt in prompts.items():
            with self.subTest(role=role):
                step_id = template_of(prompt)["step_id"]
                self.assertIn(str(self.inbox / f"answer-{step_id}.json"), prompt)
                self.assertIn("canonical answer-<step_id>.json derived", prompt)
                self.assertIn("never reuse or overwrite the file written for another step", prompt)
                # Имена шагов различаются: один файл не обслуживает два шага.
                self.assertNotIn(step_id, steps)
                steps.add(step_id)
        self.assertEqual(len(steps), len(prompts))

    def test_foreign_step_canonical_name_is_refused(self):
        # Критерий 3: файл, канонический для другого шага, не принимается.
        store = self.bridge_project(parallel=True)
        store.apply_result(fill(store.next_prompt("proj-a"),
                                cards=[card("card-1"), card("card-2")]))
        payload = fill(store.next_prompt("proj-a", card_id="card-1"))
        other = fill(store.next_prompt("proj-a", card_id="card-2"))
        self.assertNotEqual(payload["step_id"], other["step_id"])
        foreign = self.write(f"answer-{other['step_id']}.json", payload)

        for command in ("validate", "apply"):
            with self.subTest(command=command):
                result = run_cli(self.db, command, "--file", str(foreign))
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(f"answer-{payload['step_id']}.json", result.stderr)
        # Отказ ничего не применил: обе карточки ждут ответа на своих шагах.
        for card_id, step_id in (("card-1", payload["step_id"]), ("card-2", other["step_id"])):
            self.assertEqual(template_of(store.next_prompt("proj-a", card_id=card_id))["step_id"], step_id)
        canonical = self.write(f"answer-{payload['step_id']}.json", payload)
        self.assertEqual(self.ok("validate", "--file", str(canonical)).strip(), "OK")

    def test_other_mission_step_name_is_refused(self):
        # Критерий 3: имя шага прежней миссии не подходит шагу следующей.
        store = self.bridge_project()
        previous = []
        for _ in range(4):  # reviewer → executor → auditor → final acceptance
            prompt = store.next_prompt("proj-a")
            previous.append(template_of(prompt)["step_id"])
            store.apply_result(fill(prompt))
        self.assertEqual(store.status("proj-a")["mission"]["stage"], "completed")

        store.new_mission("proj-a", "Вторая цель", BASE, "mission-b")
        payload = fill(store.next_prompt("proj-a"))
        self.assertEqual(payload["mission_id"], "mission-b")
        self.assertNotIn(payload["step_id"], previous)
        foreign = self.write(f"answer-{previous[0]}.json", payload)

        result = run_cli(self.db, "validate", "--file", str(foreign))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn(f"answer-{payload['step_id']}.json", result.stderr)
        # Ответ следующей миссии принимается только под своим каноническим именем.
        canonical = self.write(f"answer-{payload['step_id']}.json", payload)
        self.assertEqual(self.ok("validate", "--file", str(canonical)).strip(), "OK")

    def test_watch_accepts_legacy_name_and_never_overwrites(self):
        # Критерий 2 и 3: живое имя до развёртывания продолжает разбираться watch,
        # а второй файл с уже обработанным именем не затирает первый.
        store = self.bridge_project()
        store.apply_result(fill(store.next_prompt("proj-a")))
        executor = fill(store.next_prompt("proj-a"))
        legacy_name = f"executor-step-{executor['step_id']}.json"
        self.inbox.mkdir(parents=True, exist_ok=True)
        (self.inbox / legacy_name).write_text(json.dumps(executor, ensure_ascii=False), encoding="utf-8")
        messages = process_inbox_once(store, self.inbox)
        self.assertTrue(any("применён" in message for message in messages), messages)
        first = (self.applied / legacy_name).read_bytes()

        auditor = fill(store.next_prompt("proj-a"))
        (self.inbox / legacy_name).write_text(json.dumps(auditor, ensure_ascii=False), encoding="utf-8")
        messages = process_inbox_once(store, self.inbox)
        self.assertTrue(any("применён" in message for message in messages), messages)

        names = {path.name for path in self.applied.iterdir()}
        second = f"{Path(legacy_name).stem}-2{Path(legacy_name).suffix}"
        self.assertIn(legacy_name, names)
        self.assertIn(second, names)
        self.assertEqual((self.applied / legacy_name).read_bytes(), first)
        self.assertNotEqual((self.applied / second).read_bytes(), first)


if __name__ == "__main__":
    unittest.main()
