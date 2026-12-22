"""Хранение состояния в SQLite и машина состояний миссий.

Все мутации выполняются в одной транзакции ``BEGIN IMMEDIATE`` вместе с
записью события: либо переход и событие сохранены оба, либо ни одного.
Повторная вставка того же результата определяется по отпечатку (hash)
канонического JSON и не применяет переход дважды.

Ответ агента — только данные. Здесь нет выполнения команд, SQL или URL
из ответа: значения проверяются по типу и форме и сохраняются как текст.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from . import prompts

MAX_ATTEMPTS = 3
_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")

STAGE_MISSION_PROPOSAL = "mission_proposal"
STAGE_AWAITING_EXECUTOR = "awaiting_executor"
STAGE_AWAITING_AUDITOR = "awaiting_auditor"
STAGE_AWAITING_CLARIFICATION = "awaiting_clarification"
STAGE_AWAITING_FINAL = "awaiting_final_acceptance"
STAGE_COMPLETED = "completed"
STAGE_STOPPED = "stopped"


class OrchestratorError(Exception):
    """Пользовательская ошибка: неверный формат, недопустимый переход."""


class ValidationError(OrchestratorError):
    pass


class StateError(OrchestratorError):
    pass


class ConcurrencyError(OrchestratorError):
    """База занята другим писателем: операция безопасно отклонена."""


def default_db_path() -> Path:
    """БД по умолчанию — вне репозитория программы.

    Windows: ``%LOCALAPPDATA%\\arena-orchestrator\\orchestrator.db``
    (иначе ``~/AppData/Local/...``).
    POSIX: ``$XDG_DATA_HOME/arena-orchestrator/orchestrator.db``
    (иначе ``~/.local/share/arena-orchestrator/orchestrator.db``).

    Переопределение: опция ``--db`` CLI или переменная окружения
    ``ORCHESTRATOR_DB``.
    """
    override = os.environ.get("ORCHESTRATOR_DB")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "arena-orchestrator" / "orchestrator.db"
    xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(xdg) / "arena-orchestrator" / "orchestrator.db"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _fingerprint(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# --- валидация ---------------------------------------------------------------

def _require_keys(payload: dict[str, Any], required: set[str], allowed: set[str], kind: str) -> None:
    missing = required - payload.keys()
    if missing:
        raise ValidationError(f"{kind}: отсутствуют обязательные поля: {sorted(missing)}")
    extra = payload.keys() - allowed
    if extra:
        raise ValidationError(f"{kind}: неизвестные поля: {sorted(extra)}")


def _require_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field}: ожидается непустая строка")
    return value


def _require_str_list(value: Any, field: str, *, allow_empty: bool) -> list[str]:
    if not isinstance(value, list) or (not value and not allow_empty):
        raise ValidationError(f"{field}: ожидается {'список' if allow_empty else 'непустой список'} строк")
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValidationError(f"{field}: элементы должны быть непустыми строками")
    return list(value)


def _require_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field}: ожидается целое число")
    return value


def _require_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise ValidationError(f"{field}: ожидается true/false")
    return value


def _normalize_sha(value: Any, field: str = "sha") -> str:
    if not isinstance(value, str) or not _SHA_RE.match(value):
        raise ValidationError(f"{field}: ожидается полный SHA — 40 шестнадцатеричных символов")
    return value.lower()


def _validate_card(card: Any, index: int) -> dict[str, Any]:
    if not isinstance(card, dict):
        raise ValidationError(f"cards[{index}]: карточка должна быть JSON-объектом")
    _require_keys(card, {"id", "title", "description", "criteria", "code_change"},
                  {"id", "title", "description", "criteria", "code_change"}, f"cards[{index}]")
    return {
        "id": _require_str(card["id"], f"cards[{index}].id"),
        "title": _require_str(card["title"], f"cards[{index}].title"),
        "description": _require_str(card["description"], f"cards[{index}].description"),
        "criteria": _require_str_list(card["criteria"], f"cards[{index}].criteria", allow_empty=False),
        "code_change": _require_bool(card["code_change"], f"cards[{index}].code_change"),
    }


class Store:
    def __init__(self, db_path: str | Path, busy_timeout_ms: int = 5000):
        self.db_path = Path(db_path).expanduser()
        self.busy_timeout_ms = int(busy_timeout_ms)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            self._ensure_schema(conn)
        finally:
            conn.close()

    # --- соединения и транзакции -------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=self.busy_timeout_ms / 1000.0,
                               isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {int(self.busy_timeout_ms)}")
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.Error:
            pass  # WAL недоступен (например, не-FILE БД) — работаем без него
        return conn

    @staticmethod
    def _ensure_schema(conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                repo_url TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS missions (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(id),
                goal TEXT,
                cards_json TEXT,
                status TEXT NOT NULL,
                stage TEXT NOT NULL,
                current_card_index INTEGER NOT NULL DEFAULT 0,
                attempt INTEGER NOT NULL DEFAULT 1,
                paused INTEGER NOT NULL DEFAULT 0,
                pending_sha TEXT,
                pending_summary TEXT,
                pending_files_json TEXT,
                clarification_question TEXT,
                accepted_cards_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_missions_project
                ON missions(project_id, status);
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                mission_id TEXT,
                event_type TEXT NOT NULL,
                stage_from TEXT,
                stage_to TEXT,
                details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS applied_results (
                project_id TEXT NOT NULL,
                mission_id TEXT NOT NULL,
                result_type TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (project_id, fingerprint)
            );
            """
        )

    @contextmanager
    def _write_transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            try:
                conn.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                    raise ConcurrencyError(
                        "База данных занята другой операцией; операция отклонена "
                        "без изменения состояния. Попробуйте ещё раз."
                    ) from exc
                raise
            try:
                yield conn
                conn.execute("COMMIT")
            except sqlite3.OperationalError as exc:
                self._rollback_quietly(conn)
                if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                    raise ConcurrencyError(
                        "База данных занята другой операцией; операция отклонена "
                        "без изменения состояния. Попробуйте ещё раз."
                    ) from exc
                raise
            except BaseException:
                self._rollback_quietly(conn)
                raise
        finally:
            conn.close()

    @staticmethod
    def _rollback_quietly(conn: sqlite3.Connection) -> None:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass

    # --- сериализация -------------------------------------------------------

    @staticmethod
    def _project_row(row: sqlite3.Row) -> dict[str, Any]:
        return {"id": row["id"], "name": row["name"], "repo_url": row["repo_url"],
                "created_at": row["created_at"]}

    @staticmethod
    def _mission_row(row: sqlite3.Row) -> dict[str, Any]:
        def _parse(raw: str | None, default: Any) -> Any:
            return json.loads(raw) if raw else default

        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "goal": row["goal"],
            "cards": _parse(row["cards_json"], []),
            "status": row["status"],
            "stage": row["stage"],
            "current_card_index": row["current_card_index"],
            "attempt": row["attempt"],
            "paused": bool(row["paused"]),
            "pending_sha": row["pending_sha"],
            "pending_summary": row["pending_summary"],
            "pending_files": _parse(row["pending_files_json"], []),
            "clarification_question": row["clarification_question"],
            "accepted_cards": _parse(row["accepted_cards_json"], []),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _get_project(conn: sqlite3.Connection, project_id: Any) -> sqlite3.Row:
        if not isinstance(project_id, str) or not project_id:
            raise ValidationError("project_id: ожидается непустая строка")
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            raise ValidationError(f"Проект не найден: {project_id}")
        return row

    @staticmethod
    def _get_active_mission(conn: sqlite3.Connection, project_id: str) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM missions WHERE project_id = ? AND status = 'active' ORDER BY rowid DESC LIMIT 1",
            (project_id,),
        ).fetchone()

    @staticmethod
    def _get_latest_mission(conn: sqlite3.Connection, project_id: str) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM missions WHERE project_id = ? ORDER BY rowid DESC LIMIT 1",
            (project_id,),
        ).fetchone()

    def _insert_event(self, conn: sqlite3.Connection, *, project_id: str,
                      mission_id: str | None, event_type: str,
                      stage_from: str | None, stage_to: str | None,
                      details: dict[str, Any] | None = None) -> None:
        conn.execute(
            "INSERT INTO events (project_id, mission_id, event_type, stage_from, stage_to, details_json, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (project_id, mission_id, event_type, stage_from, stage_to,
             json.dumps(details or {}, ensure_ascii=False), _now()),
        )

    # --- проекты -------------------------------------------------------------

    def create_project(self, name: str, repo_url: str, project_id: str | None = None) -> dict[str, Any]:
        name = _require_str(name, "name")
        repo_url = _require_str(repo_url, "repo_url")
        pid = project_id or uuid.uuid4().hex
        if not _ID_RE.match(pid):
            raise ValidationError("id проекта: допустимы буквы, цифры, '_' и '-'")
        with self._write_transaction() as conn:
            if conn.execute("SELECT 1 FROM projects WHERE id = ?", (pid,)).fetchone():
                raise ValidationError(f"Проект с id уже существует: {pid}")
            conn.execute("INSERT INTO projects (id, name, repo_url, created_at) VALUES (?, ?, ?, ?)",
                         (pid, name, repo_url, _now()))
            self._insert_event(conn, project_id=pid, mission_id=None, event_type="project_created",
                               stage_from=None, stage_to=None,
                               details={"name": name, "repo_url": repo_url})
            return {"id": pid, "name": name, "repo_url": repo_url}

    def list_projects(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM projects ORDER BY created_at, id").fetchall()
            return [self._project_row(r) for r in rows]
        finally:
            conn.close()

    def select_project(self, project_id: str) -> dict[str, Any]:
        with self._write_transaction() as conn:
            row = self._get_project(conn, project_id)
            conn.execute("INSERT INTO settings (key, value) VALUES ('selected_project_id', ?) "
                         "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (project_id,))
            return self._project_row(row)

    def get_selected_project_id(self) -> str | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT value FROM settings WHERE key = 'selected_project_id'").fetchone()
            return row["value"] if row else None
        finally:
            conn.close()

    def get_project(self, project_id: str) -> dict[str, Any]:
        conn = self._connect()
        try:
            return self._project_row(self._get_project(conn, project_id))
        finally:
            conn.close()

    # --- миссии --------------------------------------------------------------

    def new_mission(self, project_id: str, mission_id: str | None = None) -> dict[str, Any]:
        mid = mission_id or uuid.uuid4().hex
        if not _ID_RE.match(mid):
            raise ValidationError("id миссии: допустимы буквы, цифры, '_' и '-'")
        with self._write_transaction() as conn:
            self._get_project(conn, project_id)
            if self._get_active_mission(conn, project_id) is not None:
                raise StateError("У проекта уже есть активная миссия; завершите или остановите её прежде чем начинать новую.")
            if conn.execute("SELECT 1 FROM missions WHERE id = ?", (mid,)).fetchone():
                raise ValidationError(f"Миссия с id уже существует: {mid}")
            conn.execute(
                "INSERT INTO missions (id, project_id, goal, cards_json, status, stage, current_card_index, attempt, paused, created_at, updated_at)"
                " VALUES (?, ?, NULL, NULL, 'active', ?, 0, 1, 0, ?, ?)",
                (mid, project_id, STAGE_MISSION_PROPOSAL, _now(), _now()),
            )
            self._insert_event(conn, project_id=project_id, mission_id=mid, event_type="mission_started",
                               stage_from=None, stage_to=STAGE_MISSION_PROPOSAL)
            return {"id": mid, "project_id": project_id, "stage": STAGE_MISSION_PROPOSAL, "attempt": 1}

    def status(self, project_id: str) -> dict[str, Any]:
        conn = self._connect()
        try:
            project = self._project_row(self._get_project(conn, project_id))
            active = self._get_active_mission(conn, project_id)
            latest = self._get_latest_mission(conn, project_id)
            return {
                "project": project,
                "active_mission": self._mission_row(active) if active else None,
                "latest_mission": self._mission_row(latest) if latest else None,
            }
        finally:
            conn.close()

    def history(self, project_id: str, limit: int = 50) -> list[dict[str, Any]]:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValidationError("limit: ожидается положительное целое число")
        conn = self._connect()
        try:
            self._get_project(conn, project_id)
            rows = conn.execute(
                "SELECT * FROM events WHERE project_id = ? ORDER BY id DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
            return [{
                "id": r["id"], "mission_id": r["mission_id"], "event_type": r["event_type"],
                "stage_from": r["stage_from"], "stage_to": r["stage_to"],
                "details": json.loads(r["details_json"]), "created_at": r["created_at"],
            } for r in rows]
        finally:
            conn.close()

    def pause(self, project_id: str) -> dict[str, Any]:
        with self._write_transaction() as conn:
            self._get_project(conn, project_id)
            mission = self._get_active_mission(conn, project_id)
            if mission is None:
                raise StateError("Нет активной миссии для приостановки.")
            if mission["paused"]:
                raise StateError("Миссия уже приостановлена.")
            conn.execute("UPDATE missions SET paused = 1, updated_at = ? WHERE id = ?", (_now(), mission["id"]))
            self._insert_event(conn, project_id=project_id, mission_id=mission["id"], event_type="paused",
                               stage_from=mission["stage"], stage_to=mission["stage"],
                               details={"card_index": mission["current_card_index"], "attempt": mission["attempt"]})
            return {"project_id": project_id, "mission_id": mission["id"], "paused": True,
                    "stage": mission["stage"], "attempt": mission["attempt"]}

    def resume(self, project_id: str) -> dict[str, Any]:
        with self._write_transaction() as conn:
            self._get_project(conn, project_id)
            mission = self._get_active_mission(conn, project_id)
            if mission is None:
                raise StateError("Нет активной миссии для возобновления.")
            if not mission["paused"]:
                raise StateError("Миссия не приостановлена.")
            conn.execute("UPDATE missions SET paused = 0, updated_at = ? WHERE id = ?", (_now(), mission["id"]))
            self._insert_event(conn, project_id=project_id, mission_id=mission["id"], event_type="resumed",
                               stage_from=mission["stage"], stage_to=mission["stage"],
                               details={"card_index": mission["current_card_index"], "attempt": mission["attempt"]})
            return {"project_id": project_id, "mission_id": mission["id"], "paused": False,
                    "stage": mission["stage"], "attempt": mission["attempt"]}

    # --- промпты --------------------------------------------------------------

    def next_prompt(self, project_id: str) -> str:
        conn = self._connect()
        try:
            project = self._project_row(self._get_project(conn, project_id))
            mission = self._get_active_mission(conn, project_id)
            if mission is None:
                raise StateError("Нет активной миссии. Сначала создайте миссию командой new-mission.")
            data = self._mission_row(mission)
            if data["paused"]:
                raise StateError("Процесс приостановлен. Возобновите его командой resume.")
            stage = data["stage"]
            if stage == STAGE_MISSION_PROPOSAL:
                return prompts.mission_proposal_prompt(project, data["id"])
            if stage in (STAGE_AWAITING_EXECUTOR, STAGE_AWAITING_AUDITOR, STAGE_AWAITING_CLARIFICATION):
                card = data["cards"][data["current_card_index"]]
                if stage == STAGE_AWAITING_EXECUTOR:
                    return prompts.executor_prompt(project, data, card)
                if stage == STAGE_AWAITING_AUDITOR:
                    return prompts.auditor_prompt(project, data, card, data["pending_sha"])
                return prompts.clarification_prompt(project, data, card, data["clarification_question"] or "")
            if stage == STAGE_AWAITING_FINAL:
                return prompts.final_acceptance_prompt(project, data)
            raise StateError(f"Неизвестная стадия: {stage}")
        finally:
            conn.close()

    # --- приём результатов ----------------------------------------------------

    def apply_result(self, payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValidationError("Результат должен быть JSON-объектом.")
        result_type = payload.get("type")
        if not isinstance(result_type, str) or not result_type:
            raise ValidationError("Поле type: ожидается непустая строка.")
        fingerprint = _fingerprint(payload)
        with self._write_transaction() as conn:
            # Идемпотентность: повторная вставка не применяет переход дважды.
            pid_for_lookup = payload.get("project_id")
            if isinstance(pid_for_lookup, str):
                dup = conn.execute(
                    "SELECT mission_id, result_type FROM applied_results WHERE project_id = ? AND fingerprint = ?",
                    (pid_for_lookup, fingerprint),
                ).fetchone()
                if dup is not None:
                    return {"applied": False, "duplicate": True, "type": result_type,
                            "project_id": pid_for_lookup, "mission_id": dup["mission_id"]}

            project = self._project_row(self._get_project(conn, payload.get("project_id")))
            mission_row = self._get_active_mission(conn, project["id"])
            if mission_row is None:
                raise StateError("Нет активной миссии для этого проекта.")
            mission = self._mission_row(mission_row)
            if payload.get("mission_id") != mission["id"]:
                raise ValidationError(
                    f"mission_id не совпадает с активной миссией ({mission['id']}). Состояние не изменено."
                )
            if mission["paused"]:
                raise StateError("Процесс приостановлен; результаты не принимаются до resume.")
            stage = mission["stage"]
            expected = {
                STAGE_MISSION_PROPOSAL: "mission_proposal",
                STAGE_AWAITING_EXECUTOR: "executor_result",
                STAGE_AWAITING_AUDITOR: "auditor_result",
                STAGE_AWAITING_CLARIFICATION: "clarification_answer",
                STAGE_AWAITING_FINAL: "final_acceptance",
            }.get(stage)
            if expected is None or result_type != expected:
                raise StateError(
                    f"На стадии {stage} ожидается результат типа {expected!r}, получен {result_type!r}. "
                    "Состояние не изменено."
                )

            if stage == STAGE_MISSION_PROPOSAL:
                self._apply_mission_proposal(conn, project, mission, payload)
            elif stage == STAGE_AWAITING_EXECUTOR:
                self._apply_executor(conn, project, mission, payload)
            elif stage == STAGE_AWAITING_AUDITOR:
                self._apply_auditor(conn, project, mission, payload)
            elif stage == STAGE_AWAITING_CLARIFICATION:
                self._apply_clarification(conn, project, mission, payload)
            elif stage == STAGE_AWAITING_FINAL:
                self._apply_final(conn, project, mission, payload)

            conn.execute(
                "INSERT INTO applied_results (project_id, mission_id, result_type, fingerprint, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (project["id"], mission["id"], result_type, fingerprint, _now()),
            )
            updated = self._mission_row(
                conn.execute("SELECT * FROM missions WHERE id = ?", (mission["id"],)).fetchone()
            )
            return {"applied": True, "duplicate": False, "type": result_type,
                    "project_id": project["id"], "mission_id": mission["id"],
                    "stage": updated["stage"], "attempt": updated["attempt"]}

    # --- обработчики стадий ---------------------------------------------------

    @staticmethod
    def _update_mission(conn: sqlite3.Connection, mission_id: str, **fields: Any) -> None:
        assignments = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE missions SET {assignments}, updated_at = ? WHERE id = ?",
                     (*fields.values(), _now(), mission_id))

    def _apply_mission_proposal(self, conn, project, mission, payload) -> None:
        _require_keys(payload, {"type", "project_id", "mission_id", "goal", "cards"},
                      {"type", "project_id", "mission_id", "goal", "cards"}, "mission_proposal")
        goal = _require_str(payload["goal"], "goal")
        raw_cards = payload["cards"]
        if not isinstance(raw_cards, list) or not raw_cards:
            raise ValidationError("cards: ожидается непустой список карточек")
        cards = [_validate_card(c, i) for i, c in enumerate(raw_cards)]
        ids = [c["id"] for c in cards]
        if len(set(ids)) != len(ids):
            raise ValidationError("cards: id карточек должны быть уникальными")
        self._update_mission(conn, mission["id"], goal=goal,
                             cards_json=json.dumps(cards, ensure_ascii=False),
                             stage=STAGE_AWAITING_EXECUTOR)
        self._insert_event(conn, project_id=project["id"], mission_id=mission["id"],
                           event_type="mission_proposal_applied", stage_from=mission["stage"],
                           stage_to=STAGE_AWAITING_EXECUTOR, details={"goal": goal, "cards": ids})

    def _current_card(self, mission: dict[str, Any]) -> dict[str, Any]:
        return mission["cards"][mission["current_card_index"]]

    def _check_card_attempt(self, mission: dict[str, Any], card: dict[str, Any], payload: dict[str, Any]) -> None:
        if payload.get("card_id") != card["id"]:
            raise ValidationError(f"card_id не совпадает с текущей карточкой ({card['id']}).")
        attempt = _require_int(payload.get("attempt"), "attempt")
        if attempt != mission["attempt"]:
            raise ValidationError(f"attempt не совпадает с текущей попыткой ({mission['attempt']}).")

    def _apply_executor(self, conn, project, mission, payload) -> None:
        _require_keys(payload, {"type", "project_id", "mission_id", "card_id", "attempt", "summary", "files_changed"},
                      {"type", "project_id", "mission_id", "card_id", "attempt", "summary", "files_changed", "sha"},
                      "executor_result")
        card = self._current_card(mission)
        self._check_card_attempt(mission, card, payload)
        summary = _require_str(payload["summary"], "summary")
        files = _require_str_list(payload["files_changed"], "files_changed", allow_empty=True)
        sha = None
        if card["code_change"]:
            if "sha" not in payload:
                raise ValidationError("sha: для карточки с изменениями кода обязателен полный SHA")
            sha = _normalize_sha(payload["sha"])
        elif payload.get("sha") is not None:
            raise ValidationError("sha: для карточки без изменений кода поле sha должно отсутствовать или быть null")
        self._update_mission(conn, mission["id"], stage=STAGE_AWAITING_AUDITOR,
                             pending_sha=sha, pending_summary=summary,
                             pending_files_json=json.dumps(files, ensure_ascii=False))
        self._insert_event(conn, project_id=project["id"], mission_id=mission["id"],
                           event_type="executor_result_applied", stage_from=mission["stage"],
                           stage_to=STAGE_AWAITING_AUDITOR,
                           details={"card_id": card["id"], "attempt": mission["attempt"], "sha": sha})

    def _apply_auditor(self, conn, project, mission, payload) -> None:
        _require_keys(payload, {"type", "project_id", "mission_id", "card_id", "attempt", "verdict", "remarks",
                                "critical_security_issues"},
                      {"type", "project_id", "mission_id", "card_id", "attempt", "verdict", "remarks",
                       "critical_security_issues", "sha", "clarification_question"}, "auditor_result")
        card = self._current_card(mission)
        self._check_card_attempt(mission, card, payload)
        verdict = payload["verdict"]
        if verdict not in ("pass", "rework", "clarification"):
            raise ValidationError("verdict: ожидается pass, rework или clarification")
        remarks = _require_str_list(payload["remarks"], "remarks", allow_empty=True)
        critical = _require_str_list(payload["critical_security_issues"], "critical_security_issues",
                                     allow_empty=True)
        if verdict == "clarification":
            question = _require_str(payload.get("clarification_question"), "clarification_question")
        else:
            if payload.get("clarification_question") is not None:
                raise ValidationError("clarification_question: допускается только при verdict=clarification")
            question = None
        if card["code_change"]:
            if "sha" not in payload:
                raise ValidationError("sha: для карточки с изменениями кода обязателен полный SHA")
            sha = _normalize_sha(payload["sha"])
            if sha != mission["pending_sha"]:
                raise ValidationError(
                    f"sha аудитора ({sha}) не совпадает с SHA, переданным аудитору ({mission['pending_sha']})."
                )
        elif payload.get("sha") is not None:
            raise ValidationError("sha: для карточки без изменений кода поле sha должно отсутствовать или быть null")
            sha = None
        else:
            sha = None
        if verdict == "pass" and critical:
            raise ValidationError(
                "verdict=pass отклонён: заявлены новые критичные проблемы безопасности. "
                "Используйте rework или clarification."
            )
        if verdict == "rework" and not remarks:
            raise ValidationError("rework требует непустой список конкретных замечаний (remarks).")

        if verdict == "pass":
            accepted = list(mission["accepted_cards"])
            accepted.append({"card_id": card["id"], "attempt": mission["attempt"], "sha": sha})
            if mission["current_card_index"] + 1 < len(mission["cards"]):
                self._update_mission(
                    conn, mission["id"], stage=STAGE_AWAITING_EXECUTOR,
                    current_card_index=mission["current_card_index"] + 1, attempt=1,
                    pending_sha=None, pending_summary=None, pending_files_json=None,
                    accepted_cards_json=json.dumps(accepted, ensure_ascii=False))
                new_stage = STAGE_AWAITING_EXECUTOR
            else:
                self._update_mission(
                    conn, mission["id"], stage=STAGE_AWAITING_FINAL,
                    pending_sha=None, pending_summary=None, pending_files_json=None,
                    accepted_cards_json=json.dumps(accepted, ensure_ascii=False))
                new_stage = STAGE_AWAITING_FINAL
            self._insert_event(conn, project_id=project["id"], mission_id=mission["id"],
                               event_type="auditor_pass", stage_from=mission["stage"], stage_to=new_stage,
                               details={"card_id": card["id"], "attempt": mission["attempt"], "sha": sha})
        elif verdict == "rework":
            if mission["attempt"] >= MAX_ATTEMPTS:
                self._update_mission(conn, mission["id"], status="stopped", stage=STAGE_STOPPED,
                                     pending_sha=None, pending_summary=None, pending_files_json=None)
                new_stage = STAGE_STOPPED
            else:
                self._update_mission(conn, mission["id"], stage=STAGE_AWAITING_EXECUTOR,
                                     attempt=mission["attempt"] + 1,
                                     pending_sha=None, pending_summary=None, pending_files_json=None)
                new_stage = STAGE_AWAITING_EXECUTOR
            self._insert_event(conn, project_id=project["id"], mission_id=mission["id"],
                               event_type="auditor_rework", stage_from=mission["stage"], stage_to=new_stage,
                               details={"card_id": card["id"], "attempt": mission["attempt"],
                                        "remarks": remarks})
        else:  # clarification — явный переход к Reviewer, не pass и не rework
            self._update_mission(conn, mission["id"], stage=STAGE_AWAITING_CLARIFICATION,
                                 clarification_question=question)
            self._insert_event(conn, project_id=project["id"], mission_id=mission["id"],
                               event_type="auditor_clarification", stage_from=mission["stage"],
                               stage_to=STAGE_AWAITING_CLARIFICATION,
                               details={"card_id": card["id"], "attempt": mission["attempt"],
                                        "question": question})

    def _apply_clarification(self, conn, project, mission, payload) -> None:
        _require_keys(payload, {"type", "project_id", "mission_id", "card_id", "attempt", "answer"},
                      {"type", "project_id", "mission_id", "card_id", "attempt", "answer"},
                      "clarification_answer")
        card = self._current_card(mission)
        self._check_card_attempt(mission, card, payload)
        answer = _require_str(payload["answer"], "answer")
        # Возврат к Executor с той же карточкой и той же попыткой: разъяснение
        # не засчитывается как pass и не тратит попытку.
        self._update_mission(conn, mission["id"], stage=STAGE_AWAITING_EXECUTOR,
                             pending_sha=None, pending_summary=None, pending_files_json=None,
                             clarification_question=None)
        self._insert_event(conn, project_id=project["id"], mission_id=mission["id"],
                           event_type="clarification_answer_applied", stage_from=mission["stage"],
                           stage_to=STAGE_AWAITING_EXECUTOR,
                           details={"card_id": card["id"], "attempt": mission["attempt"], "answer": answer})

    def _apply_final(self, conn, project, mission, payload) -> None:
        _require_keys(payload, {"type", "project_id", "mission_id", "decision", "remarks"},
                      {"type", "project_id", "mission_id", "decision", "remarks"}, "final_acceptance")
        decision = payload["decision"]
        if decision not in ("accept", "reject"):
            raise ValidationError("decision: ожидается accept или reject")
        remarks = _require_str_list(payload["remarks"], "remarks", allow_empty=(decision == "accept"))
        if decision == "accept":
            self._update_mission(conn, mission["id"], status="completed", stage=STAGE_COMPLETED)
            new_stage = STAGE_COMPLETED
        else:
            # Отклонение останавливает процесс и ждёт владельца; следующей
            # миссии автоматически не начинается.
            self._update_mission(conn, mission["id"], status="stopped", stage=STAGE_STOPPED)
            new_stage = STAGE_STOPPED
        self._insert_event(conn, project_id=project["id"], mission_id=mission["id"],
                           event_type="final_acceptance_applied", stage_from=mission["stage"],
                           stage_to=new_stage, details={"decision": decision, "remarks": remarks})
