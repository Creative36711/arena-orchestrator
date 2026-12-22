"""Операции владельца: проекты, миссии и приём ответов агентов.

Каждая операция — одна транзакция SQLite: переход, полный ответ и событие
сохраняются вместе либо не сохраняются вовсе. Ответ агента — только данные:
он проверяется и хранится как текст и никогда не выполняется.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, Iterable

from . import process
from .answers import fingerprint, read_envelope
from .database import BUSY_TIMEOUT_MS, now, transaction
from .errors import StateError, ValidationError
from .process import Transition
from .prompts import build_prompt
from .validation import require_id, require_line, require_sha, require_text

MAX_HISTORY_LIMIT = 100_000
_CARD_STAGES = (process.EXECUTOR, process.AUDITOR, process.CLARIFICATION)


class Store:
    """Состояние процесса в одном файле SQLite. Файл создаёт ``database.initialize``."""

    def __init__(self, path: str | Path, *, busy_timeout_ms: int = BUSY_TIMEOUT_MS) -> None:
        self.path = Path(path)
        self.busy_timeout_ms = busy_timeout_ms

    def _read(self) -> AbstractContextManager[sqlite3.Connection]:
        return transaction(self.path, "DEFERRED", self.busy_timeout_ms)

    def _write(self) -> AbstractContextManager[sqlite3.Connection]:
        return transaction(self.path, "IMMEDIATE", self.busy_timeout_ms)

    # --- проекты ------------------------------------------------------------------------

    def create_project(self, name: str, repo_url: str, project_id: str | None = None) -> dict[str, Any]:
        project = {
            "id": uuid.uuid4().hex if project_id is None else require_id(project_id, "id проекта"),
            "name": require_line(name, "name"),
            "repo_url": require_line(repo_url, "repo"),
        }
        with self._write() as conn:
            others = conn.execute("SELECT id, repo_url FROM projects ORDER BY created_at, id").fetchall()
            if any(other["id"] == project["id"] for other in others):
                raise ValidationError(f"Проект с id {project['id']} уже существует.")
            conn.execute("INSERT INTO projects (id, name, repo_url, created_at) VALUES (?, ?, ?, ?)",
                         (*project.values(), now()))
            _add_event(conn, project["id"], None, "project_created",
                       details={"name": project["name"], "repo_url": project["repo_url"]})
        same = [other["id"] for other in others if _same_repo(other["repo_url"], project["repo_url"])]
        if same:
            project["warning"] = (
                f"Этот репозиторий уже указан у проекта: {', '.join(same)}. "
                "Если проект создан повторно по ошибке, работайте с прежним."
            )
        return project

    def list_projects(self) -> list[dict[str, Any]]:
        with self._read() as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM projects ORDER BY created_at, id")]

    def get_project(self, project_id: str) -> dict[str, Any]:
        with self._read() as conn:
            return _project(conn, project_id)

    def select_project(self, project_id: str) -> dict[str, Any]:
        """Выбрать проект по умолчанию — только для команд чтения."""
        with self._write() as conn:
            project = _project(conn, project_id)
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('selected_project_id', ?)",
                         (project_id,))
            return project

    def get_selected_project_id(self) -> str | None:
        with self._read() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = 'selected_project_id'").fetchone()
            return row["value"] if row else None

    # --- миссии ---------------------------------------------------------------------------

    def new_mission(self, project_id: str, goal: str, base_sha: str,
                    mission_id: str | None = None) -> dict[str, Any]:
        goal = require_text(goal, "goal")
        base_sha = require_sha(base_sha, "base-sha")
        mission_id = uuid.uuid4().hex if mission_id is None else require_id(mission_id, "id миссии")
        with self._write() as conn:
            _project(conn, project_id)
            active = _active_mission(conn, project_id)
            if active is not None:
                raise StateError(
                    f"У проекта уже есть активная миссия {active['id']}. Завершите её или остановите "
                    "командой stop с причиной: история сохранится."
                )
            if conn.execute("SELECT 1 FROM missions WHERE id = ?", (mission_id,)).fetchone():
                raise ValidationError(f"Миссия с id {mission_id} уже существует.")
            conn.execute(
                "INSERT INTO missions (id, project_id, owner_goal, base_sha, status, stage, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, 'active', ?, ?, ?)",
                (mission_id, project_id, goal, base_sha, process.PROPOSAL, now(), now()))
            step_id = _open_step(conn, project_id, mission_id, process.PROPOSAL)
            _add_event(conn, project_id, mission_id, "mission_started", stage_to=process.PROPOSAL,
                       details={"goal": goal, "base_sha": base_sha, "next_step_id": step_id})
            return _position(conn, mission_id)

    def stop_mission(self, project_id: str, reason: str) -> dict[str, Any]:
        """Остановить активную миссию по решению владельца. История сохраняется."""
        reason = require_text(reason, "reason")
        with self._write() as conn:
            mission = _require_active_mission(conn, project_id)
            cancelled = conn.execute("SELECT id FROM steps WHERE mission_id = ? AND status = 'open'",
                                     (mission["id"],)).fetchone()
            conn.execute("UPDATE steps SET status = 'cancelled', closed_at = ? WHERE mission_id = ?"
                         " AND status = 'open'", (now(), mission["id"]))
            _update_mission(conn, mission["id"], status="stopped", stage=process.STOPPED, paused=0,
                            stop_kind="owner", stop_reason=reason)
            _add_event(conn, project_id, mission["id"], "stopped_by_owner", mission["stage"], process.STOPPED,
                       {"reason": reason, "cancelled_step_id": cancelled["id"] if cancelled else None})
            return _position(conn, mission["id"])

    def pause(self, project_id: str) -> dict[str, Any]:
        return self._set_paused(project_id, True)

    def resume(self, project_id: str) -> dict[str, Any]:
        return self._set_paused(project_id, False)

    def _set_paused(self, project_id: str, paused: bool) -> dict[str, Any]:
        """Шаг не меняется: ответ на уже выданный промпт подойдёт и после паузы."""
        with self._write() as conn:
            mission = _require_active_mission(conn, project_id)
            if bool(mission["paused"]) == paused:
                raise StateError("Миссия уже приостановлена." if paused else "Миссия не приостановлена.")
            _update_mission(conn, mission["id"], paused=int(paused))
            _add_event(conn, project_id, mission["id"], "paused" if paused else "resumed",
                       mission["stage"], mission["stage"])
            return _position(conn, mission["id"])

    def status(self, project_id: str) -> dict[str, Any]:
        """Активная миссия проекта, а если её нет — последняя, и все критичные проблемы проекта."""
        with self._read() as conn:
            project = _project(conn, project_id)
            mission = _active_mission(conn, project_id) or conn.execute(
                "SELECT * FROM missions WHERE project_id = ? ORDER BY rowid DESC LIMIT 1", (project_id,)).fetchone()
            issues = sorted(_load_issues(conn, "project_id = ?", project_id),
                            key=lambda issue: issue["status"] != "open")
            if mission is None:
                return {"project": project, "mission": None, "security_issues": issues,
                        "next_action": "Миссий ещё не было. Первую начинает владелец командой new-mission."}
            position = _position(conn, mission["id"])
            next_action = position.pop("next_action")
            return {"project": project, "mission": {**position, **_progress(conn, mission)},
                    "security_issues": issues, "next_action": next_action}

    def history(self, project_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """События проекта, новые сверху, с полным текстом принятых ответов."""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_HISTORY_LIMIT:
            raise ValidationError(f"limit: ожидается целое число от 1 до {MAX_HISTORY_LIMIT}")
        with self._read() as conn:
            _project(conn, project_id)
            rows = conn.execute(
                "SELECT events.*, answers.payload_json FROM events"
                " LEFT JOIN answers ON answers.step_id = events.answer_step_id"
                " WHERE events.project_id = ? ORDER BY events.id DESC LIMIT ?", (project_id, limit))
            return [{
                "id": row["id"],
                "created_at": row["created_at"],
                "mission_id": row["mission_id"],
                "event_type": row["event_type"],
                "stage_from": row["stage_from"],
                "stage_to": row["stage_to"],
                "details": json.loads(row["details_json"]),
                "answer": json.loads(row["payload_json"]) if row["payload_json"] else None,
            } for row in rows]

    # --- промпт и ответ ---------------------------------------------------------------------

    def next_prompt(self, project_id: str) -> str:
        """Промпт текущего шага. Повторный вызов вернёт тот же шаг и тот же текст."""
        with self._read() as conn:
            mission = _require_active_mission(conn, project_id)
            if mission["paused"]:
                raise StateError("Процесс приостановлен. Продолжите его командой resume.")
            step = conn.execute("SELECT * FROM steps WHERE mission_id = ? AND status = 'open'",
                                (mission["id"],)).fetchone()
            if step is None:
                raise StateError(
                    f"У миссии {mission['id']} нет открытого шага: вероятно, после migrate базу изменяла "
                    "версия 0.1.0. Остановите миссию командой stop и начните новую."
                )
            return build_prompt(_view(conn, mission, step))

    def apply_result(self, payload: Any) -> dict[str, Any]:
        """Принять ответ агента на открытый шаг.

        Проверка шага и переход выполняются в одной транзакции, поэтому из двух
        одновременных ответов на один шаг принят будет ровно один.
        """
        envelope = read_envelope(payload)
        with self._write() as conn:
            step = conn.execute("SELECT * FROM steps WHERE id = ?", (envelope["step_id"],)).fetchone()
            if step is None:
                raise StateError(
                    "step_id: такого шага в этой базе нет. Проверьте --db и то, что агент скопировал "
                    "step_id из промпта без изменений."
                )
            for field in ("project_id", "mission_id"):
                if envelope[field] != step[field]:
                    raise ValidationError(f"{field}: не совпадает с шагом {step['id']}; ожидается {step[field]}")
            mission = conn.execute("SELECT * FROM missions WHERE id = ?", (step["mission_id"],)).fetchone()
            if step["status"] != "open":
                return _repeat_of_closed_step(conn, step, payload)
            if mission["paused"]:
                raise StateError(
                    "Процесс приостановлен, ответ не применён. После resume этот же ответ можно применить: "
                    "шаг остаётся открытым."
                )
            expected = process.EXPECTED_ANSWER[step["stage"]]
            if envelope["type"] != expected:
                raise StateError(f"type: на шаге {step['id']} ожидается ответ {expected}, а не {envelope['type']}")
            view = _view(conn, mission, step)
            return _advance(conn, view, process.decide(view, payload), payload)


# --- переходы ---------------------------------------------------------------------------------

def _repeat_of_closed_step(conn: sqlite3.Connection, step: sqlite3.Row, payload: dict[str, Any]) -> dict[str, Any]:
    """Ответ на закрытый шаг: повтор принятого — дубликат, всё остальное — отказ."""
    accepted = conn.execute("SELECT fingerprint FROM answers WHERE step_id = ?", (step["id"],)).fetchone()
    if accepted and accepted["fingerprint"] == fingerprint(payload):
        return {
            "applied": False,
            "duplicate": True,
            "message": f"Повтор: этот ответ уже принят на шаге {step['id']}. Нового перехода нет, "
                       "состояние не изменилось.",
            **_position(conn, step["mission_id"]),
        }
    current = _position(conn, step["mission_id"])
    how = "отменён остановкой миссии" if step["status"] == "cancelled" else "уже закрыт другим ответом"
    now_at = f"Текущий шаг — {current['step_id']}." if current["step_id"] else "Открытых шагов у миссии нет."
    raise StateError(f"Ответ устарел и не применён: шаг {step['id']} {how}. {now_at} {current['next_action']}")


def _advance(conn: sqlite3.Connection, view: dict[str, Any], transition: Transition,
             payload: dict[str, Any]) -> dict[str, Any]:
    """Записать принятый ответ и всё, что из него следует."""
    project_id, mission_id, step = view["project"]["id"], view["mission"]["id"], view["step"]
    conn.execute("INSERT INTO answers (step_id, fingerprint, payload_json, created_at) VALUES (?, ?, ?, ?)",
                 (step["id"], fingerprint(payload), json.dumps(payload, ensure_ascii=False), now()))
    conn.execute("UPDATE steps SET status = 'answered', closed_at = ? WHERE id = ?", (now(), step["id"]))

    opened = [_open_issue(conn, view, description) for description in transition.opened_issues]
    for issue_id, basis in transition.closed_issues.items():
        conn.execute(
            "UPDATE security_issues SET status = 'closed', closed_step_id = ?, closed_sha = ?, closed_basis = ?,"
            " closed_at = ? WHERE project_id = ? AND number = ?",
            (step["id"], view["result"]["sha"], basis, now(), project_id, _issue_number(issue_id)))

    changes: dict[str, Any] = {
        "stage": transition.stage,
        "status": {process.COMPLETED: "completed", process.STOPPED: "stopped"}.get(transition.stage, "active"),
        "current_card_index": transition.card_index,
        "attempt": transition.attempt,
        "clarifications_used": transition.clarifications_used,
        "stop_kind": transition.stop_kind,
        "stop_reason": transition.stop_reason,
    }
    if transition.proposal:
        changes["goal"] = transition.proposal["goal"]
        changes["cards_json"] = json.dumps(transition.proposal["cards"], ensure_ascii=False)
    _update_mission(conn, mission_id, **{name: value for name, value in changes.items() if value is not None})

    next_step_id = None
    if transition.stage in process.EXPECTED_ANSWER:
        mission = conn.execute("SELECT * FROM missions WHERE id = ?", (mission_id,)).fetchone()
        on_card = transition.stage in _CARD_STAGES
        next_step_id = _open_step(
            conn, project_id, mission_id, transition.stage,
            card_index=mission["current_card_index"] if on_card else None,
            attempt=mission["attempt"] if on_card else None,
            audited_step_id=transition.audited_step_id)

    details = {**transition.details, "opened_security_issues": opened,
               "closed_security_issues": list(transition.closed_issues), "next_step_id": next_step_id}
    if transition.stop_kind:
        details.update(stop_kind=transition.stop_kind, stop_reason=transition.stop_reason)
    _add_event(conn, project_id, mission_id, transition.event, step["stage"], transition.stage, details,
               answer_step_id=step["id"])
    return {
        "applied": True,
        "duplicate": False,
        "message": f"Ответ принят на шаге {step['id']}.",
        **({"warning": transition.warning} if transition.warning else {}),
        "opened_security_issues": opened,
        "closed_security_issues": list(transition.closed_issues),
        **_position(conn, mission_id),
    }


def _open_step(conn: sqlite3.Connection, project_id: str, mission_id: str, stage: str, *,
               card_index: int | None = None, attempt: int | None = None,
               audited_step_id: str | None = None) -> str:
    number = conn.execute("SELECT COUNT(*) FROM steps WHERE mission_id = ?", (mission_id,)).fetchone()[0] + 1
    step_id = f"step-{number}-{uuid.uuid4().hex[:16]}"
    conn.execute(
        "INSERT INTO steps (id, project_id, mission_id, number, stage, card_index, attempt, audited_step_id,"
        " status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)",
        (step_id, project_id, mission_id, number, stage, card_index, attempt, audited_step_id, now()))
    return step_id


def _open_issue(conn: sqlite3.Connection, view: dict[str, Any], description: str) -> str:
    project_id = view["project"]["id"]
    number = conn.execute("SELECT COUNT(*) FROM security_issues WHERE project_id = ?",
                          (project_id,)).fetchone()[0] + 1
    card_id = view["current"]["card"]["id"] if view["current"] else None
    # Аудитор смотрит один результат, итоговая приёмка — принятые результаты всех карточек.
    checked = [view["result"]] if view["result"] else [record["accepted"] for record in view["cards"]]
    conn.execute(
        "INSERT INTO security_issues (project_id, number, mission_id, card_id, description, opened_step_id,"
        " opened_sha, opened_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (project_id, number, view["mission"]["id"], card_id, description, view["step"]["id"], _code_sha(checked),
         now()))
    return f"sec-{number}"


def _issue_number(issue_id: str) -> int:
    return int(issue_id.removeprefix("sec-"))


def _update_mission(conn: sqlite3.Connection, mission_id: str, **changes: Any) -> None:
    changes["updated_at"] = now()
    assignments = ", ".join(f"{name} = ?" for name in changes)
    conn.execute(f"UPDATE missions SET {assignments} WHERE id = ?", (*changes.values(), mission_id))


def _add_event(conn: sqlite3.Connection, project_id: str, mission_id: str | None, event_type: str,
               stage_from: str | None = None, stage_to: str | None = None,
               details: dict[str, Any] | None = None, answer_step_id: str | None = None) -> None:
    conn.execute(
        "INSERT INTO events (project_id, mission_id, event_type, stage_from, stage_to, details_json, created_at,"
        " answer_step_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (project_id, mission_id, event_type, stage_from, stage_to,
         json.dumps(details or {}, ensure_ascii=False), now(), answer_step_id))


# --- чтение состояния ----------------------------------------------------------------------------

def _project(conn: sqlite3.Connection, project_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if row is None:
        raise ValidationError("Проект с таким id не найден. Список проектов: команда project-list.")
    return dict(row)


def _active_mission(conn: sqlite3.Connection, project_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM missions WHERE project_id = ? AND status = 'active'",
                        (project_id,)).fetchone()


def _require_active_mission(conn: sqlite3.Connection, project_id: str) -> sqlite3.Row:
    _project(conn, project_id)
    mission = _active_mission(conn, project_id)
    if mission is None:
        raise StateError("У проекта нет активной миссии. Новую начинает владелец командой new-mission.")
    return mission


def _position(conn: sqlite3.Connection, mission_id: str) -> dict[str, Any]:
    """Где сейчас миссия и что делать дальше."""
    mission = conn.execute("SELECT * FROM missions WHERE id = ?", (mission_id,)).fetchone()
    step = conn.execute("SELECT id FROM steps WHERE mission_id = ? AND status = 'open'", (mission_id,)).fetchone()
    # Пауза есть только у активной миссии. Метка у законченной не должна звать к resume: он ей откажет.
    paused = bool(mission["paused"]) and mission["status"] == "active"
    position = {
        "project_id": mission["project_id"],
        "mission_id": mission_id,
        "status": mission["status"],
        "stage": mission["stage"],
        "paused": paused,
        "step_id": step["id"] if step else None,
    }
    if mission["stop_kind"]:
        position.update(stop_kind=mission["stop_kind"], stop_reason=mission["stop_reason"])
    position["next_action"] = process.next_action(mission["stage"], paused)
    return position


def _progress(conn: sqlite3.Connection, mission: sqlite3.Row) -> dict[str, Any]:
    """Подробности миссии для команды status."""
    summary = {"owner_goal": mission["owner_goal"], "goal": mission["goal"], "base_sha": mission["base_sha"]}
    if mission["base_sha"] is None:
        return {**summary, "note": "Миссия версии 0.1.0: ход карточек сохранился только в history."}
    records, _, result_sha = _replay(conn, mission)
    progress = {**summary, "result_sha": result_sha, "cards": [
        {"id": record["card"]["id"], "title": record["card"]["title"], "base_sha": record["base_sha"],
         "accepted": record["accepted"] is not None,
         "accepted_sha": record["accepted"]["sha"] if record["accepted"] else None}
        for record in records
    ]}
    if mission["stage"] in _CARD_STAGES:
        progress["current_card"] = {
            "id": records[mission["current_card_index"]]["card"]["id"],
            "attempt": f"{mission['attempt']} из {process.MAX_ATTEMPTS}",
            "clarifications": f"{mission['clarifications_used']} из {process.MAX_CLARIFICATIONS}",
        }
    return progress


def _view(conn: sqlite3.Connection, mission: sqlite3.Row, step: sqlite3.Row) -> dict[str, Any]:
    """Всё, что нужно для промпта и проверки ответа на шаг."""
    records, results, result_sha = _replay(conn, mission)
    return {
        "project": _project(conn, mission["project_id"]),
        "mission": {**{name: mission[name] for name in
                       ("id", "owner_goal", "goal", "base_sha", "clarifications_used")},
                    "result_sha": result_sha},
        "step": {name: step[name] for name in ("id", "stage", "attempt", "audited_step_id")},
        "cards": records,
        "current": None if step["card_index"] is None else records[step["card_index"]],
        "result": results.get(step["audited_step_id"]),
        "open_issues": _load_issues(conn, "project_id = ? AND status = 'open'", mission["project_id"]),
        "closed_issues": _load_issues(conn, "project_id = ? AND status = 'closed'", mission["project_id"]),
    }


def _load_issues(conn: sqlite3.Connection, condition: str, value: str) -> list[dict[str, Any]]:
    issues = []
    for row in conn.execute(f"SELECT * FROM security_issues WHERE {condition} ORDER BY number", (value,)):
        issue = {"id": f"sec-{row['number']}", **{name: row[name] for name in row.keys()
                                                  if name not in ("project_id", "number")}}
        issue["opened_sha"], issue["opened_context"] = _checked_at(conn, row["opened_step_id"])
        issue["closed_sha"], issue["closed_context"] = (
            _checked_at(conn, row["closed_step_id"]) if row["closed_step_id"] else (None, None))
        issues.append(issue)
    return issues


def _checked_at(conn: sqlite3.Connection, step_id: str) -> tuple[str | None, str]:
    """Что проверяли на шаге: SHA кода и описание — где именно и результаты каких шагов."""
    event = conn.execute("SELECT mission_id, stage_from, details_json FROM events WHERE answer_step_id = ?",
                         (step_id,)).fetchone()
    role, checks = "проверка", [event]
    if event["stage_from"] == process.FINAL:
        role = "итоговая приёмка"
        checks = conn.execute("SELECT details_json FROM events WHERE mission_id = ? AND event_type = 'auditor_pass'"
                              " ORDER BY id", (event["mission_id"],)).fetchall()
    results = [json.loads(check["details_json"]) for check in checks]
    described = "; ".join(
        f"карточка {result['card_id']}, попытка {result['attempt']} — "
        f"{'SHA ' + result['sha'] if result['sha'] else 'текст'} из шага {result['audited_step_id']}"
        for result in results)
    return _code_sha(results), f"миссия {event['mission_id']}, {role} на шаге {step_id}: {described}"


def _code_sha(results: list[dict[str, Any]]) -> str | None:
    """SHA проверенного кода. Если проверяли и текст, SHA не указал бы, где искать проблему: ``None``."""
    return results[-1]["sha"] if all(result["sha"] for result in results) else None


def _replay(conn: sqlite3.Connection,
            mission: sqlite3.Row) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], str]:
    """Восстановить ход карточек из принятых ответов.

    Возвращает карточки с их историей, результаты исполнителя по id шага и
    итоговый SHA миссии. Ответы не изменяются, поэтому вид карточки всегда
    соответствует истории.
    """
    cards = json.loads(mission["cards_json"]) if mission["cards_json"] else []
    records = [{"card": card, "number": number, "total": len(cards), "remarks": [], "rejected": [],
                "clarifications": [], "accepted": None} for number, card in enumerate(cards, start=1)]
    results: dict[str, dict[str, Any]] = {}
    for step in _answered_card_steps(conn, mission["id"]):
        record, payload = records[step["card_index"]], json.loads(step["payload_json"])
        if step["stage"] == process.EXECUTOR:
            sha = payload.get("sha")
            results[step["id"]] = {"attempt": step["attempt"], "sha": sha.lower() if sha else None,
                                   "branch": payload.get("branch"), "pushed": payload.get("pushed"),
                                   "text": payload.get("result_text")}
        elif step["stage"] == process.CLARIFICATION:
            record["clarifications"][-1]["answer"] = payload["answer"]
        else:
            _replay_audit(record, results[step["audited_step_id"]], step, payload)

    sha, card_id = mission["base_sha"], None
    for record in records:
        record.update(base_sha=sha, base_card_id=card_id)
        if record["accepted"] and record["accepted"]["sha"]:
            sha, card_id = record["accepted"]["sha"], record["card"]["id"]
    return records, results, sha


def _answered_card_steps(conn: sqlite3.Connection, mission_id: str) -> Iterable[sqlite3.Row]:
    return conn.execute(
        "SELECT steps.*, answers.payload_json FROM steps JOIN answers ON answers.step_id = steps.id"
        " WHERE steps.mission_id = ? AND steps.card_index IS NOT NULL ORDER BY steps.number", (mission_id,))


def _replay_audit(record: dict[str, Any], result: dict[str, Any], step: sqlite3.Row,
                  payload: dict[str, Any]) -> None:
    if payload["verdict"] == "pass":
        record["accepted"] = {
            **result,
            "audit_step_id": step["id"],
            "criteria_results": payload["criteria_results"],
            "resolved_remarks": {item["id"]: item["basis"] for item in payload["resolved_remarks"]},
            "notes": payload["remarks"],
        }
        return
    # Замечания из rework и clarification нумеруются по порядку внутри карточки.
    first = len(record["remarks"]) + 1
    record["remarks"] += [{"id": f"remark-{number}", "attempt": step["attempt"], "text": text}
                          for number, text in enumerate(payload["remarks"], start=first)]
    if payload["verdict"] == "rework":
        record["rejected"].append({**result, "criteria_results": payload["criteria_results"]})
    else:
        record["clarifications"].append({"question": payload["clarification_question"], "answer": None})


def _same_repo(first: str, second: str) -> bool:
    def normalized(url: str) -> str:
        return url.strip().rstrip("/").removesuffix(".git").casefold()
    return normalized(first) == normalized(second)
