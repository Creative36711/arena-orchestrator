"""Этап 4, card-3: скрипт-гейт гигиены с baseline-храповиком, CI и поле evidence.

Гейт живёт в scripts/hygiene_gate.py: шесть детекторов и монотонный baseline.
Поле evidence приёмочного шага (/apply executor_result) принимает структурированные
утверждения исполнителя о гигиене целевого проекта, но не гейтит приёмку.
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

from arena_orchestrator.answers import (
    EVIDENCE_STATUSES, answer_allowed_fields, read_executor_result,
)
from arena_orchestrator.errors import ValidationError
from support import ROOT, StoreTestCase

sys.path.insert(0, str(ROOT / "scripts"))
import hygiene_gate  # noqa: E402


class TempRepo(unittest.TestCase):
    def setUp(self):
        temp = __import__("tempfile").TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.files: list[str] = []

    def put(self, rel: str, content: str | bytes = "ok\n"):
        path = self.dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        data = content.encode("utf-8") if isinstance(content, str) else content
        path.write_bytes(data)
        self.files.append(rel)
        return path

    def baseline(self, ids: list[str]):
        (self.dir / hygiene_gate.BASELINE_REL).parent.mkdir(parents=True, exist_ok=True)
        (self.dir / hygiene_gate.BASELINE_REL).write_text(
            json.dumps({"version": 1, "ids": ids}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def run_gate(self, *args: str):
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "hygiene_gate.py"),
             "--root", str(self.dir), *args],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
        )


class TestDetectors(TempRepo):
    def test_all_six_detectors_are_declared(self):
        self.assertEqual(set(hygiene_gate.KINDS),
                         {"duplicate", "scratch", "oversize", "secret",
                          "invalid_json", "orphan_doc"})

    def test_clean_repo_has_no_findings(self):
        self.put("README.md", "Индекс: см. docs/kept.md\n")
        self.put("docs/kept.md", "Документ\n")
        self.put("src/app.py", "print('ok')\n")
        self.put("data/config.json", '{"a": 1}\n')
        self.assertEqual(hygiene_gate.collect_issues(self.dir, self.files), [])

    def test_duplicate_content_is_detected_once(self):
        body = "одинаковое содержимое файла для проверки дублей\n" * 3
        self.put("a.txt", body)
        self.put("b.txt", body)
        issues = hygiene_gate.collect_issues(self.dir, self.files)
        self.assertEqual([item["kind"] for item in issues], ["duplicate"])
        self.assertIn("a.txt", issues[0]["detail"])
        self.assertIn("b.txt", issues[0]["detail"])

    def test_scratch_names_and_directories(self):
        self.put("scratch/notes.txt", "черновик\n")
        self.put("src/build.tmp", "временный\n")
        self.put("notes~", "редактор\n")
        self.put(".DS_Store", "метаданные Finder\n")
        issues = hygiene_gate.collect_issues(self.dir, self.files)
        self.assertEqual({item["path"] for item in issues if item["kind"] == "scratch"},
                         {"scratch/notes.txt", "src/build.tmp", "notes~", ".DS_Store"})

    def test_oversize_file(self):
        self.put("big.bin", b"x" * (hygiene_gate.MAX_FILE_BYTES + 1))
        issues = hygiene_gate.collect_issues(self.dir, self.files)
        self.assertEqual([item["id"] for item in issues], ["oversize:big.bin"])

    def test_secret_like_strings(self):
        token = "gh" + "p_" + "A" * 24
        self.put("src/keys.py", f"TOKEN = '{token}'\n")
        issues = hygiene_gate.collect_issues(self.dir, self.files)
        self.assertEqual([item["kind"] for item in issues], ["secret"])
        self.assertIn("строка 1", issues[0]["detail"])

    def test_invalid_json(self):
        self.put("data/broken.json", "{не валидно")
        issues = hygiene_gate.collect_issues(self.dir, self.files)
        self.assertEqual([item["id"] for item in issues], ["invalid_json:data/broken.json"])

    def test_orphan_doc(self):
        self.put("README.md", "Ссылка на docs/kept.md\n")
        self.put("docs/kept.md", "Упомянут\n")
        self.put("docs/orphan.md", "Никто не ссылается\n")
        issues = hygiene_gate.collect_issues(self.dir, self.files)
        self.assertEqual([item["id"] for item in issues], ["orphan_doc:docs/orphan.md"])


class TestBaselineRatchet(TempRepo):
    def test_new_finding_fails_gate_and_baseline_accepts_existing(self):
        self.put("README.md", "Индекс\n")
        self.put("big.bin", b"x" * (hygiene_gate.MAX_FILE_BYTES + 1))
        self.baseline([])
        first = self.run_gate()
        self.assertEqual(first.returncode, 1)
        self.assertIn("новые находки", first.stderr)
        self.assertIn("oversize:big.bin", first.stderr)

        self.baseline(["oversize:big.bin"])
        # Набор выше потолка храповика расширять нельзя.
        self.assertIn("потолка храповика", self.run_gate().stderr)

    def test_baseline_can_only_shrink(self):
        self.put("README.md", "Индекс\n")
        ceiling = hygiene_gate.INITIAL_BASELINE_IDS
        self.assertTrue(ceiling)
        for issue_id in sorted(ceiling):
            kind, _, rel = issue_id.partition(":")
            if kind == "oversize":
                self.put(rel, rel.encode("utf-8") + b"x" * (hygiene_gate.MAX_FILE_BYTES + 1))
        self.baseline(sorted(ceiling))
        ok = self.run_gate()
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)

        # Устранённая находка не ломает гейт и вычищается только удалением.
        removed = sorted(ceiling)[0]
        (self.dir / removed.partition(":")[2]).unlink()
        self.assertEqual(self.run_gate().returncode, 0)
        updated = self.run_gate("--update-baseline")
        self.assertEqual(updated.returncode, 0, updated.stdout + updated.stderr)
        saved = json.loads((self.dir / hygiene_gate.BASELINE_REL).read_text(encoding="utf-8"))
        self.assertNotIn(removed, saved["ids"])
        self.assertTrue(set(saved["ids"]) <= ceiling)

    def test_update_baseline_refuses_new_findings(self):
        self.put("README.md", "Индекс\n")
        self.put("data/broken.json", "{")
        self.baseline([])
        self.assertEqual(self.run_gate("--update-baseline").returncode, 1)
        self.assertFalse((self.dir / hygiene_gate.BASELINE_REL).read_text(encoding="utf-8").count("invalid_json"))

    def test_missing_or_corrupt_baseline_fails(self):
        self.put("README.md", "Индекс\n")
        self.assertEqual(self.run_gate().returncode, 1)
        self.baseline([])
        (self.dir / hygiene_gate.BASELINE_REL).write_text("{", encoding="utf-8")
        self.assertEqual(self.run_gate().returncode, 1)


class TestRepositoryGate(TempRepo):
    """Сам репозиторий обязан проходить собственный гейт, а CI — его запускать."""

    def test_real_repository_is_green(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "hygiene_gate.py")],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("OK:", result.stdout)

    def test_ci_workflow_runs_gate(self):
        workflow = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
        self.assertIn("python scripts/hygiene_gate.py", workflow)
        self.assertIn("hygiene:", workflow)


class TestEvidenceField(StoreTestCase):
    def valid_evidence(self):
        return [{"check": "python scripts/hygiene_gate.py", "status": "pass",
                 "basis": "0 новых находок, baseline не вырос"}]

    def executor_event(self):
        return next(event for event in self.store.history("proj-a")
                    if event["event_type"] == "executor_result_applied")

    def read_result(self, **changes):
        payload = {
            "type": "executor_result", "project_id": "proj-a", "mission_id": "mission-a",
            "step_id": "step-1", "card_id": "card-1", "attempt": 1,
            "summary": "Готово", "files_changed": ["widget.py"],
            "sha": "a" * 40, "branch": "work", "pushed": True,
        }
        payload.update(changes)
        card = {"id": "card-1", "code_change": True, "criteria": []}
        return read_executor_result(payload, card, 1)

    def test_allowed_fields_include_evidence(self):
        self.assertIn("evidence", answer_allowed_fields("executor_result", code_change=True))
        self.assertIn("evidence", answer_allowed_fields("executor_result", code_change=False))
        self.assertIn("evidence", answer_allowed_fields("final_acceptance"))

    def test_final_acceptance_records_validated_evidence(self):
        self.start()
        self.apply()  # исполнитель
        self.apply()  # аудитор
        evidence = self.valid_evidence()
        self.assertTrue(self.apply(evidence=evidence)["applied"])
        event = next(event for event in self.store.history("proj-a")
                     if event["event_type"] == "final_acceptance_applied")
        self.assertEqual(event["details"]["evidence"], evidence)
        with self.store._read() as conn:
            row = conn.execute("SELECT payload_json FROM answers ORDER BY rowid DESC LIMIT 1").fetchone()
        self.assertEqual(json.loads(row["payload_json"])["evidence"], evidence)

    def test_final_acceptance_refuses_malformed_evidence(self):
        self.start()
        self.apply()
        self.apply()
        for value in ("not a list", [{"check": "gate", "status": "unknown", "basis": "x"}],
                      [{"check": "gate"}]):
            with self.subTest(value=value):
                self.assert_answer_refused(self.answer(evidence=value), "evidence", ValidationError)
        self.assertTrue(self.apply(evidence=[])["applied"])

    def test_evidence_is_stored_in_answer_and_event_details(self):
        self.start()
        evidence = self.valid_evidence()
        applied = self.apply(evidence=evidence)
        self.assertTrue(applied["applied"])
        self.assertEqual(self.executor_event()["details"]["evidence"], evidence)
        with self.store._read() as conn:
            row = conn.execute("SELECT payload_json FROM answers ORDER BY rowid DESC LIMIT 1").fetchone()
        self.assertEqual(json.loads(row["payload_json"])["evidence"], evidence)

    def test_evidence_absent_or_null_does_not_change_result(self):
        self.start()
        self.apply()
        self.assertNotIn("evidence", self.executor_event()["details"])
        self.assertNotIn("evidence", self.read_result())
        self.assertNotIn("evidence", self.read_result(evidence=None))

    def test_text_card_accepts_evidence(self):
        self.start(cards=[{"id": "card-1", "title": "Текст", "description": "Описание",
                           "criteria": ["Критерий"], "code_change": False}])
        evidence = self.valid_evidence()
        self.assertTrue(self.apply(evidence=evidence)["applied"])
        self.assertEqual(self.executor_event()["details"]["evidence"], evidence)

    def test_invalid_evidence_is_refused(self):
        self.start()
        valid = self.valid_evidence()[0]
        cases = [
            ("evidence: ожидается список", "not a list"),
            ("evidence[0]: ожидается JSON-объект", ["pytest"]),
            ("evidence[0]: отсутствуют обязательные поля", [{"check": "gate"}]),
            ("evidence[0]: неизвестные поля", [{**valid, "extra": 1}]),
            ("evidence[0].check", [{**valid, "check": ""}]),
            ("evidence[0].status", [{**valid, "status": "green"}]),
            ("evidence[0].basis", [{**valid, "basis": " "}]),
            ("дубликат проверки", [valid, valid]),
        ]
        for message, value in cases:
            with self.subTest(value=value):
                self.assert_answer_refused(self.answer(evidence=value), message, ValidationError)
                with self.assertRaises(ValidationError) as caught:
                    self.read_result(evidence=value)
                self.assertIn(message, str(caught.exception))

    def test_evidence_statuses_and_empty_list_are_valid(self):
        for status in EVIDENCE_STATUSES:
            with self.subTest(status=status):
                result = self.read_result(evidence=[
                    {"check": f"gate-{status}", "status": status, "basis": "Запущено"}])
                self.assertEqual(result["evidence"][0]["status"], status)
        self.assertEqual(self.read_result(evidence=[])["evidence"], [])

    def test_evidence_does_not_gate_acceptance(self):
        self.start()
        evidence = [{"check": "python scripts/hygiene_gate.py", "status": "fail",
                     "basis": "Есть находки, исправлены отдельно"}]
        self.assertTrue(self.apply(evidence=evidence)["applied"])
        self.assertEqual(self.executor_event()["details"]["evidence"], evidence)
        self.assertTrue(self.apply()["applied"])  # аудитор: pass
        self.assertTrue(self.apply()["applied"])  # финальная приёмка
        self.assertEqual(self.store.status("proj-a")["mission"]["status"], "completed")
