"""Локальный браузерный интерфейс: просмотр и действия миссии через Store."""

from __future__ import annotations

import http.client
import json
import threading
import unittest
from unittest import mock
from urllib.parse import urlencode

from arena_orchestrator.errors import ConcurrencyError, UnconfirmedWriteError, ValidationError
from arena_orchestrator.ui import DEFAULT_HOST, build_parser, build_server, normalize_answer_text
from support import BASE, REPO, StoreTestCase, dump, fill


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
        self.assertIn("default-src 'none'", headers.get("Content-Security-Policy", ""))
        self.assertEqual(headers.get("Cache-Control"), "no-store")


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


class TestUiCommandLine(unittest.TestCase):
    def test_parser_defaults_to_loopback(self):
        args = build_parser().parse_args([])
        self.assertEqual(args.host, "127.0.0.1")
        self.assertGreater(args.port, 0)

    def test_main_rejects_empty_host(self):
        from arena_orchestrator.ui import main
        with self.assertRaises(SystemExit):
            main(["--host", " "])


if __name__ == "__main__":
    unittest.main()
