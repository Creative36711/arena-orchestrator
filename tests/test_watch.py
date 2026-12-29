"""T2.2: watch — дежурная приёмка ответов из inbox с теми же правилами, что apply."""

from __future__ import annotations

import json
import os
import re
import signal
import time
import unittest
from unittest import mock

from arena_orchestrator import cli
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

    def test_rename_publication_moves_applied_and_rejected_without_removing_source_again(self):
        self.start()
        inbox, applied, rejected = self._dirs()
        valid = self._drop("executor.json", self.answer()).read_bytes()
        invalid = self._drop("broken.json", "not JSON").read_bytes()

        # Смоделировать Windows и на Linux: publish уже перенёс исходник через rename.
        windows_os = mock.Mock(wraps=os)
        windows_os.name, windows_os.path, windows_os.linesep = "nt", os.path, os.linesep

        def rename_publish(source, destination):
            os.rename(source, destination)
            return True

        with mock.patch.object(cli, "os", windows_os), mock.patch.object(cli, "publish", side_effect=rename_publish):
            messages = process_inbox_once(self.store, inbox)

        self.assertEqual(len(messages), 2)
        self.assertTrue(any("применён" in message for message in messages), messages)
        self.assertTrue(any("отклонён" in message for message in messages), messages)
        self.assertNotIn("ошибка обработки", " ".join(messages))
        self.assertEqual((applied / "executor.json").read_bytes(), valid)
        self.assertEqual((rejected / "broken.json").read_bytes(), invalid)
        self.assertFalse((inbox / "executor.json").exists())
        self.assertFalse((inbox / "broken.json").exists())
        self.assertTrue(json.loads((applied / "executor.result.json").read_text(encoding="utf-8-sig"))["applied"])
        self.assertTrue((rejected / "broken.error.txt").is_file())
        windows_os.remove.assert_not_called()

    @unittest.skipIf(os.name == "nt", "на Windows publish использует rename, а не hard link")
    def test_posix_move_publishes_hard_link_then_removes_source(self):
        source, destination = self.dir / "source.json", self.dir / "destination.json"
        source.write_bytes(b"answer")
        with mock.patch("os.link", wraps=os.link) as link, mock.patch("os.remove", wraps=os.remove) as remove:
            cli._move_without_overwrite(source, destination)
        link.assert_called_once_with(source, destination)
        remove.assert_called_once_with(source)
        self.assertFalse(source.exists())
        self.assertEqual(destination.read_bytes(), b"answer")

    def test_existing_applied_and_rejected_files_are_not_overwritten(self):
        self.start()
        inbox, applied, rejected = self._dirs()
        for directory in (applied, rejected):
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "answer.json").write_bytes(b"existing answer")

        valid = self._drop("answer.json", self.answer()).read_bytes()
        messages = process_inbox_once(self.store, inbox)
        self.assertIn("применён", messages[0])
        self.assertEqual((applied / "answer.json").read_bytes(), b"existing answer")
        self.assertEqual((applied / "answer-2.json").read_bytes(), valid)
        self.assertFalse((inbox / "answer.json").exists())

        invalid = self._drop("answer.json", "not JSON").read_bytes()
        messages = process_inbox_once(self.store, inbox)
        self.assertIn("отклонён", messages[0])
        self.assertEqual((rejected / "answer.json").read_bytes(), b"existing answer")
        self.assertEqual((rejected / "answer-2.json").read_bytes(), invalid)
        self.assertFalse((inbox / "answer.json").exists())

    def test_destination_appearing_during_publication_is_not_overwritten(self):
        source, destination = self.dir / "source.json", self.dir / "destination.json"
        source.write_bytes(b"our answer")
        original_publish = cli.publish

        def foreign_first(source, destination):
            destination.write_bytes(b"foreign answer")
            return original_publish(source, destination)

        with mock.patch.object(cli, "publish", side_effect=foreign_first):
            with self.assertRaises(FileExistsError):
                cli._move_without_overwrite(source, destination)
        self.assertEqual(source.read_bytes(), b"our answer")
        self.assertEqual(destination.read_bytes(), b"foreign answer")

    def test_no_hard_links_never_falls_back_to_overwriting_replace(self):
        for occupied in (False, True):
            with self.subTest(occupied=occupied):
                source = self.dir / f"source-{occupied}.json"
                destination = self.dir / f"destination-{occupied}.json"
                source.write_bytes(b"our answer")
                if occupied:
                    destination.write_bytes(b"foreign answer")
                with mock.patch.object(cli, "publish", return_value=False):
                    with self.assertRaisesRegex(OSError, "жёстких ссылок"):
                        cli._move_without_overwrite(source, destination)
                self.assertEqual(source.read_bytes(), b"our answer")
                if occupied:
                    self.assertEqual(destination.read_bytes(), b"foreign answer")
                else:
                    self.assertFalse(destination.exists())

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
