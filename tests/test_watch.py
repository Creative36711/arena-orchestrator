"""T2.2: watch — дежурная приёмка ответов из inbox с теми же правилами, что apply."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from arena_orchestrator import cli
from arena_orchestrator.cli import process_inbox_once, watch_loop
from support import ROOT, StoreTestCase, run_cli


# Windows не доставляет SIGTERM из Popen.send_signal: он вызывает TerminateProcess.
# Для проверки обработчика передаём команду по stdin и поднимаем сигнал в самом процессе.
_WINDOWS_TERM_LAUNCHER = r"""
import os, signal, sys, threading
from arena_orchestrator.cli import main

def terminate_when_requested():
    if os.read(0, 1):
        signal.raise_signal(signal.SIGTERM)

threading.Thread(target=terminate_when_requested, daemon=True).start()
raise SystemExit(main(sys.argv[1:]))
"""

# CTRL_C_EVENT нельзя адресовать одной группе. Отдельный отправитель присоединяется
# к новой консоли watch и проверяет её состав, прежде чем послать Ctrl+C/Ctrl+Break.
_WINDOWS_CONSOLE_SENDER = r"""
import ctypes, os, sys, time
from ctypes import wintypes

kernel = ctypes.WinDLL("kernel32", use_last_error=True)
target, event = int(sys.argv[1]), int(sys.argv[2])
kernel.FreeConsole()
if not kernel.AttachConsole(target):
    raise OSError(ctypes.get_last_error(), "AttachConsole failed")
ignore = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)(lambda event: True)
if not kernel.SetConsoleCtrlHandler(ignore, True):
    raise OSError(ctypes.get_last_error(), "SetConsoleCtrlHandler failed")
ids = (wintypes.DWORD * 16)()
count = kernel.GetConsoleProcessList(ids, len(ids))
if count != 2 or set(ids[:count]) != {target, os.getpid()}:
    raise RuntimeError("Refusing to signal a non-isolated console")
if not kernel.GenerateConsoleCtrlEvent(event, 0):
    raise OSError(ctypes.get_last_error(), "GenerateConsoleCtrlEvent failed")
time.sleep(0.2)
"""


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

    def test_invalid_answer_gets_machine_reason_correction_and_corrected_event(self):
        self.start()
        inbox, applied, rejected = self._dirs()
        valid = self.answer()
        step_id = valid["step_id"]
        self._drop("executor.json", {**valid, "unexpected_field": 1})
        messages = process_inbox_once(self.store, inbox)
        self.assertIn("отклонён", messages[0])
        self.assertIn("исправляющий промпт", messages[0])
        self.assertTrue((rejected / "executor.json").is_file())
        reason = json.loads((rejected / "executor.error.json").read_text(encoding="utf-8-sig"))
        self.assertIn("неизвестные поля: unexpected_field", reason["reason"])
        self.assertEqual(reason["expected_filename"], f"answer-{step_id}.json")
        self.assertEqual(reason["expected_type"], "executor_result")
        self.assertIn("summary", reason["allowed_fields"])
        self.assertFalse(reason["attempt_consumed"])
        correction = self.dir / "outbox" / f"correction-{step_id}-1.txt"
        self.assertTrue(correction.is_file(), correction)
        self.assertIn("Correction 1 of 3", correction.read_text(encoding="utf-8-sig"))
        kinds = [event["event_type"] for event in self.store.history("proj-a")]
        self.assertIn("invalid_answer_detected", kinds)
        self.assertIn("correction_issued", kinds)
        self.assertEqual(self.answer()["step_id"], step_id)  # шаг и попытка не потрачены
        self._drop("executor.json", valid)
        process_inbox_once(self.store, inbox)
        self.assertTrue((applied / "executor.json").is_file())
        kinds = [event["event_type"] for event in self.store.history("proj-a")]
        self.assertEqual(kinds.count("invalid_answer_corrected"), 1)

    def test_third_invalid_answer_pauses_mission(self):
        self.start()
        inbox, _, rejected = self._dirs()
        valid = self.answer()
        step_id = valid["step_id"]
        for _ in range(3):
            self._drop("executor.json", {**valid, "unexpected_field": 1})
            process_inbox_once(self.store, inbox)
        self.assertTrue({"executor.json", "executor-2.json", "executor-3.json"}
                        <= {path.name for path in rejected.iterdir()})
        for number in (1, 2, 3):
            self.assertTrue((self.dir / "outbox" / f"correction-{step_id}-{number}.txt").is_file())
        issued = sorted((event for event in self.store.history("proj-a")
                         if event["event_type"] == "correction_issued"), key=lambda event: event["id"])
        self.assertEqual(len(issued), 3)
        self.assertTrue(issued[-1]["details"]["paused_after_correction"])
        self.assertEqual(issued[-1]["details"]["escalation"], "owner")
        self.assertTrue(self.store.status("proj-a")["mission"]["paused"])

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

    def _assert_watch_stops(self, how):
        self.start()
        inbox, applied, _ = self._dirs()
        arguments = ["--db", str(self.db), "watch", "--interval", "0.1"]
        if os.name == "nt" and how == "term":
            command = [sys.executable, "-c", _WINDOWS_TERM_LAUNCHER, *arguments]
        else:
            command = [sys.executable, "-m", "arena_orchestrator", *arguments]
        options = {}
        if os.name == "nt" and how in ("int", "break"):
            # Своя скрытая консоль не позволяет Ctrl+C попасть в тестовый раннер.
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = subprocess.SW_HIDE
            options.update(creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=startup)
        process = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, **options)
        collected = False
        try:
            deadline = time.monotonic() + 20
            while not inbox.is_dir() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(inbox.is_dir(), f"watch не создал inbox; код {process.poll()}")
            self._drop("executor.json", self.answer())
            deadline = time.monotonic() + 20
            moved = applied / "executor.json"
            while not moved.is_file() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(moved.is_file(), f"watch не перенёс ответ; код {process.poll()}")
            self.assertIsNone(process.poll(), "watch завершился до сигнала")

            if os.name == "nt" and how in ("int", "break"):
                event = 0 if how == "int" else 1  # CTRL_C_EVENT / CTRL_BREAK_EVENT
                sender = subprocess.run([sys.executable, "-c", _WINDOWS_CONSOLE_SENDER, str(process.pid), str(event)],
                                        cwd=ROOT, capture_output=True, timeout=10)
                self.assertEqual(sender.returncode, 0, sender.stderr.decode("utf-8", errors="replace"))
            elif os.name == "nt":
                process.stdin.write(b"x")
                process.stdin.flush()
            else:
                process.send_signal(signal.SIGINT if how == "int" else signal.SIGTERM)

            stdout, stderr = process.communicate(timeout=15)
            collected = True
            stdout = stdout.decode("utf-8").replace("\r\n", "\n")
            stderr = stderr.decode("utf-8").replace("\r\n", "\n")
            self.assertEqual(process.returncode, 0, stderr)
            self.assertIn("Watch остановлен (Ctrl+C).", stdout)
            self.assertNotIn("Traceback", stderr)
            result = json.loads((applied / "executor.result.json").read_text(encoding="utf-8-sig"))
            self.assertTrue(result["applied"])
        finally:
            if process.poll() is None:
                process.kill()
            if not collected:
                process.communicate(timeout=10)

    def test_watch_loop_applies_and_ctrl_c_stops_it(self):
        self._assert_watch_stops("int")

    def test_watch_loop_applies_and_sigterm_stops_it(self):
        self._assert_watch_stops("term")

    @unittest.skipUnless(os.name == "nt", "CTRL_BREAK_EVENT доступен только в Windows")
    def test_watch_loop_stops_on_windows_ctrl_break(self):
        self._assert_watch_stops("break")

    def test_watch_restores_previous_signal_handlers(self):
        signals = [signal.SIGTERM]
        if hasattr(signal, "SIGBREAK"):
            signals.append(signal.SIGBREAK)
        previous = {number: signal.getsignal(number) for number in signals}
        if any(handler is None for handler in previous.values()):
            self.skipTest("исходный обработчик установлен вне Python")

        def before_watch(signum, frame):
            pass

        try:
            for number in signals:
                signal.signal(number, before_watch)

            def paused():
                for number in signals:
                    self.assertIs(signal.getsignal(number), signal.default_int_handler)
                return True

            with mock.patch.object(self.store, "has_paused_mission", side_effect=paused):
                self.assertIn("приостановлен", watch_loop(self.store, self.db, 0.05))
            for number in signals:
                self.assertIs(signal.getsignal(number), before_watch)

            with mock.patch.object(self.store, "has_paused_mission", side_effect=KeyboardInterrupt):
                self.assertEqual(watch_loop(self.store, self.db, 0.05), "Watch остановлен (Ctrl+C).")
            for number in signals:
                self.assertIs(signal.getsignal(number), before_watch)

            with mock.patch.object(self.store, "has_paused_mission", side_effect=RuntimeError("ошибка")):
                with self.assertRaisesRegex(RuntimeError, "ошибка"):
                    watch_loop(self.store, self.db, 0.05)
            for number in signals:
                self.assertIs(signal.getsignal(number), before_watch)
        finally:
            for number, handler in previous.items():
                signal.signal(number, handler)

    def test_watch_in_worker_thread_does_not_try_to_install_signal_handlers(self):
        store = mock.Mock()
        store.has_paused_mission.return_value = True
        results, errors = [], []

        def run():
            try:
                results.append(watch_loop(store, self.db, 0.05))
            except BaseException as exc:
                errors.append(exc)

        before = signal.getsignal(signal.SIGTERM)
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 1)
        self.assertIn("приостановлен", results[0])
        self.assertIs(signal.getsignal(signal.SIGTERM), before)


if __name__ == "__main__":
    unittest.main()
