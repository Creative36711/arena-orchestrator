"""Локальный браузерный просмотр: только чтение существующей базы через Store."""

from __future__ import annotations

import http.client
import threading
import unittest

from arena_orchestrator.ui import DEFAULT_HOST, build_parser, build_server
from support import BASE, REPO, StoreTestCase, dump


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

    def test_writes_are_refused_and_database_is_unchanged_by_views(self):
        self.start()
        before = dump(self.db)
        self.get_ok("/?project=proj-a")
        self.get_ok("/history?project=proj-a")
        for method in ("POST", "PUT", "DELETE"):
            status, body, headers = self.get("/?project=proj-a", method=method)
            self.assertEqual(status, 405, method)
            self.assertIn("Только просмотр", body)
            self.assertEqual(headers.get("Allow"), "GET, HEAD")
        self.assertEqual(dump(self.db), before)

    def test_security_headers(self):
        self.start()
        _status, _body, headers = self.get("/?project=proj-a")
        self.assertIn("default-src 'none'", headers.get("Content-Security-Policy", ""))
        self.assertEqual(headers.get("Cache-Control"), "no-store")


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
