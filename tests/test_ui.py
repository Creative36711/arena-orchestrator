"""Локальный браузерный интерфейс: просмотр и действия миссии через Store."""

from __future__ import annotations

import hashlib
import html
import http.client
import json
import sqlite3
import socket
import subprocess
import sys
import threading
import unittest
from unittest import mock
from urllib.parse import urlencode

from arena_orchestrator import ui
from arena_orchestrator.errors import ConcurrencyError, UnconfirmedWriteError, ValidationError
from arena_orchestrator.ui import (DEFAULT_HOST, build_parser, build_server,
                                  host_from_header, is_loopback_host,
                                  normalize_answer_text, require_loopback_host)
from support import BASE, LEGACY_SQL, REPO, ROOT, StoreTestCase, dump, fill, run_cli


class UiTestCase(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.server = build_server(self.db, host=DEFAULT_HOST, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=10)

    def get(self, path, method="GET"):
        host, port = self.server.server_address
        conn = http.client.HTTPConnection(host, port, timeout=10)
        try:
            conn.request(method, path)
            response = conn.getresponse()
            body = response.read().decode("utf-8")
            return response.status, body, dict(response.getheaders())
        finally:
            conn.close()

    def get_ok(self, path):
        status, body, _headers = self.get(path)
        self.assertEqual(status, 200, body)
        self.assertNotIn("Traceback", body)
        return body

    def post(self, path, data, *, token=True):
        fields = dict(data)
        if token:
            fields.setdefault("ui_token", self.server.ui_token)
        host, port = self.server.server_address
        conn = http.client.HTTPConnection(host, port, timeout=10)
        try:
            conn.request("POST", path, body=urlencode(fields),  # форма браузера — urlencoded
                         headers={"Content-Type": "application/x-www-form-urlencoded"})
            response = conn.getresponse()
            body = response.read().decode("utf-8")
            return response.status, body, dict(response.getheaders())
        finally:
            conn.close()

    def post_ok(self, path, data):
        status, body, _headers = self.post(path, data)
        self.assertEqual(status, 200, body)
        self.assertNotIn("Traceback", body)
        return body

    def executor_answer(self, **changes):
        """Ответ Executor на текущий открытый шаг — как его заполнил бы агент из промпта."""
        return fill(self.store.next_prompt("proj-a"), **changes)

    def prompt_from_ui(self, project="proj-a", step=None):
        path = f"/prompt?project={project}" + (f"&step={step}" if step else "")
        body = self.get_ok(path)
        start = body.index('<textarea id="prompt-text"')
        start = body.index(">", start) + 1
        return html.unescape(body[start:body.index("</textarea>", start)])

    def answer_prompt_via_ui(self, prompt_text, *, fenced=True, **changes):
        """Обычный проход владельца: проверить черновик, посмотреть его, отдельно нажать Apply."""
        answer = fill(prompt_text, **changes)
        raw = ("```json\n" + json.dumps(answer, ensure_ascii=False) + "\n```") if fenced \
            else json.dumps(answer, ensure_ascii=False)
        status, body, _ = self.post("/answer/preview", {"project": answer["project_id"], "answer": raw})
        self.assertEqual(status, 200, body)
        self.assertIn("Применить ответ (Apply)", body)
        return self.post_ok("/answer/apply",
                            {"project": answer["project_id"], "answer": normalize_answer_text(raw)})

    def cli_json(self, *args):
        result = run_cli(self.db, *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)


class TestProjectAndMissionViews(UiTestCase):
    def test_starts_on_loopback_and_shows_existing_project_and_mission(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.start()  # проект proj-a, миссия mission-a, предложение Reviewer уже принято
        status = self.store.status("proj-a")
        body = self.get_ok("/?project=proj-a")
        self.assertIn("Проект", body)
        self.assertIn("proj-a", body)
        # Текущий этап, открытый шаг и следующее действие даёт Store.status, а не UI.
        self.assertIn("Исполнение", body)
        self.assertIn("awaiting_executor", body)
        self.assertIn(status["mission"]["step_id"], body)
        self.assertIn(status["next_action"], body)
        self.assertIn("Карточки миссии", body)
        self.assertIn("card-1", body)
        self.assertIn("href=\"/history?project=proj-a\"", body)
        step_id = status["mission"]["step_id"]
        self.assertIn(f"/prompt?project=proj-a&amp;step={step_id}", body)
        self.assertIn(f"/answer?project=proj-a&amp;step={step_id}", body)
        self.assertIn("Приостановить миссию (pause)", body)
        self.assertIn("Остановить миссию (stop)", body)

    def test_no_projects_and_no_mission_are_explained_in_russian(self):
        body = self.get_ok("/")
        self.assertIn("Проектов пока нет", body)
        self.assertIn("project-create", body)
        self.store.create_project("Проект", f"{REPO}-proj-a", "proj-a")
        body = self.get_ok("/?project=proj-a")
        self.assertIn("Миссий у этого проекта ещё не было", body)

    def test_unknown_project_and_bad_limit_are_russian_refusals(self):
        self.start()
        status, body, _ = self.get("/?project=no-such-project")
        self.assertEqual(status, 400)
        self.assertIn("не найден", body)
        self.assertNotIn("Traceback", body)
        for path in ("/history?project=proj-a&limit=abc", "/history?project=proj-a&limit=0"):
            status, body, _ = self.get(path)
            self.assertEqual(status, 400, path)
            self.assertIn("limit", body)
            self.assertNotIn("Traceback", body)
        status, body, _ = self.get("/history")
        self.assertEqual(status, 400)
        self.assertIn("Укажите проект", body)

    def test_unknown_page_is_404_in_russian(self):
        status, body, _ = self.get("/nope")
        self.assertEqual(status, 404)
        self.assertIn("Страница не найдена", body)


class TestHistoryViews(UiTestCase):
    def test_project_history_and_one_step_history(self):
        self.start()
        body = self.get_ok("/history?project=proj-a")
        self.assertIn("История проекта", body)
        self.assertIn("mission_started", body)
        self.assertIn("mission_proposal_applied", body)
        self.assertIn("Добавить приветствие", body)
        step_id = self.store.status("proj-a")["mission"]["step_id"]
        body = self.get_ok(f"/history?project=proj-a&step={step_id}")
        self.assertIn(step_id, body)
        self.assertIn("Исполнение", body)
        self.assertIn("awaiting_executor", body)
        self.assertIn("card-1", body)

    def test_unknown_step_is_russian_refusal(self):
        self.start()
        status, body, _ = self.get("/history?project=proj-a&step=no-such-step")
        self.assertEqual(status, 400)
        self.assertIn("в этом проекте нет", body)


class TestSafetyAndReadOnly(UiTestCase):
    def test_untrusted_text_is_escaped_and_repo_is_not_a_link(self):
        evil = "<script>alert(1)</script>"
        self.store.create_project(evil, "javascript:alert(2)", "proj-evil")
        self.store.new_mission("proj-evil", f"Цель {evil}", BASE, "mission-evil")
        for path in ("/?project=proj-evil", "/history?project=proj-evil"):
            body = self.get_ok(path)
            self.assertNotIn("<script", body.lower())
            self.assertIn("&lt;script&gt;", body)
            self.assertNotIn('href="javascript:', body)
            self.assertNotIn("href='javascript:", body)

    def test_views_do_not_change_db_and_unknown_writes_are_refused(self):
        self.start()
        before = dump(self.db)
        self.get_ok("/?project=proj-a")
        self.get_ok("/history?project=proj-a")
        self.get_ok("/prompt?project=proj-a")
        self.get_ok("/answer?project=proj-a")
        for method in ("POST", "PUT", "DELETE"):
            status, body, headers = self.get("/?project=proj-a", method=method)
            self.assertEqual(status, 405, method)
            self.assertIn("Такой команды у интерфейса нет", body)
            self.assertIn("GET", headers.get("Allow", ""))
        self.assertEqual(dump(self.db), before)

    def test_post_without_token_is_refused_and_changes_nothing(self):
        self.start()
        before = dump(self.db)
        for data in ({"project": "proj-a"}, {"project": "proj-a", "ui_token": "wrong"}):
            status, body, _ = self.post("/mission/pause", data, token=False)
            self.assertEqual(status, 403)
            self.assertIn("ничего не изменено", body)
        self.assertEqual(dump(self.db), before)

    def test_security_headers(self):
        self.start()
        _status, _body, headers = self.get("/?project=proj-a")
        csp = headers.get("Content-Security-Policy", "")
        self.assertIn("default-src 'none'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")

    def test_frame_ancestors_present_on_error_pages(self):
        # frame-ancestors 'none' должен быть и на страницах ошибок, не только на успехе.
        self.start()
        cases = []
        cases.append(self.get("/no-such-page"))                      # 404
        cases.append(self.get("/history?project=proj-a&limit=abc"))   # 400 validation
        cases.append(self.get("/?project=proj-a", method="POST"))    # 405
        cases.append(self.post("/mission/pause", {"project": "proj-a"}, token=False))  # 403
        for status, _body, headers in cases:
            self.assertIn(status, (400, 403, 404, 405), status)
            self.assertIn("frame-ancestors 'none'",
                          headers.get("Content-Security-Policy", ""), status)


class TestNormalizeAnswer(unittest.TestCase):
    def normalized(self, text):
        return json.loads(normalize_answer_text(text))

    def test_raw_json_and_one_json_fence_are_accepted(self):
        answer = {"type": "executor_result", "summary": "``` внутри строки — это данные, не fence"}
        self.assertEqual(self.normalized(json.dumps(answer, ensure_ascii=False)), answer)
        fenced = " \n\n```json\n" + json.dumps(answer, ensure_ascii=False) + "\n```\n "
        self.assertEqual(self.normalized(fenced), answer)
        self.assertEqual(self.normalized("```\n{\"a\": 1}\n```"), {"a": 1})
        self.assertEqual(self.normalized("```JSON\n{\"a\": 1}\n```"), {"a": 1})

    def test_anything_around_or_besides_one_fence_is_refused_without_repair(self):
        refused = [
            "Вот ответ:\n```json\n{\"a\": 1}\n```",
            "```json\n{\"a\": 1}\n```\nготово",
            "```json\n{\"a\": 1}\n```\n```json\n{\"b\": 2}\n```",
            "```xml\n{\"a\": 1}\n```",
            "```json\n{\"a\": 1}\n",
            "```json\n\n```",
            "",
            "   ",
            "[1, 2]",
            "{\"a\": 1,}",  # висячая запятая — не чиним, как и раньше CLI
        ]
        for text in refused:
            with self.subTest(text=text[:30]):
                with self.assertRaises(ValidationError):
                    normalize_answer_text(text)


class TestPromptPage(UiTestCase):
    def test_prompt_for_current_and_explicit_open_step(self):
        self.start()
        step_id = self.store.status("proj-a")["mission"]["step_id"]
        for path in ("/prompt?project=proj-a", f"/prompt?project=proj-a&step={step_id}"):
            body = self.get_ok(path)
            self.assertIn(step_id, body)
            self.assertIn('id="prompt-text"', body)
            self.assertIn("Скопировать промпт", body)
            self.assertIn("card-1", body)

    def test_prompt_rejects_both_step_and_card_and_closed_step(self):
        self.start()
        status, body, _ = self.get("/prompt?project=proj-a&step=step-1-x&card=card-1")
        self.assertEqual(status, 400)
        self.assertIn("только шаг или только карточку", body)
        self.store.create_project("Второй", f"{REPO}-proj-b", "proj-b")
        self.store.new_mission("proj-b", "Цель", BASE, "mission-b")
        old_step = self.store.status("proj-b")["mission"]["step_id"]
        self.apply("proj-b")  # предложение принято, old_step закрыт
        status, body, _ = self.get(f"/prompt?project=proj-b&step={old_step}")
        self.assertEqual(status, 409)
        self.assertIn("уже закрыт", body)

    def test_prompt_while_paused_points_to_resume(self):
        self.start()
        self.store.pause("proj-a")
        status, body, _ = self.get("/prompt?project=proj-a")
        self.assertEqual(status, 409)
        self.assertIn("приостановлен", body)
        self.assertIn("resume", body)


class TestAnswerSubmission(UiTestCase):
    def apply_via_ui(self, answer):
        return self.post_ok("/answer/apply",
                            {"project": "proj-a", "answer": json.dumps(answer, ensure_ascii=False)})

    def test_preview_shows_raw_and_normalized_and_applies_nothing(self):
        self.start()
        answer = self.executor_answer()
        raw = "```json\n" + json.dumps(answer, ensure_ascii=False) + "\n```"
        before = dump(self.db)
        status, body, _ = self.post("/answer/preview",
                                    {"project": "proj-a", "expected_step": answer["step_id"], "answer": raw})
        self.assertEqual(status, 200, body)
        self.assertIn("Сырой черновик — как вставлено", body)
        self.assertIn("```json", body)
        self.assertIn("Нормализованный черновик", body)
        self.assertIn("&quot;type&quot;: &quot;executor_result&quot;", body)  # в HTML кавычки экранированы
        self.assertIn("В базу и в историю он не попадает", body)
        self.assertIn("Применить ответ (Apply)", body)
        self.assertEqual(dump(self.db), before)
        self.assertEqual(self.store.status("proj-a")["mission"]["stage"], "awaiting_executor")

    def test_apply_shows_resulting_stage_and_next_action(self):
        self.start()
        answer = self.executor_answer()
        raw_fenced = "```json\n" + json.dumps(answer, ensure_ascii=False) + "\n```"
        body = self.post_ok("/answer/apply", {"project": "proj-a", "answer": normalize_answer_text(raw_fenced)})
        self.assertIn("Ответ принят", body)
        status = self.store.status("proj-a")
        self.assertEqual(status["mission"]["stage"], "awaiting_auditor")
        self.assertIn(status["next_action"], body)
        self.assertIn("awaiting_auditor", body)

    def test_duplicate_and_stale_answers(self):
        self.start()
        prompt = self.store.next_prompt("proj-a")
        answer = fill(prompt)
        stale = fill(prompt, summary="Другой ответ на тот же шаг")
        self.apply_via_ui(answer)
        before = dump(self.db)
        body = self.apply_via_ui(answer)
        self.assertIn("дубликат", body)
        self.assertIn("Нового перехода нет", body)
        self.assertEqual(dump(self.db), before)
        status, body, _ = self.post("/answer/apply",
                                    {"project": "proj-a", "answer": json.dumps(stale, ensure_ascii=False)})
        self.assertEqual(status, 409)
        self.assertIn("Ответ устарел", body)
        self.assertEqual(dump(self.db), before)

    def test_apply_while_paused_is_refused_then_same_answer_works_after_resume(self):
        self.start()
        answer = self.executor_answer()
        self.store.pause("proj-a")
        before = dump(self.db)
        status, body, _ = self.post("/answer/apply",
                                    {"project": "proj-a", "answer": json.dumps(answer, ensure_ascii=False)})
        self.assertEqual(status, 409)
        self.assertIn("приостановлен", body)
        self.assertEqual(dump(self.db), before)
        self.post_ok("/mission/resume", {"project": "proj-a"})
        self.apply_via_ui(answer)
        self.assertEqual(self.store.status("proj-a")["mission"]["stage"], "awaiting_auditor")

    def test_preview_refusals_keep_raw_draft_and_offer_no_apply(self):
        self.start()
        marker = "ОСОБАЯМЕТКА"
        cases = [
            f"Вот ответ {marker}:\n```json\n{{\"a\": 1}}\n```",
            f"```json\n{{\"a\": 1}}\n```\n{marker}",
            f"```json\n{{\"a\": 1}}\n```\n```json\n{{\"b\": 2}}\n```",
            f"{{\"summary\": \"{marker}\",}}",
            "   ",
        ]
        before = dump(self.db)
        for raw in cases:
            with self.subTest(raw=raw[:25]):
                status, body, _ = self.post("/answer/preview", {"project": "proj-a", "answer": raw})
                self.assertEqual(status, 400, body)
                self.assertNotIn("Применить ответ (Apply)", body)
                self.assertIn("Черновик не готов к Apply", body)
                if marker in raw:
                    self.assertIn(marker, body)  # сырой черновик вернулся в форму, переклеивать не нужно
        self.assertEqual(dump(self.db), before)

    def test_expected_step_mismatch_blocks_preview_before_apply(self):
        self.start()
        answer = self.executor_answer()
        before = dump(self.db)
        status, body, _ = self.post("/answer/preview",
                                    {"project": "proj-a", "expected_step": "step-999-never",
                                     "answer": json.dumps(answer, ensure_ascii=False)})
        self.assertEqual(status, 400)
        self.assertIn("не совпадает с ожидаемым шагом", body)
        self.assertNotIn("Применить ответ (Apply)", body)
        self.assertEqual(dump(self.db), before)

    def test_answer_text_is_escaped_in_preview(self):
        self.start()
        answer = self.executor_answer(summary="<script>alert(1)</script>")
        status, body, _ = self.post("/answer/preview",
                                    {"project": "proj-a", "answer": json.dumps(answer, ensure_ascii=False)})
        self.assertEqual(status, 200, body)
        self.assertNotIn("<script>alert(1)</script>", body)
        self.assertIn("&lt;script&gt;", body)


class TestMissionActions(UiTestCase):
    def test_pause_resume_keep_same_open_step_and_record_history(self):
        self.start()
        step_id = self.store.status("proj-a")["mission"]["step_id"]
        body = self.post_ok("/mission/pause", {"project": "proj-a"})
        self.assertIn("Миссия приостановлена", body)
        status = self.store.status("proj-a")
        self.assertTrue(status["mission"]["paused"])
        self.assertEqual(status["mission"]["step_id"], step_id)
        status_code, body, _ = self.post("/mission/pause", {"project": "proj-a"})
        self.assertEqual(status_code, 409)
        self.assertIn("уже приостановлена", body)
        body = self.post_ok("/mission/resume", {"project": "proj-a"})
        self.assertIn("Миссия продолжена", body)
        status = self.store.status("proj-a")
        self.assertFalse(status["mission"]["paused"])
        self.assertEqual(status["mission"]["step_id"], step_id)
        events = {event["event_type"] for event in self.store.history("proj-a", 50)}
        self.assertTrue({"paused", "resumed"} <= events)

    def test_stop_needs_reason_and_confirmation_then_cancels_open_step(self):
        self.start()
        step_id = self.store.status("proj-a")["mission"]["step_id"]
        before = dump(self.db)
        status, body, _ = self.post("/mission/stop", {"project": "proj-a", "reason": "Причина"})
        self.assertEqual(status, 400)
        self.assertIn("подтвердить флажком", body)
        status, body, _ = self.post("/mission/stop",
                                    {"project": "proj-a", "reason": "  ", "confirm": "on"})
        self.assertEqual(status, 400)
        self.assertEqual(dump(self.db), before)
        body = self.post_ok("/mission/stop",
                            {"project": "proj-a", "reason": "Остановлено владельцем для проверки UI",
                             "confirm": "on"})
        self.assertIn("Миссия остановлена", body)
        status = self.store.status("proj-a")
        self.assertEqual(status["mission"]["status"], "stopped")
        self.assertEqual(self.store.step_history("proj-a", step_id)["status"], "cancelled")
        history_text = json.dumps(self.store.history("proj-a", 50), ensure_ascii=False)
        self.assertIn("stopped_by_owner", history_text)
        self.assertIn("Остановлено владельцем для проверки UI", history_text)
        status_code, body, _ = self.post("/mission/pause", {"project": "proj-a"})
        self.assertEqual(status_code, 409)

    def test_busy_and_unknown_outcome_give_safe_guidance(self):
        self.start()
        with mock.patch.object(self.server.ui_store, "pause",
                               side_effect=ConcurrencyError(
                                   "База занята другой операцией. Состояние не изменено, команду можно повторить.")):
            status, body, _ = self.post("/mission/pause", {"project": "proj-a"})
        self.assertEqual(status, 503)
        self.assertIn("База сейчас занята", body)
        self.assertIn("Не повторяйте действие вслепую", body)
        answer = self.executor_answer()
        with mock.patch.object(self.server.ui_store, "apply_result",
                               side_effect=UnconfirmedWriteError("SQLite не подтвердила запись.")):
            status, body, _ = self.post("/answer/apply",
                                        {"project": "proj-a", "answer": json.dumps(answer, ensure_ascii=False)})
        self.assertEqual(status, 500)
        self.assertIn("Результат неизвестен", body)
        self.assertIn("Не повторяйте действие вслепую", body)
        self.assertNotIn("Traceback", body)


class TestUiCliSequentialContract(UiTestCase):
    """UI и CLI — одна база и одни операции Store: проход, промпт и отказы совпадают."""

    def cli_mission(self):
        self.assertEqual(run_cli(self.db, "init").returncode, 0)  # база уже создана в setUp: init идемпотентен-чтением
        created = run_cli(self.db, "project-create", "--name", "Проект", "--repo", REPO, "--id", "proj-a")
        self.assertEqual(created.returncode, 0, created.stderr)
        started = run_cli(self.db, "new-mission", "--project", "proj-a", "--goal", "Добавить приветствие",
                          "--base-sha", BASE, "--id", "mission-a")
        self.assertEqual(started.returncode, 0, started.stderr)

    def test_ui_prompt_matches_cli_prompt_for_same_open_step(self):
        self.cli_mission()
        cli = run_cli(self.db, "prompt", "--project", "proj-a")
        self.assertEqual(cli.returncode, 0, cli.stderr)
        self.assertEqual(self.prompt_from_ui().rstrip("\n"), cli.stdout.rstrip("\n"))

    def test_full_sequential_mission_through_ui_and_cli_agree(self):
        self.cli_mission()
        # Reviewer: предложение -> задачи; затем пауза не меняет открытый шаг исполнителя.
        self.answer_prompt_via_ui(self.prompt_from_ui())
        self.assertEqual(self.store.status("proj-a")["mission"]["stage"], "awaiting_executor")
        step_before_pause = self.store.status("proj-a")["mission"]["step_id"]
        self.post_ok("/mission/pause", {"project": "proj-a"})
        status, body, _ = self.get("/prompt?project=proj-a")
        self.assertEqual(status, 409)
        self.assertIn("приостановлен", body)
        self.post_ok("/mission/resume", {"project": "proj-a"})
        self.assertEqual(self.store.status("proj-a")["mission"]["step_id"], step_before_pause)
        # Executor -> Auditor -> итоговая приёмка Reviewer, каждый раз промпт из UI.
        self.answer_prompt_via_ui(self.prompt_from_ui(), fenced=False)
        self.assertEqual(self.store.status("proj-a")["mission"]["stage"], "awaiting_auditor")
        self.answer_prompt_via_ui(self.prompt_from_ui())
        self.assertEqual(self.store.status("proj-a")["mission"]["stage"], "awaiting_final_acceptance")
        body = self.answer_prompt_via_ui(self.prompt_from_ui())
        self.assertIn("Ответ принят", body)
        cli_status = self.cli_json("status", "--project", "proj-a")
        self.assertEqual(cli_status["mission"]["status"], "completed")
        self.assertEqual(cli_status["mission"]["stage"], "completed")
        self.assertEqual([p["id"] for p in self.cli_json("project-list")], ["proj-a"])  # проект не потерян и не продублирован
        history = self.cli_json("history", "--project", "proj-a", "--limit", "100")
        self.assertTrue(any(event["event_type"] == "mission_proposal_applied" for event in history))

    def test_validation_failures_preserve_db_and_correct_answer_then_works(self):
        self.start()  # открыт шаг Executor у карточки с кодом
        prompt = self.prompt_from_ui()
        good = fill(prompt)
        bad_answers = [
            {**good, "type": "auditor_result"},          # не тот тип ответа для шага
            {**good, "summary": "<<ЗАПОЛНИ: что сделано>>"},  # незаполненная заглушка
            {**good, "sha": "не-sha"},                    # не полный SHA
        ]
        for bad in bad_answers:
            before = dump(self.db)
            status, body, _ = self.post("/answer/apply",
                                        {"project": "proj-a", "answer": json.dumps(bad, ensure_ascii=False)})
            self.assertIn(status, (400, 409), body)
            self.assertNotIn("Traceback", body)
            self.assertEqual(dump(self.db), before)
            self.assertEqual(self.store.status("proj-a")["mission"]["stage"], "awaiting_executor")
        self.answer_prompt_via_ui(prompt)  # тот же открытый шаг, теперь верный ответ
        self.assertEqual(self.store.status("proj-a")["mission"]["stage"], "awaiting_auditor")

    def test_work_on_one_project_preserves_another_project(self):
        self.start()
        self.store.create_project("Второй проект", f"{REPO}-proj-b", "proj-b")
        self.store.new_mission("proj-b", "Другая цель", BASE, "mission-b")
        before_b = self.store.status("proj-b")
        self.answer_prompt_via_ui(self.prompt_from_ui())
        self.assertEqual(self.store.status("proj-b"), before_b)
        self.assertEqual(self.store.status("proj-a")["mission"]["stage"], "awaiting_auditor")

    def test_legacy_database_is_explained_and_not_altered_by_ui(self):
        legacy_db = self.dir / "legacy.db"
        conn = sqlite3.connect(legacy_db)
        try:
            conn.executescript(LEGACY_SQL)
            conn.commit()
        finally:
            conn.close()
        before_hash = hashlib.sha256(legacy_db.read_bytes()).hexdigest()
        server = build_server(legacy_db, host=DEFAULT_HOST, port=0)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            host, port = server.server_address
            conn = http.client.HTTPConnection(host, port, timeout=10)
            try:
                conn.request("GET", "/")
                response = conn.getresponse()
                body = response.read().decode("utf-8")
            finally:
                conn.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=10)
        self.assertEqual(response.status, 500)
        self.assertIn("migrate", body)
        self.assertNotIn("Traceback", body)
        self.assertEqual(hashlib.sha256(legacy_db.read_bytes()).hexdigest(), before_hash)


class TestMissingDatabase(UiTestCase):
    def test_missing_database_is_explained_without_traceback(self):
        missing = self.dir / "missing.db"
        server = build_server(missing, host=DEFAULT_HOST, port=0)
        thread = threading.Thread(target=server.serve_forever,
                                  kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            host, port = server.server_address
            conn = http.client.HTTPConnection(host, port, timeout=10)
            try:
                conn.request("GET", "/")
                response = conn.getresponse()
                body = response.read().decode("utf-8")
            finally:
                conn.close()
            self.assertEqual(response.status, 500)
            self.assertIn("init", body)
            self.assertNotIn("Traceback", body)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=10)


class TestBindHostPolicy(StoreTestCase):
    """Не-loopback бинд отклоняется до сокета; loopback-старт не трогается."""

    LOOPBACK = ("127.0.0.1", "::1", "localhost", " 127.0.0.1 ")
    NOT_LOOPBACK = ("0.0.0.0", "::", "192.168.1.10", "10.0.0.5", "8.8.8.8",
                    "example.com", "", " ")

    def test_loopback_detection(self):
        for host in self.LOOPBACK:
            self.assertTrue(is_loopback_host(host), host)
        for host in self.NOT_LOOPBACK:
            self.assertFalse(is_loopback_host(host), host)

    def test_require_loopback_host_accepts_and_normalizes(self):
        for host in self.LOOPBACK:
            self.assertEqual(require_loopback_host(host), host.strip())

    def test_require_loopback_host_rejects_non_loopback(self):
        for host in self.NOT_LOOPBACK:
            with self.assertRaises(ValidationError):
                require_loopback_host(host)

    def test_build_server_rejects_non_loopback_before_binding(self):
        # Пока стратегия не пропустит адрес, сокет не должен быть создан:
        # конструктор сервера (он bindит) не доходит до вызова.
        with mock.patch.object(ui._UIServer, "__init__",
                               side_effect=AssertionError("socket was bound")) as init:
            with self.assertRaises(ValidationError):
                build_server(self.db, host="0.0.0.0", port=0)
            init.assert_not_called()

    def test_build_server_rejects_every_non_loopback_target(self):
        for host in self.NOT_LOOPBACK:
            with self.assertRaises(ValidationError):
                build_server(self.db, host=host, port=0)

    def test_build_server_still_starts_loopback_without_docker(self):
        # Настоящий старт на каждом loopback-адресе: сокет bindится, GET / отдаётся 200.
        # Без Docker и без новых зависимостей. IPv6-адрес (::1) тянет family AF_INET6,
        # иначе базовый IPv4-сервер упал бы здесь же.
        for host in ("127.0.0.1", "::1", "localhost"):
            server = build_server(self.db, host=host, port=0)
            thread = threading.Thread(target=server.serve_forever,
                                      kwargs={"poll_interval": 0.05}, daemon=True)
            thread.start()
            try:
                address = server.server_address
                bound_host, port = address[0], address[1]
                self.assertEqual(bound_host, host if host != "localhost" else "127.0.0.1")
                self.assertGreater(port, 0)
                conn = http.client.HTTPConnection(bound_host, port, timeout=10)
                try:
                    conn.request("GET", "/")
                    response = conn.getresponse()
                    self.assertEqual(response.status, 200, host)
                    self.assertTrue(response.read())
                finally:
                    conn.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=10)

    def test_build_server_ipv6_target_uses_inet6_family(self):
        # IPv6-литерал должен подняться на AF_INET6, а не упасть с gaierror.
        server = build_server(self.db, host="::1", port=0)
        try:
            self.assertEqual(server.socket.family, socket.AF_INET6)
        finally:
            server.server_close()


class TestHostHeaderValidation(UiTestCase):
    """Единая проверка Host-заголовка для GET, HEAD и POST до маршрута и данных."""

    def _request(self, method, path, *, headers=(), skip_host=False,
                 body=None, content_type=None):
        h, port = self.server.server_address
        conn = http.client.HTTPConnection(h, port, timeout=10)
        try:
            conn.putrequest(method, path, skip_host=True)
            if not skip_host:
                for name, value in headers:
                    conn.putheader(name, value)
            if content_type:
                conn.putheader("Content-Type", content_type)
            if body is not None:
                conn.putheader("Content-Length", str(len(body.encode("utf-8"))))
            conn.endheaders()
            if body is not None:
                conn.send(body.encode("utf-8"))
            response = conn.getresponse()
            return response.status, response.read().decode("utf-8")
        finally:
            conn.close()

    def test_host_from_header_parses_valid_authority(self):
        self.assertEqual(host_from_header("127.0.0.1:8765"), "127.0.0.1")
        self.assertEqual(host_from_header("[::1]:8765"), "::1")
        self.assertEqual(host_from_header("localhost:8765"), "localhost")
        self.assertEqual(host_from_header("127.0.0.1"), "127.0.0.1")
        self.assertEqual(host_from_header("::1"), "::1")
        self.assertEqual(host_from_header("attacker.example:8080"), "attacker.example")
        self.assertEqual(host_from_header(""), "")

    def test_host_from_header_rejects_malformed_authority(self):
        # Всё значение должно быть корректным authority: ни одно непроходящее
        # значение не должно пройти проверку loopback (fail-closed).
        for bad in ("[::1]attacker.example", "[::1]:[80@attacker.example]",
                    "[::1]:80evil", "[::1]:", "[::1", "127.0.0.1:80evil",
                    "127.0.0.1:80:90", "[::1]x"):
            self.assertFalse(is_loopback_host(host_from_header(bad)), bad)

    def test_foreign_host_rejected_for_all_three_methods(self):
        for method, path in (("GET", "/"), ("HEAD", "/"), ("POST", "/answer/preview")):
            before = dump(self.db)
            status, body = self._request(method, path, headers=[("Host", "attacker.example")])
            self.assertEqual(status, 400, f"{method} {path}: {body}")
            if method != "HEAD":  # у HEAD в ответе нет тела по определению
                self.assertIn("Host", body)
            self.assertEqual(dump(self.db), before, method)

    def test_missing_host_rejected_for_all_three_methods(self):
        for method, path in (("GET", "/"), ("HEAD", "/"), ("POST", "/answer/preview")):
            before = dump(self.db)
            status, body = self._request(method, path, skip_host=True)
            self.assertEqual(status, 400, f"{method} {path}: {body}")
            if method != "HEAD":  # у HEAD в ответе нет тела по определению
                self.assertIn("Host", body)
            self.assertEqual(dump(self.db), before, method)

    def test_malformed_bracketed_host_rejected_for_all_three_methods(self):
        # Врождённый атакующий контент после адреса не проскакивает проверку.
        for bad in ("[::1]attacker.example", "[::1]:[80@attacker.example]", "[::1]:80evil"):
            for method, path in (("GET", "/"), ("HEAD", "/"), ("POST", "/answer/preview")):
                before = dump(self.db)
                status, body = self._request(method, path, headers=[("Host", bad)])
                self.assertEqual(status, 400, f"{bad} {method} {path}: {body}")
                self.assertEqual(dump(self.db), before, f"{bad} {method}")

    def test_duplicate_host_rejected_for_all_three_methods(self):
        # Повторяющиеся Host-заголовки неоднозначны — отклоняются, даже если первый локален.
        host, port = self.server.server_address
        for method, path in (("GET", "/"), ("HEAD", "/"), ("POST", "/answer/preview")):
            before = dump(self.db)
            status, body = self._request(method, path,
                                         headers=[("Host", f"127.0.0.1:{port}"),
                                                  ("Host", "attacker.example")])
            self.assertEqual(status, 400, f"{method} {path}: {body}")
            self.assertEqual(dump(self.db), before, method)

    def test_foreign_host_blocks_token_protected_write_before_form_read(self):
        # Даже с верным токеном чужой Host отклоняется до чтения формы и маршрута.
        fields = urlencode({"project": "proj-a", "answer": "{}", "ui_token": self.server.ui_token})
        before = dump(self.db)
        status, body = self._request("POST", "/answer/apply", headers=[("Host", "attacker.example")],
                                     body=fields,
                                     content_type="application/x-www-form-urlencoded")
        self.assertEqual(status, 400, body)
        self.assertEqual(dump(self.db), before)

    def test_duplicate_host_blocks_token_protected_write(self):
        # Второй, чужой Host не доходит до обработчика записи даже при верном токене.
        self.start()
        host, port = self.server.server_address
        answer = self.executor_answer()
        fields = urlencode({"project": answer["project_id"],
                            "answer": json.dumps(answer, ensure_ascii=False),
                            "ui_token": self.server.ui_token})
        before = dump(self.db)
        stage_before = self.store.status("proj-a")["mission"]["stage"]
        status, body = self._request("POST", "/answer/apply",
                                     headers=[("Host", f"127.0.0.1:{port}"),
                                              ("Host", "attacker.example")],
                                     body=fields,
                                     content_type="application/x-www-form-urlencoded")
        self.assertEqual(status, 400, body)
        self.assertEqual(dump(self.db), before)
        self.assertEqual(self.store.status("proj-a")["mission"]["stage"], stage_before)

    def test_valid_loopback_host_continues_for_all_three_methods(self):
        self.start()
        host, port = self.server.server_address
        shown_host = f"127.0.0.1:{port}"
        status, body = self._request("GET", "/", headers=[("Host", shown_host)])
        self.assertEqual(status, 200, body)
        self.assertNotIn("Traceback", body)
        status, _ = self._request("HEAD", "/", headers=[("Host", shown_host)])
        self.assertEqual(status, 200)
        # Токен-защищённая запись с корректным loopback-Host продолжает работать.
        answer = self.executor_answer()
        raw = json.dumps(answer, ensure_ascii=False)
        status, body = self._request("POST", "/answer/preview", headers=[("Host", shown_host)],
                                     body=urlencode({"project": answer["project_id"], "answer": raw,
                                                      "ui_token": self.server.ui_token}),
                                     content_type="application/x-www-form-urlencoded")
        self.assertEqual(status, 200, body)

    def test_existing_token_protected_flow_unaffected(self):
        # Полный обычный проход владельца: проверка и применение с авто-Host (loopback).
        self.start()
        self.answer_prompt_via_ui(self.prompt_from_ui())
        self.assertEqual(self.store.status("proj-a")["mission"]["stage"], "awaiting_auditor")


class TestUiCommandLine(unittest.TestCase):
    def test_parser_defaults_to_loopback(self):
        args = build_parser().parse_args([])
        self.assertEqual(args.host, "127.0.0.1")
        self.assertGreater(args.port, 0)

    def test_main_rejects_empty_host(self):
        with self.assertRaises(SystemExit):
            ui.main(["--host", " "])

    def test_main_rejects_non_loopback_host(self):
        for host in ("0.0.0.0", "::", "192.168.0.10", "10.1.2.3",
                     "8.8.8.8", "example.com"):
            with self.assertRaises(SystemExit):
                ui.main(["--host", host])

    def test_main_starts_loopback_host(self):
        # --host 127.0.0.1 и --host ::1 проходят ту же политику и запускают сервер.
        for host in (DEFAULT_HOST, "::1"):
            server = mock.MagicMock()
            server.server_address = (host, 0, 0, 0) if host == "::1" else (host, 0)
            with mock.patch.object(ui, "build_server", return_value=server) as build:
                rc = ui.main(["--host", host, "--port", "0"])
            self.assertEqual(rc, 0, host)
            build.assert_called_once()
            self.assertEqual(build.call_args.kwargs["host"], host)
            server.serve_forever.assert_called_once()

    def test_cli_process_rejects_non_loopback_host(self):
        # Настоящий вызов команды: отказ по --host до любого старта сервера.
        result = subprocess.run(
            [sys.executable, "-m", "arena_orchestrator.ui", "--host", "0.0.0.0"],
            cwd=ROOT, capture_output=True, timeout=60)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--host", result.stderr.decode("utf-8", "replace"))


if __name__ == "__main__":
    unittest.main()
