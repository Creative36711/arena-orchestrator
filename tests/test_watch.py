"""T2.2: watch — дежурная приёмка ответов из inbox с теми же правилами, что apply."""

from __future__ import annotations

import json
import re
import signal
import time
import unittest

from arena_orchestrator.cli import process_inbox_once, watch_loop
from support import StoreTestCase, finish, run_cli, start_cli


class TestWatch(StoreTestCase):
    def _dirs(self):
        base = self.db.absolute().parent
        return base / "inbox", base / "applied", base / "rejected"

    def _drop(self, name, payload):
        inbox, _, _ = self._dirs()
        inbox.mkdir(parents=True, exist_ok=True)
        path = inbox / name
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=2)
        path.write_text(text, encoding="utf-8")
        return path

    def _applied_answers(self):
        return sum(1 for event in self.store.history("proj-a") if event["answer"] is not None)

    def test_valid_answer_for_current_step_is_applied(self):
        self.start()  # открыт шаг Executor
        inbox, applied, _ = self._dirs()
        self.assertEqual(process_inbox_once(self.store, inbox), [])  # папки ещё нет — спокойно ждём
        self._drop("executor.json", self.answer())
        messages = process_inbox_once(self.store, inbox)
        self.assertEqual(len(messages), 1)
        self.assertIn("применён", messages[0])
        self.assertEqual(self.answer()["type"], "auditor_result")  # сделан ровно следующий шаг
        self.assertFalse((inbox / "executor.json").exists())
        self.assertTrue((applied / "executor.json").is_file())
        result = json.loads((applied / "executor.result.json").read_text(encoding="utf-8-sig"))
        self.assertTrue(result["applied"])

    def test_answer_for_foreign_step_is_rejected_with_reason(self):
        self.start()
        inbox, applied, rejected = self._dirs()
        foreign = {**self.answer(), "step_id": "step-unknown-1"}
        self._drop("foreign.json", foreign)
        process_inbox_once(self.store, inbox)
        self.assertEqual(self.answer()["type"], "executor_result")  # шаг не продвинулся
        self.assertFalse((applied / "foreign.json").exists())
        self.assertTrue((rejected / "foreign.json").is_file())
        error = (rejected / "foreign.error.txt").read_text(encoding="utf-8-sig")
        self.assertIn("такого шага в этой базе нет", error)

    def test_broken_json_rejected_with_line_and_column(self):
        self.start()
        inbox, _, rejected = self._dirs()
        self._drop("broken.json", '{\n  "summary": "незакрытая строка\n}\n')
        process_inbox_once(self.store, inbox)
        self.assertEqual(self.answer()["type"], "executor_result")
        error = (rejected / "broken.error.txt").read_text(encoding="utf-8-sig")
        self.assertRegex(error, r"строка 2, столбец \d+")
        self.assertIn("незакрытая строка", error)
        self.assertIn("^", error)

    def test_repeat_is_duplicate_and_stale_answer_is_rejected(self):
        self.start()
        inbox, applied, rejected = self._dirs()
        answer = self.answer()
        self._drop("executor.json", answer)
        process_inbox_once(self.store, inbox)
        self.assertEqual(self._applied_answers(), 2)  # предложение + исполнитель
        # Тот же ответ снова: duplicate, второй раз не применяется.
        self._drop("executor.json", answer)
        messages = process_inbox_once(self.store, inbox)
        self.assertIn("duplicate", messages[0])
        self.assertEqual(self._applied_answers(), 2)
        results = list(applied.glob("*.result.json"))
        self.assertEqual(len(results), 2)
        self.assertTrue(any(json.loads(path.read_text(encoding="utf-8-sig"))["duplicate"] for path in results))
        # Другой ответ на уже закрытый шаг — устарел и уходит в rejected.
        self._drop("executor.json", {**answer, "summary": "Другая работа"})
        process_inbox_once(self.store, inbox)
        self.assertEqual(self._applied_answers(), 2)
        self.assertIn("устарел", (rejected / "executor.error.txt").read_text(encoding="utf-8-sig"))

    def test_paused_mission_is_not_accepted_and_watch_stops(self):
        self.start()
        inbox, applied, rejected = self._dirs()
        dropped = self._drop("executor.json", self.answer())
        self.store.pause("proj-a")
        self.assertEqual(process_inbox_once(self.store, inbox), [])
        message = watch_loop(self.store, self.db, 0.05)
        self.assertIn("приостановлен", message)
        self.assertTrue(dropped.is_file())  # остался в inbox до resume и нового запуска
        self.assertEqual(list(applied.glob("executor*")), [])
        self.assertEqual(list(rejected.glob("executor*")), [])
        self.assertEqual(self._applied_answers(), 1)  # только предложение из start(): в паузе не применён

    def test_bad_interval_is_refused(self):
        result = run_cli(self.db, "watch", "--interval", "0")
        self.assertEqual(result.returncode, 2)
        self.assertIn("interval", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_watch_loop_applies_and_ctrl_c_stops_it(self):
        self.start()
        inbox, applied, _ = self._dirs()
        process = start_cli(self.db, "watch", "--interval", "0.1")
        try:
            deadline = time.monotonic() + 10
            while not inbox.is_dir() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(inbox.is_dir(), "watch не создал папку inbox")
            self._drop("executor.json", self.answer())
            while not list(applied.glob("*.result.json")) and process.poll() is None \
                    and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(list(applied.glob("*.result.json")), "watch не применил ответ из inbox")
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
        result = finish(process)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Watch остановлен (Ctrl+C)", result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        applied_result = json.loads(list(applied.glob("*.result.json"))[0].read_text(encoding="utf-8-sig"))
        self.assertTrue(applied_result["applied"])


if __name__ == "__main__":
    unittest.main()
