"""D-019: квитанции приёмки, поля ответа, запрет обещать отклонённый SHA, lint фикстур (card-7)."""

from __future__ import annotations

import ast
import inspect
import json
import unittest
from pathlib import Path

from arena_orchestrator import answers, cli
from arena_orchestrator.errors import ValidationError
from arena_orchestrator.store import Store
from support import BASE, REPO, StoreTestCase, card, fill, run_cli


def _require_keys_argument_limit(func):
    """Множества обязательных и допустимых полей из первого require_keys(func)."""
    tree = ast.parse(inspect.getsource(func))
    symbols = {"_ENVELOPE": answers._ENVELOPE, "_CARD_ENVELOPE": answers._CARD_ENVELOPE,
               "extra_required": {"integrated_sha", "integration_basis"}}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        if node.func.id != "require_keys" or len(node.args) < 3:
            continue

        def evaluate(expr):
            if isinstance(expr, ast.Set):
                return {evaluate(item) for item in expr.elts}
            if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
                return expr.value
            if isinstance(expr, ast.Name) and expr.id in symbols:
                return set(symbols[expr.id])
            if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.BitOr):
                return evaluate(expr.left) | evaluate(expr.right)
            raise AssertionError(f"не удалось разобрать множество полей: {ast.dump(expr)}")

        return evaluate(node.args[1]), evaluate(node.args[2])
    raise AssertionError("require_keys не найден")


class TestAllowedFieldsParity(unittest.TestCase):
    """Критерий 3: подсказка answer_allowed_fields совпадает с read_*."""

    def test_executor_result_allowed_fields_match_reader(self):
        required, optional = _require_keys_argument_limit(answers.read_executor_result)
        expected = required | optional
        self.assertEqual(set(answers.answer_allowed_fields("executor_result")), expected)
        self.assertEqual(set(answers.answer_allowed_fields("executor_result", code_change=True)),
                         expected - {"result_text"})
        self.assertEqual(set(answers.answer_allowed_fields("executor_result", code_change=False)),
                         expected - {"sha", "branch", "pushed"})
        self.assertIn("skill_candidates", answers.answer_allowed_fields("executor_result"))

    def test_final_acceptance_allowed_fields_match_reader(self):
        required, optional = _require_keys_argument_limit(answers.read_final_acceptance)
        expected = (required | optional) - {"integrated_sha", "integration_basis"}
        self.assertEqual(set(answers.answer_allowed_fields("final_acceptance")), expected)
        self.assertEqual(set(answers.answer_allowed_fields("final_acceptance", parallel=True)),
                         expected | {"integrated_sha", "integration_basis"})
        for field in ("return_for_rework", "fix_cards"):
            self.assertIn(field, answers.answer_allowed_fields("final_acceptance"))


class TestReceiptsApplyAndWatch(StoreTestCase):
    """Критерий 4: одинаковые квитанции ручного apply и watch при любом исходе."""

    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        self.inbox = self.db.absolute().parent / "inbox"
        self.applied = self.db.absolute().parent / "applied"
        self.rejected = self.db.absolute().parent / "rejected"

    def _drop(self, name, payload):
        self.inbox.mkdir(parents=True, exist_ok=True)
        path = self.inbox / name
        content = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        path.write_text(content, encoding="utf-8")
        return path

    def _apply_manual(self, path):
        result = run_cli(self.db, "apply", "--file", str(path))
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def _apply_watch(self):
        messages = cli.process_inbox_once(self.store, self.inbox)
        self.assertEqual(len(messages), 1, messages)
        return messages[0]

    def _error_receipt(self, stem):
        reason = json.loads((self.rejected / f"{stem}.error.json").read_text(encoding="utf-8-sig"))
        text = (self.rejected / f"{stem}.error.txt").read_text(encoding="utf-8-sig")
        return {
            "reason": reason["reason"],
            "source_file": reason["source_file"],
            "expected_filename": reason["expected_filename"],
            "allowed_fields": reason["allowed_fields"],
            "first_line_in_txt": reason["reason"] in text,
            "name_in_txt": reason["expected_filename"] in text,
            "fields_in_txt": "Допустимые поля:" in text,
        }

    def test_accepted_receipt_identical_for_manual_apply_and_watch(self):
        proposal = fill(self.store.next_prompt("proj-a"))
        self._drop("proposal.json", proposal)
        manual = self._apply_manual(self.inbox / "proposal.json")
        self.assertTrue(manual["applied"])
        self.assertFalse((self.inbox / "proposal.json").exists())
        self.assertTrue((self.applied / "proposal.json").is_file())
        receipt = json.loads((self.applied / "proposal.result.json").read_text(encoding="utf-8-sig"))
        self.assertTrue(receipt["applied"])
        self.assertEqual(receipt["step_id"], manual["step_id"])

        executor = fill(self.store.next_prompt("proj-a"))
        self._drop("executor.json", executor)
        self._apply_watch()
        self.assertFalse((self.inbox / "executor.json").exists())
        self.assertTrue((self.applied / "executor.json").is_file())
        watch_receipt = json.loads((self.applied / "executor.result.json").read_text(encoding="utf-8-sig"))
        self.assertTrue(watch_receipt["applied"])
        self.assertEqual(watch_receipt["step_id"],
                         fill(self.store.next_prompt("proj-a"))["step_id"])
        self.assertFalse(list(self.inbox.iterdir()))

    def test_refusal_receipt_identical_for_manual_apply_and_watch(self):
        proposal = fill(self.store.next_prompt("proj-a"))
        self.store.apply_result(proposal)
        valid = fill(self.store.next_prompt("proj-a"))
        invalid = {**valid, "unexpected_field": 1}

        self._drop("answer.json", invalid)
        manual = run_cli(self.db, "apply", "--file", str(self.inbox / "answer.json"))
        self.assertEqual(manual.returncode, 2, manual.stderr)
        manual_receipt = self._error_receipt("answer")
        self.assertFalse((self.inbox / "answer.json").exists())
        self.assertTrue((self.rejected / "answer.json").is_file())

        self._drop("answer.json", invalid)
        watch_message = self._apply_watch()
        self.assertIn("отклонён", watch_message)
        watch_receipt = self._error_receipt("answer-2")
        self.assertEqual(manual_receipt, watch_receipt)
        self.assertEqual(watch_receipt["source_file"], "answer.json")
        self.assertIn("неизвестные поля: unexpected_field", watch_receipt["reason"])
        self.assertEqual(watch_receipt["expected_filename"], f"answer-{valid['step_id']}.json")
        self.assertIn("summary", watch_receipt["allowed_fields"])
        self.assertTrue(watch_receipt["first_line_in_txt"])
        self.assertTrue(watch_receipt["name_in_txt"])
        self.assertTrue(watch_receipt["fields_in_txt"])
        self.assertFalse((self.inbox / "answer.json").exists())

    def test_duplicate_receipt_identical_for_manual_apply_and_watch(self):
        proposal = fill(self.store.next_prompt("proj-a"))
        self._drop("proposal.json", proposal)
        manual = self._apply_manual(self.inbox / "proposal.json")
        self.assertTrue(manual["applied"])
        manual_receipt = json.loads((self.applied / "proposal.result.json").read_text(encoding="utf-8-sig"))

        self._drop("proposal.json", proposal)
        self._apply_watch()
        watch_receipt = json.loads((self.applied / "proposal-2.result.json").read_text(encoding="utf-8-sig"))
        self.assertTrue(watch_receipt.get("duplicate"))
        self.assertEqual(manual_receipt["step_id"], watch_receipt["step_id"])
        self.assertFalse((self.inbox / "proposal.json").exists())
        self.assertTrue((self.applied / "proposal-2.json").is_file())

    def test_negative_case_broken_json_never_silently_stays_in_inbox(self):
        proposal = fill(self.store.next_prompt("proj-a"))
        self.store.apply_result(proposal)
        self._drop("broken.json", '{\n  "type": "executor_result"\n')
        manual = run_cli(self.db, "apply", "--file", str(self.inbox / "broken.json"))
        self.assertEqual(manual.returncode, 2)
        self.assertFalse((self.inbox / "broken.json").exists())
        self.assertTrue((self.rejected / "broken.error.txt").is_file())
        self.assertTrue((self.rejected / "broken.error.json").is_file())
        self._drop("broken.json", '{\n  "type": "executor_result"\n')
        self._apply_watch()
        self.assertFalse((self.inbox / "broken.json").exists())
        self.assertTrue((self.rejected / "broken-2.error.json").is_file())


class TestRejectedShaPromise(StoreTestCase):
    """Критерий 5: ответ Reviewer не обещает повторно подать отклонённый SHA."""

    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        self.store.apply_result(fill(self.store.next_prompt("proj-a")))

    def _reject_first_sha(self):
        executor = fill(self.store.next_prompt("proj-a"))
        rejected_sha = executor["sha"]
        self.store.apply_result(executor)
        auditor = fill(self.store.next_prompt("proj-a"), verdict="rework",
                       remarks=["Нужен негативный тест"])
        self.store.apply_result(auditor)
        return executor, rejected_sha

    def _open_feedback_step(self):
        executor = fill(self.store.next_prompt("proj-a"))
        feedback = {key: executor[key] for key in
                    ("type", "project_id", "mission_id", "step_id", "card_id", "attempt")}
        feedback.update({"type": "executor_feedback", "kind": "question",
                         "message": "Можно ли сдать тот же коммит после замечаний?", "blocking": True})
        self.store.apply_result(feedback)
        from support import template_of
        return template_of(self.store.next_prompt("proj-a"))

    def test_answer_prescribing_rejected_sha_is_refused_with_new_commit_hint(self):
        _, rejected_sha = self._reject_first_sha()
        resolution = self._open_feedback_step()
        bad = {**resolution, "answer": f"Подайте executor_result снова с SHA {rejected_sha}"}
        before = self.store.status("proj-a")
        with self.assertRaises(ValidationError) as caught:
            self.store.validate_result(bad)
        message = str(caught.exception)
        self.assertIn(rejected_sha, message)
        self.assertIn("новый коммит поверх", message)
        self.assertEqual(self.store.status("proj-a"), before)
        good = {**resolution,
                "answer": f"SHA {rejected_sha} отклонён, не подавайте его снова; "
                          "сделайте новый коммит поверх"}
        self.assertTrue(self.store.apply_result(good)["applied"])
        # Отклонённый SHA по-прежнему не принимается в результате Executor.
        retry = fill(self.store.next_prompt("proj-a", card_id="card-1"), sha=rejected_sha)
        with self.assertRaises(ValidationError) as executor_error:
            self.store.validate_result(retry)
        self.assertIn("новый коммит поверх", str(executor_error.exception))

    def test_negative_case_answer_with_new_commit_hint_is_accepted(self):
        _, rejected_sha = self._reject_first_sha()
        resolution = self._open_feedback_step()
        good = {**resolution,
                "answer": f"SHA {rejected_sha} отклонён, не подавайте его снова; "
                          "сделайте новый коммит поверх"}
        self.assertTrue(self.store.validate_result(good)["valid"])
        self.assertTrue(self.store.apply_result(good)["applied"])


def _v2_proposal(envelope, card_data, criteria=None):
    return {
        "type": "mission_proposal",
        **envelope,
        "goal": "Цель",
        "criteria": criteria or [{"id": "c1", "text": "Критерий миссии"}],
        "cards": [card_data],
    }


class TestFixtureLint(StoreTestCase):
    """Критерий 6: lint плана-check: файлы команд и фикстуры критериев в allowed_paths."""

    def setUp(self):
        super().setUp()
        self.store.create_project("Проект", REPO, "proj-a")
        self.store.new_mission("proj-a", "Цель", BASE, "mission-a")
        self.envelope = {key: fill(self.store.next_prompt("proj-a"))[key]
                         for key in ("project_id", "mission_id", "step_id")}

    def _proposal(self, card_data, criteria=None):
        return _v2_proposal(self.envelope, card_data, criteria)

    def _card(self, **changes):
        base = {
            **card("card-1"),
            "covers": ["c1"],
            "negative_case": "Негативный случай",
            "allowed_paths": ["arena_orchestrator/answers.py"],
            "context_files": ["docs/process/PLAN.md"],
            "commands": ["python3 scripts/hygiene_gate.py"],
            "criteria": ["Проверка проходит"],
            "role_id": "executor",
        }
        base.update(changes)
        return base

    def _validate(self, payload):
        self.assertEqual(self.store.validate_result(payload)["valid"], True)
        return self.store.apply_result(payload)

    def test_command_file_outside_allowed_paths_is_refused_with_card_file_and_exit(self):
        payload = self._proposal(self._card())
        before = self.store.status("proj-a")
        with self.assertRaises(ValidationError) as caught:
            self.store.validate_result(payload)
        message = str(caught.exception)
        self.assertIn("card-1", message)
        self.assertIn("scripts/hygiene_gate.py", message)
        self.assertIn("allowed_paths", message)
        self.assertIn("depends_on", message)
        self.assertEqual(self.store.status("proj-a"), before)

    def test_negative_case_command_file_added_to_allowed_paths_passes(self):
        self.assertTrue(self._validate(self._proposal(
            self._card(allowed_paths=["arena_orchestrator/answers.py", "scripts/hygiene_gate.py"])))["applied"])

    def test_criterion_fixture_outside_allowed_paths_is_refused(self):
        payload = self._proposal(self._card(
            commands=["python3 -m unittest tests.test_hygiene"],
            criteria=["Сценарий опирается на tests/fixtures/sample.json"],
        ))
        with self.assertRaises(ValidationError) as caught:
            self.store.validate_result(payload)
        self.assertIn("card-1", str(caught.exception))
        self.assertIn("tests/fixtures/sample.json", str(caught.exception))
        self.assertIn("depends_on", str(caught.exception))

    def test_context_files_are_read_only_and_never_cause_refusal(self):
        payload = self._proposal(self._card(
            commands=["python3 -m unittest tests.test_hygiene"],
            context_files=["docs/process/PLAN.md", "tests/fixtures/read-only.json"],
            criteria=["Сверяется с docs/process/PLAN.md и tests/fixtures/read-only.json"],
        ))
        self.assertTrue(self._validate(payload)["applied"])

    def test_shared_command_file_between_simultaneous_cards_needs_depends_on(self):
        # Развязка allowed_paths действует в параллельном режиме (D-014): общий
        # файл oracle-команд у несравнимых карточек — отказ с выходом через depends_on.
        self.store.create_project("Проект", f"{REPO}-proj-p", "proj-p")
        self.store.new_mission("proj-p", "Цель", BASE, "mission-p", parallel=True)
        envelope = {key: fill(self.store.next_prompt("proj-p"))[key]
                    for key in ("project_id", "mission_id", "step_id")}
        first = self._card(
            id="card-1",
            allowed_paths=["arena_orchestrator/answers.py", "scripts/hygiene_gate.py"],
            commands=["python3 scripts/hygiene_gate.py"],
        )
        second = self._card(
            id="card-2",
            allowed_paths=["arena_orchestrator/cli.py", "scripts/hygiene_gate.py"],
            commands=["python3 scripts/hygiene_gate.py"],
        )
        payload = {**_v2_proposal(envelope, first), "cards": [first, second]}
        with self.assertRaises(ValidationError) as caught:
            self.store.validate_result(payload)
        self.assertIn("пересекаются", str(caught.exception))
        self.assertIn("зависимость", str(caught.exception))
        # Связь через depends_on снимает развязку: карточки готовятся не одновременно.
        second["depends_on"] = ["card-1"]
        self.assertTrue(self.store.validate_result(payload)["valid"])

    def test_allowed_paths_double_star_always_passes(self):
        payload = self._proposal(self._card(
            allowed_paths=["**"],
            commands=["python3 scripts/hygiene_gate.py --input tests/fixtures/any.json"],
            criteria=["Отчёт в docs/process/PLAN.md"],
        ))
        self.assertTrue(self._validate(payload)["applied"])


if __name__ == "__main__":
    unittest.main()
