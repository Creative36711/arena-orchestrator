"""Операции владельца: проекты, миссии и приём ответов агентов.

Каждая операция — одна транзакция SQLite: переход, полный ответ и событие
сохраняются вместе либо не сохраняются вовсе. Ответ агента — только данные:
он проверяется и хранится как текст и никогда не выполняется.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import uuid
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, Iterable

from . import process
from .answers import (BOTH, CODE, TEXT, UNCLEAR, answer_file_name, audit_checks, fingerprint,
                      read_envelope, require_criterion_coverage, require_disjoint_allowed_paths)
from .database import BUSY_TIMEOUT_MS, now, transaction
from .errors import StateError, ValidationError
from .feedback import (CRITICAL, FEEDBACK_DATA_WARNING, FEEDBACK_STATUSES, TRIAGE_DECISIONS, WISH, feedback_id,
                       feedback_owner_action, read_tool_feedback)
from .process import Transition
from .prompts import build_prompt
from .validation import (canonical_json, phase_specification, require_choice, require_id, require_line,
                       require_optional_line, require_optional_text, require_session_label, require_sha, require_text)

# Язык сгенерированных инструкций в промптах. Тексты владельцу (status, ошибки, справка)
# остаются русскими: язык промпта — не язык программы. Данные процесса не переводятся.
PROMPT_LANG = "en"

MAX_HISTORY_LIMIT = 100_000
_CARD_STAGES = (process.EXECUTOR, process.AUDITOR, process.CLARIFICATION, process.FEEDBACK)
# Поля, в которых исполнитель объясняет свою работу. Аудитору их не показывает ни промпт, ни history.
_EXPLANATIONS = ("summary", "files_changed")


def _apply_phase(conn: sqlite3.Connection, project_id: str, phase: dict[str, Any]) -> dict[str, Any]:
    """Применить спецификацию фазы в уже открытой транзакции.

    Общая функция используется и командой ``phase-create``, и применением
    proposal. Поэтому проверка идентификатора, конфликт версии гейтов,
    повторная идентичность и вытеснение открытых фаз остаются одинаковыми.
    """
    rows = conn.execute(
        "SELECT * FROM phases WHERE project_id = ? ORDER BY rowid", (project_id,)).fetchall()
    if phase["id"] is not None:
        owner = conn.execute("SELECT project_id FROM phases WHERE id = ?", (phase["id"],)).fetchone()
        if owner is not None and owner["project_id"] != project_id:
            raise StateError(f"id: фаза {phase['id']} принадлежит другому проекту.")
    # id — явная идентичность фазы; без него её имя служит ключом повтора.
    # Если идентичности нет вообще, повтор относят к текущей фазе, а не
    # создают молча новый phase с теми же гейтами версии.
    if phase["id"] is not None or phase["name_explicit"]:
        identity_rows = [
            row for row in rows
            if row["name"] == phase["name"] or (phase["id"] is not None and row["id"] == phase["id"])
        ]
    else:
        current = next((row for row in reversed(rows) if row["status"] == "open"),
                       rows[-1] if rows else None)
        identity_rows = [current] if current is not None else []
    # Отдельные фазы могут начинаться с версии 1, но одна фаза не может
    # незаметно получить другие гейты той же версии.
    same_version = [row for row in identity_rows if row["gates_version"] == phase["gates_version"]]
    if same_version:
        for row in same_version:
            if _canonical_json(_stored_gates(row["gates"])) != phase["gates_json"]:
                raise StateError(
                    f"gates_version {phase['gates_version']}: для этой фазы уже зафиксированы другие гейты. "
                    "Используйте новый gates_version или новую фазу; существующие гейты не изменены.")
        if phase["id"] is not None:
            matches = [row for row in same_version if row["id"] == phase["id"]]
            if not matches:
                raise StateError(f"id: фаза {phase['id']} уже существует с другой версией или гейтами.")
            row = matches[0]
        else:
            row = same_version[-1]
        if phase["name_explicit"] and row["name"] != phase["name"]:
            raise StateError(f"name: для этой версии уже задано название {row['name']!r}.")
        return _phase_record(conn, row)

    if phase["id"] is not None and any(row["id"] == phase["id"] for row in rows):
        raise StateError(
            f"id: фаза {phase['id']} уже существует. Для новой версии гейтов укажите новый id фазы; "
            "существующая запись не перезаписана.")
    phase_id = phase["id"] or uuid.uuid4().hex
    superseded = [row["id"] for row in rows if row["status"] == "open"]
    if superseded:
        conn.execute("UPDATE phases SET status = 'superseded' WHERE project_id = ? AND status = 'open'",
                     (project_id,))
    conn.execute(
        "INSERT INTO phases (id, project_id, name, gates, gates_version, status)"
        " VALUES (?, ?, ?, ?, ?, 'open')",
        (phase_id, project_id, phase["name"], phase["gates_json"], phase["gates_version"]))
    _add_event(conn, project_id, None, "phase_created", details={
        "phase_id": phase_id, "name": phase["name"], "gates": phase["gates"],
        "gates_version": phase["gates_version"], "superseded_phase_ids": superseded,
    })
    row = conn.execute("SELECT * FROM phases WHERE id = ?", (phase_id,)).fetchone()
    return _phase_record(conn, row)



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

    def create_project(self, name: str, repo_url: str, project_id: str | None = None, *,
                       repo_folder: str | None = None, host_name: str | None = None,
                       access_mode: str | None = None, operator_note: str | None = None) -> dict[str, Any]:
        # Контекст ПК владельца (UI-PILOT-04) необязателен: пустое значение —
        # поле не задано, и промпты проекта остаются байт-в-байт прежними.
        project = {
            "id": uuid.uuid4().hex if project_id is None else require_id(project_id, "id проекта"),
            "name": require_line(name, "name"),
            "repo_url": require_line(repo_url, "repo"),
            "repo_folder": require_optional_line(repo_folder, "repo_folder"),
            "host_name": require_optional_line(host_name, "host_name"),
            "access_mode": require_optional_line(access_mode, "access_mode"),
            "operator_note": require_optional_text(operator_note, "operator_note"),
        }
        with self._write() as conn:
            others = conn.execute("SELECT id, repo_url FROM projects ORDER BY created_at, id").fetchall()
            if any(other["id"] == project["id"] for other in others):
                raise ValidationError(f"Проект с id {project['id']} уже существует.")
            conn.execute(
                "INSERT INTO projects (id, name, repo_url, repo_folder, host_name, access_mode, operator_note, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (*project.values(), now()))
            _add_event(conn, project["id"], None, "project_created",
                       details={"name": project["name"], "repo_url": project["repo_url"]})
            # Этап 4: стандартные роли создаются автоматически для каждого нового проекта.
            # executor — все пути репозитория, audit — тесты и документация, curator — только skills/docs.
            try:
                # executor: полный доступ к коду
                conn.execute(
                    "INSERT INTO project_roles (project_id, id, role_type, allowed_paths, min_commands, built_in, created_at)"
                    " VALUES (?, ?, ?, ?, ?, 0, ?)",
                    (project["id"], "executor", "executor",
                     json.dumps(["**"], ensure_ascii=False),
                     json.dumps([], ensure_ascii=False), now()))
                # audit: доступ к тестам и документации
                conn.execute(
                    "INSERT INTO project_roles (project_id, id, role_type, allowed_paths, min_commands, built_in, created_at)"
                    " VALUES (?, ?, ?, ?, ?, 0, ?)",
                    (project["id"], "audit", "audit",
                     json.dumps(["tests/**", "docs/**"], ensure_ascii=False),
                     json.dumps([], ensure_ascii=False), now()))
                # curator: встроенная роль process_curator для skills/docs
                from .answers import BUILTIN_PROCESS_CURATOR
                builtin = BUILTIN_PROCESS_CURATOR
                conn.execute(
                    "INSERT INTO project_roles (project_id, id, role_type, allowed_paths, min_commands, built_in, created_at)"
                    " VALUES (?, ?, ?, ?, ?, 1, ?)",
                    (project["id"], builtin["id"], builtin["role_type"],
                     json.dumps(builtin["allowed_paths"], ensure_ascii=False),
                     json.dumps(builtin["min_commands"], ensure_ascii=False), now()))
            except sqlite3.OperationalError:
                pass  # Таблица project_roles ещё не создана (старая база до миграции)
        same = [other["id"] for other in others if _same_repo(other["repo_url"], project["repo_url"])]
        if same:
            project["warning"] = (
                f"Этот репозиторий уже указан у проекта: {', '.join(same)}. "
                "Если проект создан повторно по ошибке, работайте с прежним."
            )
        return project

    def add_project_role(self, project_id: str, role_id: str, role_type: str,
                         allowed_paths: list[str], *,
                         min_commands: list[str] | None = None) -> dict[str, Any]:
        """Добавить роль проекту (Этап 4, card-1).

        Запись попадает в project_roles. Проверки: role_type из (executor, audit,
        curator), allowed_paths — непустой список glob-шаблонов, role_id уникален
        в пределах проекта.
        """
        from .answers import ROLE_TYPES, _read_paths, require_texts
        require_id(role_id, "role_id")
        if role_type not in ROLE_TYPES:
            raise ValidationError(f"role_type: ожидается одно из значений: {', '.join(ROLE_TYPES)}")
        paths = _read_paths(allowed_paths, "allowed_paths", allow_empty=False)
        cmds = require_texts(min_commands or [], "min_commands", allow_empty=True)
        with self._write() as conn:
            existing = conn.execute(
                "SELECT id FROM project_roles WHERE project_id = ? AND id = ?",
                (project_id, role_id)).fetchone()
            if existing:
                raise ValidationError(f"Роль {role_id} уже есть у проекта {project_id}.")
            conn.execute(
                "INSERT INTO project_roles (project_id, id, role_type, allowed_paths, min_commands, built_in, created_at)"
                " VALUES (?, ?, ?, ?, ?, 0, ?)",
                (project_id, role_id, role_type,
                 json.dumps(paths, ensure_ascii=False),
                 json.dumps(cmds, ensure_ascii=False), now()))
            _add_event(conn, project_id, None, "role_added",
                       details={"role_id": role_id, "role_type": role_type,
                                "allowed_paths": paths})
        return {"project_id": project_id, "id": role_id, "role_type": role_type,
                "allowed_paths": paths, "min_commands": cmds, "built_in": False}

    def list_project_roles(self, project_id: str) -> list[dict[str, Any]]:
        """Список ролей проекта (Этап 4)."""
        with self._read() as conn:
            return _project_roles(conn, project_id)

    # --- skills inbox (Этап 4, card-2) ----------------------------------------------------

    def add_skill_candidate(self, project_id: str, slug: str, mission_id: str, step_id: str,
                            why: str, commands: list[str]) -> dict[str, Any]:
        """Добавить кандидата в скиллы из ответа агента (Этап 4, card-2).

        skill_candidates — inbox предложений скиллов из ответов агентов. Один slug
        может быть предложен в разных миссиях; при 2+ разных миссиях для одного slug
        skills-inbox показывает DUE.
        """
        slug = require_id(slug, "slug")
        why = require_text(why, "why")
        if not isinstance(commands, list) or not commands:
            raise ValidationError("commands: ожидается непустой список команд")
        commands = [require_text(cmd, "commands[]") for cmd in commands]
        with self._write() as conn:
            _project(conn, project_id)
            # step_id уже привязан к миссии через FK, поэтому mission_id проверяем
            # только для согласованности с step_id
            step = _step(conn, step_id)
            if step is None:
                raise ValidationError(f"step: шага {step_id} не существует.")
            if step["mission_id"] != mission_id:
                raise ValidationError(
                    f"step: шаг {step_id} принадлежит миссии {step['mission_id']}, "
                    f"а не {mission_id}.")
            existing = conn.execute(
                "SELECT slug FROM skill_candidates WHERE project_id = ? AND slug = ? AND mission_id = ?",
                (project_id, slug, mission_id)).fetchone()
            if existing:
                raise ValidationError(f"skill_candidates: кандидат {slug!r} уже предложен в миссии {mission_id}")
            conn.execute(
                "INSERT INTO skill_candidates (project_id, slug, mission_id, step_id, why, commands, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (project_id, slug, mission_id, step_id, why, json.dumps(commands, ensure_ascii=False), now()))
            _add_event(conn, project_id, mission_id, "skill_candidate_added",
                       details={"slug": slug, "step_id": step_id})
            return {"slug": slug, "mission_id": mission_id, "why": why, "commands": commands}

    def skills_inbox(self, project_id: str) -> list[dict[str, Any]]:
        """Список кандидатов в скиллы с информацией о миссиях и флагом DUE.

        DUE показывается ровно при 2 и более разных миссиях для одного slug.
        """
        with self._read() as conn:
            _project(conn, project_id)
            rows = conn.execute(
                "SELECT slug, COUNT(DISTINCT mission_id) AS mission_count,"
                " GROUP_CONCAT(DISTINCT mission_id) AS mission_ids,"
                " MAX(created_at) AS last_seen"
                " FROM skill_candidates WHERE project_id = ?"
                " GROUP BY slug ORDER BY mission_count DESC, slug",
                (project_id,)).fetchall()
            result = []
            for row in rows:
                mission_ids = [m for m in row["mission_ids"].split(",") if m]
                candidates = conn.execute(
                    "SELECT mission_id, step_id, why, commands, created_at FROM skill_candidates"
                    " WHERE project_id = ? AND slug = ? ORDER BY created_at",
                    (project_id, row["slug"])).fetchall()
                result.append({
                    "slug": row["slug"],
                    "mission_count": row["mission_count"],
                    "mission_ids": mission_ids,
                    "due": row["mission_count"] >= 2,
                    "last_seen": row["last_seen"],
                    "candidates": [
                        {"mission_id": c["mission_id"], "step_id": c["step_id"], "why": c["why"],
                         "commands": json.loads(c["commands"]), "created_at": c["created_at"]}
                        for c in candidates
                    ],
                })
            return result

    def promote_skill(self, project_id: str, slug: str, skill_md: str, verify_command: str) -> dict[str, Any]:
        """Продвинуть кандидата в активные скиллы с SKILL.md и verify-командой.

        Активных скиллов не более 15. SKILL.md должен содержать front-matter и verify-команду.
        Кандидат должен быть предложен в 2+ миссиях (DUE).
        """
        slug = require_id(slug, "slug")
        skill_md = require_text(skill_md, "skill_md")
        verify_command = require_text(verify_command, "verify_command")
        _validate_skill_md(skill_md, verify_command, slug)
        with self._write() as conn:
            _project(conn, project_id)
            active_count = conn.execute(
                "SELECT COUNT(*) FROM skills WHERE project_id = ?", (project_id,)).fetchone()[0]
            if active_count >= 15:
                raise ValidationError("skills: достигнуто ограничение 15 активных скиллов")
            existing = conn.execute(
                "SELECT slug FROM skills WHERE project_id = ? AND slug = ?", (project_id, slug)).fetchone()
            if existing:
                raise ValidationError(f"skills: скилл {slug!r} уже активен")
            candidate = conn.execute(
                "SELECT slug FROM skill_candidates WHERE project_id = ? AND slug = ?",
                (project_id, slug)).fetchone()
            if not candidate:
                raise ValidationError(f"skills: кандидат {slug!r} не найден в inbox")
            # Проверка DUE: кандидат должен быть предложен в 2+ миссиях
            mission_count = conn.execute(
                "SELECT COUNT(DISTINCT mission_id) FROM skill_candidates WHERE project_id = ? AND slug = ?",
                (project_id, slug)).fetchone()[0]
            if mission_count < 2:
                raise ValidationError(
                    f"skills: кандидат {slug!r} предложен только в {mission_count} миссии(ях), требуется 2+ (DUE)")
            conn.execute(
                "INSERT INTO skills (project_id, slug, skill_md, verify_command, promoted_at) VALUES (?, ?, ?, ?, ?)",
                (project_id, slug, skill_md, verify_command, now()))
            _add_event(conn, project_id, None, "skill_promoted",
                       details={"slug": slug, "verify_command": verify_command})
            return {"slug": slug, "skill_md": skill_md, "verify_command": verify_command, "promoted": True}

    def list_skills(self, project_id: str) -> list[dict[str, Any]]:
        """Список активных скиллов проекта."""
        with self._read() as conn:
            _project(conn, project_id)
            rows = conn.execute(
                "SELECT slug, skill_md, verify_command, promoted_at FROM skills"
                " WHERE project_id = ? ORDER BY promoted_at, slug",
                (project_id,)).fetchall()
            return [dict(row) for row in rows]

    def set_project_pc_context(self, project_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        """Задать или снять поля контекста ПК проекта одной явной операцией.

        Присутствие ключа в ``updates`` означает «изменить это поле»: строка
        задаёт значение, ``None`` или пустая строка снимает его. Поля, которых
        в updates нет, не трогаются; ничего не происходит молча.
        """
        allowed = ("repo_folder", "host_name", "access_mode", "operator_note")
        unknown = sorted(set(updates) - set(allowed))
        if unknown:
            raise ValidationError(f"Неизвестные поля контекста ПК: {', '.join(unknown)}")
        if not updates:
            raise ValidationError(
                "Укажите хотя бы одно поле контекста ПК: repo_folder, host_name, access_mode или operator_note.")
        normalized = {
            field: (require_optional_text(updates[field], field) if field == "operator_note"
                    else require_optional_line(updates[field], field))
            for field in allowed if field in updates
        }
        with self._write() as conn:
            _project(conn, project_id)
            assignments = ", ".join(f"{field} = ?" for field in normalized)  # имена полей — только из allowlist
            conn.execute(f"UPDATE projects SET {assignments} WHERE id = ?",
                         (*normalized.values(), project_id))
            _add_event(conn, project_id, None, "project_pc_context_set", details={**normalized})
            return _project(conn, project_id)

    def list_projects(self) -> list[dict[str, Any]]:
        with self._read() as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM projects ORDER BY created_at, id")]

    def get_project(self, project_id: str) -> dict[str, Any]:
        with self._read() as conn:
            return _project(conn, project_id)

    def create_phase(self, project_id: str, specification: Any) -> dict[str, Any]:
        """Создать неизменяемую версию гейтов фазы и записать событие.

        Файл может содержать список гейтов (первая версия) или объект с полями
        ``gates``, ``gates_version`` и необязательными ``id``/``name``. Одна
        версия фазы не может молча получить другие гейты: повтор с теми же
        данными возвращает существующую фазу, а конфликт отклоняется.
        """
        phase = phase_specification(specification)
        with self._write() as conn:
            _project(conn, project_id)
            return _apply_phase(conn, project_id, phase)

    def phase_status(self, project_id: str, phase_id: str | None = None) -> dict[str, Any]:
        """Показать фазу и количество миссий, привязанных к ней.

        Без ``phase_id`` — текущая фаза проекта; с ``phase_id`` — эта фаза, если
        она принадлежит проекту (иначе ``phase`` равен None). Отчёт читает фазу
        миссии через тот же рекорд, что и эта команда.
        """
        with self._read() as conn:
            _project(conn, project_id)
            if phase_id is not None:
                row = conn.execute("SELECT * FROM phases WHERE id = ? AND project_id = ?",
                                   (phase_id, project_id)).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM phases WHERE project_id = ? AND status = 'open' ORDER BY rowid DESC LIMIT 1",
                    (project_id,)).fetchone()
                if row is None:
                    row = conn.execute(
                        "SELECT * FROM phases WHERE project_id = ? ORDER BY rowid DESC LIMIT 1",
                        (project_id,)).fetchone()
            if row is None:
                return {"project_id": project_id, "phase": None}
            return _phase_record(conn, row)

    def record_phase_gate_status(self, project_id: str, phase_id: str,
                                 specification: Any) -> dict[str, Any]:
        """Записать результаты гейтов отдельным событием, не меняя их спецификацию.

        Файл содержит полный список результатов для текущей ``gates_version``:
        ``[{"id": "G1", "status": "green", "basis": "..."}]``. Повторная
        запись добавляет новое событие; ``phase-close`` использует последнее.
        """
        phase_id = require_id(phase_id, "phase_id")
        results = _parse_gate_results(specification)
        with self._write() as conn:
            _project(conn, project_id)
            phase_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'phases'").fetchone()
            if phase_table is None:
                raise StateError("phase-gate-status: для записи результатов нужна схема БД 6; выполните migrate.")
            phase = conn.execute("SELECT * FROM phases WHERE id = ?", (phase_id,)).fetchone()
            if phase is None:
                raise ValidationError(f"phase_id: фаза {phase_id} не найдена.")
            if phase["project_id"] != project_id:
                raise ValidationError(
                    f"phase_id: фаза {phase_id} принадлежит проекту {phase['project_id']}, а не {project_id}.")
            if phase["status"] != "open":
                raise StateError(f"Фазу {phase_id} нельзя изменить: её статус {phase['status']}, а не open.")
            gate_ids = _phase_gate_ids(_stored_gates(phase["gates"]))
            if not gate_ids:
                raise StateError("phase-gate-status: в фазе нет гейтов; результат записать некуда.")
            _check_gate_result_coverage(gate_ids, results)
            _add_event(conn, project_id, None, "phase_gate_status_recorded", details={
                "phase_id": phase_id, "gates_version": phase["gates_version"], "results": results,
            })
            row = conn.execute("SELECT * FROM phases WHERE id = ?", (phase_id,)).fetchone()
            return {**_phase_record(conn, row), "recorded": True}

    def close_phase(self, project_id: str, phase_id: str, *, confirm: bool = False,
                    reason: str | None = None) -> dict[str, Any]:
        """Закрыть фазу только с completed миссиями и зелёными гейтами.

        Результаты гейтов читаются из append-only журнала событий для той же
        ``gates_version``; спецификация ``phases.gates`` при закрытии не меняется.
        Отказ и успешно закрытие записываются в одной транзакции.
        """
        phase_id = require_id(phase_id, "phase_id")
        if reason is not None:
            reason = require_text(reason, "reason")
        with self._write() as conn:
            _project(conn, project_id)
            mission_columns = {row[1] for row in conn.execute("PRAGMA table_info(missions)")}
            phase_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'phases'").fetchone()
            if "phase_id" not in mission_columns or phase_table is None:
                raise StateError("phase-close: для проверки миссий фазы нужна схема БД 6; выполните migrate.")
            if not confirm:
                raise StateError("phase-close требует явного --confirm владельца: закрытие фазы фиксирует её гейты.")
            phase = conn.execute("SELECT * FROM phases WHERE id = ?", (phase_id,)).fetchone()
            if phase is None:
                raise ValidationError(f"phase_id: фаза {phase_id} не найдена.")
            if phase["project_id"] != project_id:
                raise ValidationError(
                    f"phase_id: фаза {phase_id} принадлежит проекту {phase['project_id']}, а не {project_id}.")
            if phase["status"] != "open":
                raise StateError(f"Фазу {phase_id} нельзя закрыть: её статус {phase['status']}, а не open.")
            missions = conn.execute(
                "SELECT id, status FROM missions WHERE project_id = ? AND phase_id = ? "
                "ORDER BY created_at, id", (project_id, phase_id)).fetchall()
            blocking = next((row for row in missions if row["status"] != "completed"), None)
            if blocking is not None:
                if blocking["status"] == "active":
                    detail = f"у неё активна миссия {blocking['id']}"
                else:
                    detail = f"миссия {blocking['id']} имеет статус {blocking['status']}, а не completed"
                raise StateError(
                    f"Нельзя закрыть фазу {phase_id}: {detail}. "
                    "Сначала завершите все миссии этой фазы со статусом completed.")

            gate_ids = _phase_gate_ids(_stored_gates(phase["gates"]))
            if not gate_ids:
                raise StateError(
                    f"Нельзя закрыть фазу {phase_id}: в ней нет гейтов. "
                    "Создайте фазу с непустым набором гейтов и новым gates_version.")
            results = _gate_results_for_close(conn, phase)
            by_id = {item["id"]: item for item in results or []}
            problems = []
            for gate_id in gate_ids:
                result = by_id.get(gate_id)
                if result is None:
                    problems.append(f"{gate_id}: результат отсутствует")
                elif result["status"] != "green":
                    problems.append(f"{gate_id}: статус {result['status']}, нужен green")
                elif not result["basis"].strip():
                    problems.append(f"{gate_id}: основание пустое")
            extra = sorted(set(by_id) - set(gate_ids))
            if extra:
                problems.append(f"неизвестные гейты: {', '.join(extra)}")
            if problems:
                raise StateError(
                    f"Нельзя закрыть фазу {phase_id}: " + "; ".join(problems) +
                    ". Запишите результаты командой phase-gate-status для gates_version "
                    f"{phase['gates_version']}; каждый гейт должен быть green с непустым basis.")

            report = _phase_exit_report(phase, missions, gate_ids, by_id, reason)
            conn.execute("UPDATE phases SET status = 'closed' WHERE id = ? AND project_id = ?",
                         (phase_id, project_id))
            _add_event(conn, project_id, None, "phase_closed", details={
                "phase_id": phase_id, "gates_version": phase["gates_version"], "reason": reason,
                "mission_ids": [row["id"] for row in missions], "gate_results": [by_id[g] for g in gate_ids],
                "phase_exit": report,
            })
            row = conn.execute("SELECT * FROM phases WHERE id = ? AND project_id = ?",
                               (phase_id, project_id)).fetchone()
            return {**_phase_record(conn, row), "phase_exit": report}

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
                    mission_id: str | None = None, *, parallel: bool = False,
                    phase_id: str | None = None, bootstrap: bool = False) -> dict[str, Any]:
        """Начать миссию. ``parallel`` включает параллельный режим явно; по умолчанию его нет,
        и прежние вызовы ведут себя ровно как раньше. ``phase_id`` необязательно:
        он привязывает новую миссию к существующей открытой фазе того же проекта.
        ``bootstrap`` делает миссию планировочной (только первая миссия нового
        проекта): Reviewer возвращает план проекта, карточки не меняют код."""
        goal = require_text(goal, "goal")
        base_sha = require_sha(base_sha, "base-sha")
        mission_id = uuid.uuid4().hex if mission_id is None else require_id(mission_id, "id миссии")
        with self._write() as conn:
            return self._start_mission(conn, project_id, goal, base_sha, mission_id,
                                       parallel=parallel, phase_id=phase_id,
                                       details_extra={"bootstrap": True} if bootstrap else None)

    def next_mission(self, project_id: str, mission_id: str | None = None, *,
                     parallel: bool = False, phase_id: str | None = None) -> dict[str, Any]:
        """Начать миссию без цели владельца (команда ``next-mission``).

        Цель и базовый SHA не задаются: базовый SHA — принятый итоговый
        (integrated) SHA последней завершённой миссии проекта, а цель выбирает
        Reviewer в своём proposal (следующая миссия активной фазы или новая
        фаза). Если принятой миссии ещё нет, команда отказывает и ничего не
        создаёт: первую миссию по-прежнему начинает ``new-mission``.
        """
        mission_id = uuid.uuid4().hex if mission_id is None else require_id(mission_id, "id миссии")
        with self._write() as conn:
            _project(conn, project_id)
            previous = conn.execute(
                "SELECT * FROM missions WHERE project_id = ? AND status = 'completed'"
                " ORDER BY rowid DESC LIMIT 1", (project_id,)).fetchone()
            if previous is None:
                raise StateError(
                    "next-mission: у проекта нет принятой (completed) миссии, поэтому базовый SHA "
                    "брать неоткуда. Первую миссию начните командой new-mission с целью владельца "
                    "и явным --base-sha."
                )
            _, _, result_sha = _replay(conn, previous)
            base_sha = result_sha or previous["base_sha"]
            if base_sha is None:
                raise StateError(
                    f"next-mission: у последней принятой миссии {previous['id']} нет итогового SHA. "
                    "Начните следующую миссию командой new-mission с явным --base-sha."
                )
            return self._start_mission(
                conn, project_id, "", base_sha, mission_id, parallel=parallel, phase_id=phase_id,
                details_extra={"next_mission": True, "from_mission_id": previous["id"],
                               "from_result_sha": base_sha})

    def _start_mission(self, conn: sqlite3.Connection, project_id: str, goal: str, base_sha: str,
                       mission_id: str, *, parallel: bool = False, phase_id: str | None = None,
                       details_extra: dict[str, Any] | None = None) -> dict[str, Any]:
        """Вставить миссию и её первый шаг proposal в открытой транзакции вызывающего."""
        phase_id = require_id(phase_id, "phase_id") if phase_id is not None else None
        mode = process.PARALLEL_MODE if parallel else process.SEQUENTIAL
        _project(conn, project_id)
        if details_extra and details_extra.get("bootstrap"):
            if conn.execute("SELECT 1 FROM missions WHERE project_id = ?", (project_id,)).fetchone():
                raise StateError(
                    "bootstrap: планировочная миссия — только первая миссия нового проекта; "
                    "у проекта уже есть миссии. Обычную следующую миссию начнёт new-mission "
                    "или next-mission.")
        active = _active_mission(conn, project_id)
        if active is not None:
            raise StateError(
                f"У проекта уже есть активная миссия {active['id']}. Завершите её или остановите "
                "командой stop с причиной: история сохранится."
            )
        if conn.execute("SELECT 1 FROM missions WHERE id = ?", (mission_id,)).fetchone():
            raise ValidationError(f"Миссия с id {mission_id} уже существует.")
        if phase_id is not None:
            mission_columns = {row[1] for row in conn.execute("PRAGMA table_info(missions)")}
            phase_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'phases'").fetchone()
            if "phase_id" not in mission_columns or phase_table is None:
                raise StateError("phase_id: для привязки фазы нужна схема БД 6; выполните migrate.")
            phase = conn.execute("SELECT * FROM phases WHERE id = ?", (phase_id,)).fetchone()
            if phase is None:
                raise ValidationError(f"phase_id: фаза {phase_id} не найдена. Создайте её командой phase-create.")
            if phase["project_id"] != project_id:
                raise ValidationError(
                    f"phase_id: фаза {phase_id} принадлежит проекту {phase['project_id']}, а не {project_id}.")
            if phase["status"] != "open":
                raise StateError(
                    f"phase_id: фаза {phase_id} имеет статус {phase['status']}; "
                    "миссию можно начать только в открытой фазе.")
        phase_column = ", phase_id" if phase_id is not None else ""
        phase_value = ", ?" if phase_id is not None else ""
        params = (mission_id, project_id, goal, base_sha, mode, process.PROPOSAL, now(), now())
        if phase_id is not None:
            params += (phase_id,)
        conn.execute(
            "INSERT INTO missions (id, project_id, owner_goal, base_sha, execution_mode, status, stage,"
            f" created_at, updated_at{phase_column}) VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?{phase_value})",
            params)
        step_id = _open_step(conn, project_id, mission_id, process.PROPOSAL)
        details = {"goal": goal, "base_sha": base_sha, "next_step_id": step_id}
        if phase_id is not None:
            details["phase_id"] = phase_id
        if parallel:
            details["execution_mode"] = mode
        if details_extra:
            details.update(details_extra)
        _add_event(conn, project_id, mission_id, "mission_started", stage_to=process.PROPOSAL,
                   details=details)
        return _position(conn, mission_id)

    def stop_mission(self, project_id: str, reason: str) -> dict[str, Any]:
        """Остановить активную миссию по решению владельца. История сохраняется."""
        reason = require_text(reason, "reason")
        with self._write() as conn:
            mission = _require_active_mission(conn, project_id)
            cancelled = conn.execute(
                "SELECT id FROM steps WHERE mission_id = ? AND status = 'open' ORDER BY number",
                (mission["id"],)).fetchall()
            conn.execute("UPDATE steps SET status = 'cancelled', closed_at = ? WHERE mission_id = ?"
                         " AND status = 'open'", (now(), mission["id"]))
            _update_mission(conn, mission["id"], status="stopped", stage=process.STOPPED, paused=0,
                            stop_kind="owner", stop_reason=reason)
            details = {"reason": reason, "cancelled_step_id": cancelled[0]["id"] if cancelled else None}
            if _is_parallel(mission) or len(cancelled) > 1:
                details["cancelled_step_ids"] = [row["id"] for row in cancelled]
            _add_event(conn, project_id, mission["id"], "stopped_by_owner", mission["stage"], process.STOPPED,
                       details)
            return _position(conn, mission["id"])

    def pause(self, project_id: str) -> dict[str, Any]:
        return self._set_paused(project_id, True)

    def resume(self, project_id: str) -> dict[str, Any]:
        """Снять паузу либо блокировку (D-7).

        Blocked снимается тем же resume: статус снова active, причина и
        stop_kind очищаются, открытый шаг тот же самый, счётчики сохранены.
        """
        with self._write() as conn:
            mission = _require_active_mission(conn, project_id)
            if mission["status"] == "blocked":
                _update_mission(conn, mission["id"], status="active", paused=0,
                                stop_kind=None, stop_reason=None)
                _add_event(conn, project_id, mission["id"], "unblocked",
                           mission["stage"], mission["stage"], {"reason": mission["stop_reason"]})
                return _position(conn, mission["id"])
            if not mission["paused"]:
                raise StateError("Миссия не приостановлена.")
            _update_mission(conn, mission["id"], paused=0)
            _add_event(conn, project_id, mission["id"], "resumed",
                       mission["stage"], mission["stage"])
            return _position(conn, mission["id"])

    def _set_paused(self, project_id: str, paused: bool) -> dict[str, Any]:
        """Шаг не меняется: ответ на уже выданный промпт подойдёт и после паузы."""
        with self._write() as conn:
            mission = _require_active_mission(conn, project_id)
            if mission["status"] == "blocked":
                raise StateError(
                    "Миссия заблокирована: пауза недоступна. Снимите блокировку командой resume.")
            if bool(mission["paused"]) == paused:
                raise StateError("Миссия уже приостановлена." if paused else "Миссия не приостановлена.")
            _update_mission(conn, mission["id"], paused=int(paused))
            _add_event(conn, project_id, mission["id"], "paused" if paused else "resumed",
                       mission["stage"], mission["stage"])
            return _position(conn, mission["id"])

    def status(self, project_id: str) -> dict[str, Any]:
        """Активная миссия, критичные проблемы и сводка feedback проекта."""
        with self._read() as conn:
            project = _project(conn, project_id)
            mission = _active_mission(conn, project_id) or conn.execute(
                "SELECT * FROM missions WHERE project_id = ? ORDER BY rowid DESC LIMIT 1", (project_id,)).fetchone()
            issues = sorted(_load_issues(conn, project_id), key=lambda issue: issue["status"] != "open")
            feedback = _feedback_records(conn, project_id)
            project_labels = _project_session_label_bindings(conn, project_id)
            pending = [record for record in feedback
                       if record["severity"] == CRITICAL and record["status"] != "resolved"]
            open_minors = conn.execute(
                "SELECT COUNT(*) FROM minor_remarks WHERE project_id = ? AND status = 'open'",
                (project_id,)).fetchone()[0]
            if mission is None:
                result = {"project": project, "mission": None, "security_issues": issues,
                          "session_labels": project_labels, "open_minors": open_minors,
                          "next_action": "Миссий ещё не было. Первую начинает владелец командой new-mission."}
            else:
                position = _position(conn, mission["id"])
                next_action = position.pop("next_action")
                open_ids = [issue["id"] for issue in issues if issue["status"] == "open"]
                if open_ids and mission["status"] != "active":
                    next_action = f"{next_action} {process.open_after_end(mission['stage'], open_ids)}"
                mission_labels = _project_session_label_bindings(conn, project_id, mission_id=mission["id"])
                result = {"project": project,
                          "mission": {**position, **_progress(conn, mission), "session_labels": mission_labels,
                                      "open_minors": open_minors},
                          "security_issues": issues, "session_labels": project_labels,
                          "next_action": next_action}
            if pending:
                result["next_action"] += (
                    " Критичные замечания об инструментах этого проекта требуют разбора: "
                    + ", ".join(record["id"] for record in pending)
                    + ". Используйте feedback-list и feedback-show")
                instructions = []
                if any(not record["scope_classified"] for record in pending):
                    instructions.append(
                        "Сначала явно подтвердите область владельцем через issue-type: для агентского code/text "
                        "повторите тот же тип с --confirm, для unclear выберите code, text или both")
                if any(record.get("code_issue_open") and not record.get("mission_has_code_card", True)
                       for record in pending):
                    instructions.append(
                        "Для открытой code-области в миссии без code card нужна отдельная миссия с code_change=true; "
                        "не переклассифицируйте её автоматически")
                if instructions:
                    result["next_action"] += " " + " ".join(instructions)
                else:
                    result["next_action"] += ". feedback-triage и export не заменяют аудит"
            if feedback:
                result["tool_feedback"] = {
                    "total": len(feedback),
                    "critical": [record for record in feedback
                                 if record["severity"] == CRITICAL and record["status"] != "resolved"],
                    "wishes": [record for record in feedback
                               if record["severity"] == WISH and record["status"] in ("open", "reviewed")],
                }
            return result

    # Порядок critical-feedback в инвентаре: сначала ничего не разобранные (open),
    # затем идущие к закрытию — awaiting_owner (связанная проблема уже закрыта) и
    # reviewed (владелец уже разобрал, но запись ещё открыта).
    _FEEDBACK_STATUS_RANK = {"open": 0, "awaiting_owner": 1, "reviewed": 2}

    def inventory(self, project_id: str) -> dict[str, Any]:
        """Сводка открытых критичных проблем и наблюдений проекта — только чтение.

        Состав совпадает со ``status``: открытые security_issues и critical
        tool_feedback со статусом != resolved (ни больше, ни меньше), но одним
        компактным списком: что открыто, откуда взялось и каким шагом/проверкой
        закрывается. База не изменяется.
        """
        def closes(issue: dict[str, Any]) -> str:
            check = {CODE: "проверка code-области аудитором (pass по code-карточке)",
                     TEXT: "проверка текстовой области аудитором (pass по текстовой карточке)",
                     BOTH: "обе проверки аудитором (code и text)"}.get(
                         issue["concerns"], "проверка аудитором по области проблемы")
            if issue["concerns"] == UNCLEAR:
                return ("сначала классификация области владельцем (issue-type), "
                        f"затем {check}")
            if not str(issue.get("concerns_set_by") or "").startswith("владелец"):
                return (f"подтверждение типа владельцем (issue-type --confirm), затем {check}")
            return check

        with self._read() as conn:
            project = _project(conn, project_id)
            issues = [{
                "id": issue["id"], "status": issue["status"], "description": issue["description"],
                "concerns": issue["concerns"], "concerns_set_by": issue["concerns_set_by"],
                "basis": issue.get("closed_basis") or issue.get("concerns_reason"),
                "closes": closes(issue),
                "opened_step_id": issue["opened_step_id"], "mission_id": issue["mission_id"],
                "card_id": issue["card_id"],
            } for issue in _load_issues(conn, project_id) if issue["status"] == "open"]
            feedback = sorted(
                (record for record in _feedback_records(conn, project_id)
                 if record["severity"] == CRITICAL and record["status"] != "resolved"),
                key=lambda record: (self._FEEDBACK_STATUS_RANK.get(record["status"], 3), record["id"]))
            return {
                "project": project,
                "security_issues": issues,
                "tool_feedback": [{
                    "id": record["id"], "status": record["status"], "tool": record.get("tool"),
                    "expected": record.get("expected"), "actual": record.get("actual"),
                    "severity": record["severity"], "basis": record.get("basis"),
                    "mission_id": record["mission_id"], "step_id": record["step_id"],
                    "security_issue": record.get("security_issue"),
                    "triage_decision": (record.get("triage") or {}).get("decision"),
                    "closes": "feedback-triage с decision=resolved, basis и impact-check",
                    "next_action": record["next_action"],
                } for record in feedback],
            }

    def set_session_label(self, project_id: str, role: str, *, label: str | None = None, clear: bool = False,
                          step_id: str | None = None, attempt: int | None = None) -> dict[str, Any]:
        """Назначить, изменить или снять справочную метку агентской сессии для конкретного шага.

        Метка явно связывается с проектом, ролью и шагом/попыткой, хранится
        в истории событий и не меняет step_id, переходы или проверку ответов.
        """
        if not isinstance(role, str) or role not in process.ROLES:
            raise ValidationError(f"role: ожидается одно из значений: {', '.join(process.ROLES)}")
        if clear and label is not None:
            raise ValidationError("метка: укажите либо label, либо clear, но не оба сразу.")
        if not clear and label is None:
            raise ValidationError("метка: укажите значение label или clear=True.")
        normalized_label = None if clear else require_session_label(label, "метка")
        if step_id is not None and (not isinstance(step_id, str) or not step_id):
            raise ValidationError("step: ожидается непустой id шага")
        if attempt is not None and (isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1):
            raise ValidationError("attempt: ожидается целое число от 1")
        with self._write() as conn:
            _project(conn, project_id)
            if step_id is not None:
                step = _require_step(conn, project_id, step_id)
            else:
                mission = _active_mission(conn, project_id)
                if mission is None:
                    raise StateError(
                        "У проекта нет активной миссии. Для текущего шага начните миссию командой new-mission "
                        "либо укажите конкретный шаг через --step <id>."
                    )
                open_steps = conn.execute(
                    "SELECT * FROM steps WHERE mission_id = ? AND status = 'open' ORDER BY number",
                    (mission["id"],)).fetchall()
                if not open_steps:
                    raise StateError(
                        f"У миссии {mission['id']} нет открытого шага. Укажите конкретный шаг через --step <id>."
                    )
                if len(open_steps) > 1:
                    listed = "; ".join(_open_step_ref(row, mission) for row in open_steps)
                    raise StateError(
                        f"У активной параллельной миссии несколько открытых шагов: {listed}. "
                        "Метку нужно привязать к конкретному шагу через --step."
                    )
                step = open_steps[0]
            actual_role = process.role_of(step["stage"])
            if role != actual_role:
                raise ValidationError(
                    f"role: шаг {step['id']} (этап {step['stage']}) относится к роли {actual_role}, а не {role}."
                )
            if attempt is not None:
                if step["attempt"] is None:
                    raise ValidationError(f"attempt: у шага {step['id']} (этап {step['stage']}) нет номера попытки.")
                if step["attempt"] != attempt:
                    raise ValidationError(f"attempt: у шага {step['id']} попытка {step['attempt']}, а не {attempt}.")
            mission_row = conn.execute("SELECT * FROM missions WHERE id = ?", (step["mission_id"],)).fetchone()
            card_id = _step_card_id(mission_row, step)
            active_labels = _project_label_map(conn, project_id)
            previous_label = active_labels.get(step["id"])
            if clear:
                if previous_label is None:
                    raise StateError(f"У шага {step['id']} нет назначенной метки.")
                _add_event(conn, project_id, step["mission_id"], "session_label_cleared",
                           stage_from=step["stage"], stage_to=step["stage"],
                           details=_label_event_details(None, previous_label, step, card_id))
                binding = _label_binding(project_id, step, card_id, None,
                                         note=f"Метка снята. {process.SESSION_LABEL_NOTE}")
                binding["previous_label"] = previous_label
                binding["next_action"] = _label_clear_next_action(step, previous_label)
                return binding
            assert normalized_label is not None
            if previous_label is not None and previous_label.casefold() == normalized_label.casefold():
                raise StateError(f"У шага {step['id']} уже назначена метка {previous_label}.")
            for other_id, other_label in active_labels.items():
                if other_id != step["id"] and other_label.casefold() == normalized_label.casefold():
                    other = _step(conn, other_id)
                    assert other is not None
                    other_mission = conn.execute("SELECT * FROM missions WHERE id = ?",
                                                 (other["mission_id"],)).fetchone()
                    where = _short_step_ref(other, _step_card_id(other_mission, other))
                    raise StateError(
                        f"Метка {other_label} уже назначена шагу {where} в этом проекте. "
                        "Снимите её командой label-set --clear либо выберите другую метку."
                    )
            _add_event(conn, project_id, step["mission_id"], "session_label_set",
                       stage_from=step["stage"], stage_to=step["stage"],
                       details=_label_event_details(normalized_label, previous_label, step, card_id))
            binding = _label_binding(project_id, step, card_id, normalized_label)
            binding["previous_label"] = previous_label
            binding["next_action"] = _label_set_next_action(conn, step, normalized_label, previous_label)
            return binding

    def session_labels(self, project_id: str, *, step_id: str | None = None,
                       label: str | None = None) -> dict[str, Any]:
        """Посмотреть справочные метки агентских сессий проекта, одного шага или найти по метке."""
        if step_id is not None and label is not None:
            raise ValidationError("Укажите только один параметр: step_id или label.")
        normalized = require_session_label(label, "метка") if label is not None else None
        if step_id is not None and (not isinstance(step_id, str) or not step_id):
            raise ValidationError("step: ожидается непустой id шага")
        with self._read() as conn:
            project = _project(conn, project_id)
            if step_id is not None:
                step = _require_step(conn, project_id, step_id)
                mission = conn.execute("SELECT * FROM missions WHERE id = ?", (step["mission_id"],)).fetchone()
                card_id = _step_card_id(mission, step)
                current = _project_label_map(conn, project_id).get(step["id"])
                return {
                    "project_id": project_id,
                    "mission_id": step["mission_id"],
                    "step_id": step["id"],
                    "step_number": step["number"],
                    "role": process.role_of(step["stage"]),
                    "stage": step["stage"],
                    "card_id": card_id,
                    "attempt": step["attempt"],
                    "step_status": step["status"],
                    "session_label": _label_binding(project_id, step, card_id, current) if current else None,
                }
            bindings = _project_session_label_bindings(conn, project_id)
            if normalized is not None:
                match = next((item for item in bindings if item["label"].casefold() == normalized.casefold()), None)
                if match is None:
                    raise ValidationError(
                        f"метка: метка {normalized} в проекте {project_id} сейчас не назначена. "
                        "Список меток проекта: команда label-show."
                    )
                return {
                    "project_id": project_id,
                    "session_label": match,
                    "note": process.SESSION_LABEL_SCOPE_NOTE,
                }
            return {
                "project": project,
                "session_labels": bindings,
                "note": process.SESSION_LABEL_SCOPE_NOTE,
            }

    def set_issue_type(self, project_id: str, issue_id: str, concerns: str, reason: str, *,
                       confirm: bool = False) -> dict[str, Any]:
        """Записать решение владельца, чего касается проблема, и причину этого решения.

        Проблему в коде отнести к тексту нельзя: тогда её закрыла бы проверка, которая кода не видела. Если
        она и там, и там (``BOTH``), появляется вторая запись: каждую закрывает своя проверка. Согласие со
        словами агента — тоже решение, поэтому оно принимается только явно (``confirm``). Пояснение, которое
        типа не касается, записывает ``explain_issue``.
        """
        require_choice(concerns, "concerns", (CODE, TEXT, BOTH))
        reason = require_text(reason, "reason")
        with self._write() as conn:
            issue = _issue(conn, project_id, issue_id)
            others = _other_records(conn, project_id, issue)
            if issue["concerns"] == concerns:
                if issue["concerns_reason"]:
                    raise StateError(f"У {issue_id} уже указано concerns: {concerns}, и это ваше решение. Пояснение к "
                                     "проблеме записывает команда issue-explain.")
                if not confirm:
                    raise StateError(f"{issue_id} уже записана как {concerns}, но со слов агента. Подтвердить это — "
                                     f"значит решить: {process.type_meaning(concerns, others)}, и предупреждать об "
                                     "этом программа перестанет. Если вы сами сверили это с описанием, повторите "
                                     "команду с --confirm. Если нужно только пояснение, запишите его командой "
                                     "issue-explain: типа она не подтверждает.")
            if (issue["concerns"], concerns) == (CODE, TEXT):
                raise StateError(f"{issue_id} касается кода: отнести её к тексту нельзя, иначе её закрыла бы проверка, "
                                 "которая кода не видела. Если она есть и в тексте, укажите both: появится вторая "
                                 "запись. Ложную тревогу закроет аудит карточки с кодом.")
            process.require_area_kept(issue, concerns, others)
            details = {"issue": issue_id, "concerns": concerns, "previous": issue["concerns"], "reason": reason}
            if concerns == issue["concerns"]:
                details["confirmed"] = True
            if concerns == BOTH:
                concerns = TEXT if issue["concerns"] == TEXT else CODE
                details["added_issue"] = _add_second_record(conn, project_id, issue,
                                                            CODE if concerns == TEXT else TEXT, reason)
            conn.execute("UPDATE security_issues SET concerns = ?, concerns_reason = ? WHERE project_id = ?"
                         " AND number = ?", (concerns, reason, project_id, _issue_number(issue_id)))
            _add_event(conn, project_id, None, "issue_type_set", details=details)
            return _type_report(conn, project_id, issue, details.get("added_issue"))

    def explain_issue(self, project_id: str, issue_id: str, reason: str) -> dict[str, Any]:
        """Записать пояснение владельца, например что секрет отозван. Тип и состояние проблемы оно не меняет."""
        reason = require_text(reason, "reason")
        with self._write() as conn:
            if _issue(conn, project_id, issue_id)["owner_explanation"] == reason:
                raise StateError(f"Последнее пояснение к {issue_id} уже такое.")
            _add_event(conn, project_id, None, "issue_explained", details={"issue": issue_id, "reason": reason})
            issue = _issue(conn, project_id, issue_id)
            said = ["Пояснение записано. Тип проблемы оно не подтверждает и ничего не закрывает."]
            if _active_mission(conn, project_id):
                said.append("Если промпт текущего шага уже выдан, получите его заново: пояснения в нём ещё нет.")
            said.append("Его прочитают агенты, в том числе независимый аудитор.")
            return {**issue, "next_action": " ".join(said)}

    def history(self, project_id: str, limit: int = 50, *, for_auditor: bool = False) -> list[dict[str, Any]]:
        """События проекта, новые сверху, с полным текстом принятых ответов."""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_HISTORY_LIMIT:
            raise ValidationError(f"limit: ожидается целое число от 1 до {MAX_HISTORY_LIMIT}")
        with self._read() as conn:
            _project(conn, project_id)
            return _events(conn, "events.project_id = ? ORDER BY events.id DESC LIMIT ?", (project_id, limit),
                           for_auditor)

    def step_history(self, project_id: str, step_id: str, *, for_auditor: bool = False) -> dict[str, Any]:
        """Один шаг целиком, как бы давно он ни был."""
        with self._read() as conn:
            _project(conn, project_id)
            step = _require_step(conn, project_id, step_id)
            return _step_record(conn, step, for_auditor)

    def issue_history(self, project_id: str, issue_id: str, *, for_auditor: bool = False) -> dict[str, Any]:
        """Критичная проблема, слова владельца о ней и шаги, где её нашли и закрывали, с проверенным на них."""
        with self._read() as conn:
            issue = _issue(conn, project_id, issue_id)
            opened = _checked_at(conn, issue["opened_step_id"])
            # Тексты, принятые раньше, нашедший тоже видел: проблема может быть в них.
            steps = dict.fromkeys([*opened["accepted_texts"], *opened["step_ids"]])
            words: dict[str, list[dict[str, Any]]] = {"owner_decisions": [], "owner_explanations": []}
            for row in conn.execute("SELECT id, event_type, answer_step_id, details_json FROM events"
                                    " WHERE project_id = ? AND details_json LIKE ? ORDER BY id",
                                    (project_id, f'%"{issue_id}"%')).fetchall():
                details = json.loads(row["details_json"])
                if issue_id in (details.get("issue"), details.get("added_issue")):
                    kind = "owner_decisions" if _is_decision(row["event_type"], details) else "owner_explanations"
                    words[kind] += _events(conn, "events.id = ?", (row["id"],), for_auditor)
                elif issue_id in details.get("closed_security_issues", ()):  # закрывать могли не один раз
                    steps.update(dict.fromkeys(_checked_at(conn, row["answer_step_id"])["step_ids"]))
            return {"issue": issue, **words,
                    "steps": [_step_record(conn, _step(conn, step_id), for_auditor) for step_id in steps]}

    # --- feedback об инструментах -----------------------------------------------------------

    def list_feedback(self, project_id: str, *, tool: str | None = None, version: str | None = None,
                      severity: str | None = None, status: str | None = None,
                      group_by: str | None = None) -> dict[str, Any]:
        """Показать отзывы проекта, при желании сгруппировав их вручную.

        Фильтры не меняют состояние и не запускают исполнителя. ``group_by``
        принимает tool, version, severity, status или mission.
        """
        if severity is not None:
            require_choice(severity, "severity", (WISH, CRITICAL))
        if status is not None:
            require_choice(status, "status", FEEDBACK_STATUSES)
        if group_by is not None:
            require_choice(group_by, "group-by", ("tool", "version", "severity", "status", "mission"))
        with self._read() as conn:
            _project(conn, project_id)
            records = _feedback_records(conn, project_id)
        records = [record for record in records
                   if (tool is None or record["tool"] == tool)
                   and (version is None or record["version"] == version)
                   and (severity is None or record["severity"] == severity)
                   and (status is None or record["status"] == status)]
        if group_by is None:
            return {"project_id": project_id, "items": records}
        key = "mission_id" if group_by == "mission" else group_by
        groups: dict[str, list[dict[str, Any]]] = {}
        for record in records:
            groups.setdefault(record[key], []).append(record)
        return {"project_id": project_id, "group_by": group_by,
                "groups": [{"key": name, "items": items} for name, items in groups.items()]}

    def feedback_record(self, project_id: str, identifier: str) -> dict[str, Any]:
        """Один отзыв со всей историей ручных решений и связанной проблемой."""
        identifier = require_text(identifier, "feedback")
        with self._read() as conn:
            _project(conn, project_id)
            return _find_feedback(conn, project_id, identifier)

    def triage_feedback(self, project_id: str, identifier: str, decision: str, basis: str,
                        impact_check: str | None = None) -> dict[str, Any]:
        """Записать решение владельца/Reviewer, не меняя исходное наблюдение.

        Для critical обязательны basis и impact-check. ``resolved`` доступно
        только после явного owner decision по каждой связанной области и
        закрытия связанных критичных проблем обычным аудитом; ``dismissed``
        для critical запрещено. Для wish решение не блокирует обычные задачи
        и не создаёт критичную проблему.
        """
        identifier = require_text(identifier, "feedback")
        decision = require_choice(decision, "decision", TRIAGE_DECISIONS)
        basis = require_text(basis, "basis")
        if impact_check is not None:
            impact_check = require_text(impact_check, "impact-check")
        with self._write() as conn:
            _project(conn, project_id)
            record = _find_feedback(conn, project_id, identifier)
            if record["severity"] == CRITICAL:
                if decision == "dismissed":
                    raise StateError(
                        f"{identifier}: critical нельзя закрыть как dismissed или свести к wish. "
                        "Закройте связанную критичную проблему аудитом, затем decision=resolved с basis и impact-check"
                    )
                if impact_check is None:
                    raise ValidationError("impact-check: для критичного feedback обязательна проверка влияния "
                                          "на затронутую миссию")
                if decision == "resolved":
                    if not record["scope_classified"]:
                        raise StateError(
                            f"{identifier}: decision=resolved недоступно, пока область не подтверждена "
                            "явным решением владельца через issue-type. " + record["next_action"]
                        )
                    if not record["related_issues_closed"]:
                        raise StateError(
                            f"{identifier}: decision=resolved недоступно, пока все связанные критичные проблемы "
                            "не закрыты обычным аудитом с подходящей проверкой. Можно записать decision=reviewed, "
                            "но миссию это не разблокирует. " + record["next_action"]
                        )
            details = {"feedback_id": identifier, "decision": decision, "basis": basis}
            if record["security_issue"]:
                details["security_issue"] = record["security_issue"]
            if impact_check is not None:
                details["impact_check"] = impact_check
            _add_event(conn, project_id, record["mission_id"], "tool_feedback_triaged", details=details)
            updated = _find_feedback(conn, project_id, identifier)
        next_action = feedback_owner_action(updated)
        if decision == "resolved":
            next_action = "Решение записано. " + next_action
        return {**updated, "next_action": next_action, "warning": FEEDBACK_DATA_WARNING}

    def export_feedback(self, project_id: str, *, tool: str | None = None, version: str | None = None,
                        severity: str | None = None, status: str | None = None,
                        confirm_reviewed: bool = False) -> dict[str, Any]:
        """Сформировать локальный JSON для ручной публикации, ничего не отправляя.

        Подтверждение ручной проверки — явный аргумент владельца. Программа
        не ищет секреты и не заявляет, что нашла все; экспорт не меняет статус
        критичного наблюдения и не закрывает связанную проблему.
        """
        if confirm_reviewed is not True:
            raise ValidationError("confirm-reviewed: перед экспортом вручную проверьте всё содержимое; "
                                  "автоматический фильтр не гарантирует отсутствие секрета")
        selected = self.list_feedback(project_id, tool=tool, version=version, severity=severity, status=status)
        return {
            "format": "arena-tool-feedback-v1",
            "project_id": project_id,
            "manual_review_required": True,
            "secret_scan": "not performed; manual review is mandatory",
            "publication_performed": False,
            "items": selected["items"],
            "warning": ("Перед публикацией вручную проверьте каждый текст, включая basis и impact-check. "
                        "Фильтра секретов нет. Экспорт не закрывает критичное замечание и не заменяет решение "
                        "владельца/Reviewer или обычный аудит критичной проблемы. " + FEEDBACK_DATA_WARNING),
        }

    # --- промпт и ответ ---------------------------------------------------------------------

    def _answer_file_path(self, project: dict[str, Any], step_id: str) -> str | None:
        """Точный ожидаемый путь файла ответа шага (D-010) — только bridge-проекту.

        Папка ``inbox`` лежит рядом с файлом базы, как ``outbox`` у ``handoff``;
        имя каноническое и выводится из ``step_id``. Остальным проектам путь не
        нужен: их промпты остаются байт-в-байт прежними.
        """
        if not _is_bridge_project(project):
            return None
        return str(self.path.absolute().parent / "inbox" / answer_file_name(step_id))

    def next_prompt(self, project_id: str, *, step_id: str | None = None,
                    card_id: str | None = None) -> str:
        """Промпт открытого шага: текущего (последовательно) или выбранного явно.

        Без селектора поведение прежнее, пока открыт один шаг. В параллельной
        миссии с несколькими открытыми шагами выбор «первого» был бы угадыванием:
        владелец называет шаг (``--step``) или карточку (``--card``), а отказ
        перечисляет готовые шаги, чтобы решение было из чего принять.

        Показ промпта — не выдача: база не меняется, журнал ``prompt_issued`` не
        пишется. Так страница промпта замороженного интерфейса остаётся
        читающей (её собственный тест требует неизменной базы), а границу
        переиздания плана фиксирует выдача — ``issue_prompt`` или
        ``handoff_prompt``.
        """
        with self._read() as conn:
            mission, step = self._resolve_open_step(conn, project_id, step_id, card_id)
            return build_prompt(self._prompt_view(conn, mission, step))

    def issue_prompt(self, project_id: str, *, step_id: str | None = None,
                     card_id: str | None = None) -> str:
        """Выдать промпт агенту: тот же текст, что у ``next_prompt``, плюс журнал.

        Запись ``prompt_issued`` — граница переиздания плана (критерий 5): после
        первой выдачи ``mission_proposal`` отклоняется даже в окне «промпт выдан,
        ответ ещё не принят». Выдача бывает командой ``prompt`` и карточкой
        ``handoff``; страница интерфейса только показывает промпт и базу не
        трогает, поэтому журнала не пишет.
        """
        with self._write() as conn:
            mission, step = self._resolve_open_step(conn, project_id, step_id, card_id)
            if _is_parallel(mission) and step["stage"] == process.EXECUTOR:
                _require_clean_git_tree(
                    _project(conn, project_id).get("repo_folder"),
                    f"Старт карточки {_step_card_id(mission, step)} параллельной миссии")
            text = build_prompt(self._prompt_view(conn, mission, step, issued=True))
            _record_prompt_issued(conn, step)
            return text

    def _prompt_view(self, conn: sqlite3.Connection, mission: sqlite3.Row,
                     step: sqlite3.Row, *, issued: bool = False) -> dict[str, Any]:
        """Данные промпта для ``build_prompt``: общая часть показа и выдачи.

        ``issued=True`` — промпт выдаётся (``issue_prompt``/``handoff_prompt``):
        гейт репетиции B0 добавляется в view как ``start_blockers`` (показывает
        промпт это или выдаёт — решает mocks.md note 2/6 ниже в prompts.py;
        показ ``next_prompt`` в журнал не пишет, но причину запрета старта
        показывает так же).
        """
        view = _view(conn, mission, step, lang=PROMPT_LANG)
        view["answer_file_path"] = self._answer_file_path(view["project"], step["id"])
        _append_start_blockers(view, issued=issued)
        return view

    def handoff_prompt(self, project_id: str, *, step_id: str | None = None,
                       card_id: str | None = None) -> dict[str, Any]:
        """Промпт открытого шага и его приметы — для карточки владельца (``handoff``).

        Тот же отбор шага и ``build_prompt``, что у ``next_prompt``, и та же
        запись о выдаче, что у ``issue_prompt``: карточка владельца выдаёт
        промпт. Публикацию файла техпромпта и показ карточки делает командная
        строка.
        """
        with self._write() as conn:
            mission, step = self._resolve_open_step(conn, project_id, step_id, card_id)
            if _is_parallel(mission) and step["stage"] == process.EXECUTOR:
                _require_clean_git_tree(
                    _project(conn, project_id).get("repo_folder"),
                    f"Старт карточки {_step_card_id(mission, step)} параллельной миссии")
            view = _view(conn, mission, step, lang=PROMPT_LANG)
            view["answer_file_path"] = self._answer_file_path(view["project"], step["id"])
            _append_start_blockers(view, issued=True)
            text = build_prompt(view)
            _record_prompt_issued(conn, step)
            label = view.get("session_label")
            return {
                "prompt": text,
                "project_id": project_id,
                "project_name": view["project"]["name"],
                "access_mode": view["project"].get("access_mode"),
                "host_name": view["project"].get("host_name"),
                "operator_note": view["project"].get("operator_note"),
                "mission_id": mission["id"],
                "step_id": step["id"],
                "step_number": step["number"],
                "stage": step["stage"],
                "role": process.role_of(step["stage"]),
                "card_id": _step_card_id(mission, step),
                "card_title": view["current"]["card"]["title"] if view["current"] else None,
                "attempt": step["attempt"],
                "session_label": label["label"] if label else None,
            }

    def _resolve_open_step(self, conn: sqlite3.Connection, project_id: str,
                           step_id: str | None, card_id: str | None) -> tuple[sqlite3.Row, sqlite3.Row]:
        """Активная миссия и выбранный открытый шаг: общая часть prompt и handoff."""
        if step_id is not None and card_id is not None:
            raise ValidationError("Укажите только один параметр: step_id или card_id.")
        mission = _require_active_mission(conn, project_id)
        if mission["status"] == "blocked":
            raise StateError(
                f"Миссия заблокирована ({mission['stop_reason']}). Промпты не выдаются: "
                "снимите блокировку командой resume после устранения причины.")
        if mission["paused"]:
            raise StateError("Процесс приостановлен. Продолжите его командой resume.")
        if step_id is not None:
            step = _require_step(conn, project_id, step_id)
            if step["mission_id"] != mission["id"]:
                raise StateError(
                    f"Шаг {step_id} принадлежит миссии {step['mission_id']}, а активна {mission['id']}. "
                    "Промпт выдаётся только открытому шагу активной миссии."
                )
            if step["status"] != "open":
                raise StateError(
                    f"Шаг {step_id} уже закрыт ({step['status']}): промпт для закрытого шага не выдаётся. "
                    "Его ответ и событие покажет history --step."
                )
            return mission, step
        open_steps = conn.execute(
            "SELECT * FROM steps WHERE mission_id = ? AND status = 'open' ORDER BY number",
            (mission["id"],)).fetchall()
        if card_id is not None:
            index = _card_index_by_id(mission, card_id)
            step = next((row for row in open_steps if row["card_index"] == index), None)
            if step is None:
                raise StateError(_card_not_ready_reason(conn, mission, index, card_id))
            return mission, step
        if not open_steps:
            raise StateError(
                f"У миссии {mission['id']} нет открытого шага: вероятно, после migrate базу изменяла "
                "версия 0.1.0. Остановите миссию командой stop и начните новую."
            )
        if len(open_steps) > 1:
            listed = "; ".join(_open_step_ref(row, mission) for row in open_steps)
            raise StateError(
                f"В параллельной миссии открыто шагов: {listed}. Промпт каждого выдаёт prompt "
                "с --step <id> или --card <id>; без выбора программа его не угадывает."
            )
        return mission, open_steps[0]

    def apply_result(self, payload: Any, *, answer_filename: str | None = None) -> dict[str, Any]:
        """Принять ответ агента на открытый шаг.

        Проверка шага и переход выполняются в одной транзакции, поэтому из двух
        одновременных ответов на один шаг принят будет ровно один.
        ``answer_filename`` — имя файла прямого ``apply --file``: для
        bridge-проекта новый ответ принимается только под каноническим именем
        ``answer-<step_id>.json`` (D-010); без файла (stdin, ``--json``, UI)
        проверки имени нет.
        """
        envelope = read_envelope(payload)
        with self._write() as conn:
            step = _step(conn, envelope["step_id"])
            if step is None:
                raise StateError(
                    "step_id: такого шага в этой базе нет. Проверьте --db и то, что агент скопировал "
                    "step_id из промпта без изменений."
                )
            for field in ("project_id", "mission_id"):
                if envelope[field] != step[field]:
                    raise ValidationError(f"{field}: не совпадает с шагом {step['id']}; ожидается {step[field]}")
            mission = conn.execute("SELECT * FROM missions WHERE id = ?", (step["mission_id"],)).fetchone()
            _check_answer_filename(conn, step, answer_filename)
            if step["status"] != "open":
                return _repeat_of_closed_step(conn, step, payload)
            if mission["status"] == "blocked":
                raise StateError(
                    f"Миссия заблокирована ({mission['stop_reason']}), ответ не применён. "
                    "Снимите блокировку командой resume: шаг и счётчики сохранены.")
            if mission["paused"]:
                raise StateError(
                    "Процесс приостановлен, ответ не применён. После resume этот же ответ можно применить: "
                    "шаг остаётся открытым."
                )
            expected = process.EXPECTED_ANSWER[step["stage"]]
            # D-6/D-7: шаг Executor принимает feedback вместо результата, а до
            # первого промпта Executor — ещё и перевыдачу плана (mission_proposal).
            if envelope["type"] != expected and not (
                    step["stage"] == process.EXECUTOR and envelope["type"] in ("executor_feedback", "mission_proposal")
                    and (envelope["type"] == "executor_feedback"
                         or not _executor_prompt_issued(conn, mission["id"]))):
                raise StateError(f"type: на шаге {step['id']} ожидается ответ {expected}, а не {envelope['type']}")
            view = _view(conn, mission, step)
            feedback = read_tool_feedback(payload)
            transition = process.decide(view, payload)
            _check_feedback_transition(conn, view, transition, feedback)
            return _advance(conn, view, transition, payload, feedback)

    def validate_result(self, payload: Any, *, answer_filename: str | None = None) -> dict[str, Any]:
        """Проверить ответ на открытый шаг, ничего не применяя и не записывая.

        Проверки те же, что в ``apply_result`` до перехода: конверт, шаг,
        проект и миссия, статус шага, пауза, ожидаемый тип ответа, схема по
        ``process.decide`` и ограничения на tool_feedback. Разница только в
        том, что работа идёт в читающей транзакции, а ``_advance`` не
        выполняется, поэтому база остаётся байт-в-байт прежней. Если шаг уже
        закрыт принятым ответом, его повтор валиден так же, как в apply.
        """
        envelope = read_envelope(payload)
        with self._read() as conn:
            step = _step(conn, envelope["step_id"])
            if step is None:
                raise StateError(
                    "step_id: такого шага в этой базе нет. Проверьте --db и то, что агент скопировал "
                    "step_id из промпта без изменений."
                )
            for field in ("project_id", "mission_id"):
                if envelope[field] != step[field]:
                    raise ValidationError(f"{field}: не совпадает с шагом {step['id']}; ожидается {step[field]}")
            mission = conn.execute("SELECT * FROM missions WHERE id = ?", (step["mission_id"],)).fetchone()
            _check_answer_filename(conn, step, answer_filename)
            if step["status"] != "open":
                _repeat_of_closed_step(conn, step, payload)
                return {"valid": True, "duplicate": True, "type": envelope["type"], "step_id": step["id"]}
            if mission["status"] == "blocked":
                raise StateError(
                    f"Миссия заблокирована ({mission['stop_reason']}), ответ сейчас неприменим. "
                    "Снимите блокировку командой resume: шаг и счётчики сохранены.")
            if mission["paused"]:
                raise StateError(
                    "Процесс приостановлен, ответ сейчас неприменим. После resume этот же ответ можно "
                    "применить: шаг остаётся открытым."
                )
            expected = process.EXPECTED_ANSWER[step["stage"]]
            # D-6/D-7: шаг Executor принимает feedback вместо результата, а до
            # первого промпта Executor — ещё и перевыдачу плана (mission_proposal).
            if envelope["type"] != expected and not (
                    step["stage"] == process.EXECUTOR and envelope["type"] in ("executor_feedback", "mission_proposal")
                    and (envelope["type"] == "executor_feedback"
                         or not _executor_prompt_issued(conn, mission["id"]))):
                raise StateError(f"type: на шаге {step['id']} ожидается ответ {expected}, а не {envelope['type']}")
            view = _view(conn, mission, step)
            feedback = read_tool_feedback(payload)
            transition = process.decide(view, payload)
            _check_feedback_transition(conn, view, transition, feedback)
            return {"valid": True, "type": envelope["type"], "step_id": step["id"]}

    def has_paused_mission(self) -> bool:
        """Есть ли активная миссия на паузе или в blocked: дежурная приёмка (watch) там не работает."""
        with self._read() as conn:
            return conn.execute(
                "SELECT 1 FROM missions WHERE status IN ('active', 'blocked')"
                " AND (paused != 0 OR status = 'blocked') LIMIT 1").fetchone() is not None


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
    if current.get("open_steps"):
        refs = ", ".join(item["step_id"] for item in current["open_steps"])
        now_at = f"Сейчас открыты шаги: {refs}."
    elif current["step_id"]:
        now_at = f"Текущий шаг — {current['step_id']}."
    else:
        now_at = "Открытых шагов у миссии нет."
    raise StateError(f"Ответ устарел и не применён: шаг {step['id']} {how}. {now_at} {current['next_action']}")


def _executor_prompt_issued(conn: sqlite3.Connection, mission_id: str) -> bool:
    """Выдан ли первый промпт Executor этой миссии (журнал ``prompt_issued``).

    Граница переиздания плана по критерию 5: пока записи нет, план ещё не у
    исполнителя и ``mission_proposal`` допустим; как только запись появилась,
    перевыдача запрещена — в том числе в окне «промпт выдан, ответ ещё не принят».
    """
    return conn.execute(
        "SELECT 1 FROM events WHERE mission_id = ? AND event_type = 'prompt_issued'",
        (mission_id,),
    ).fetchone() is not None


def _has_executor_answer(conn: sqlite3.Connection, mission_id: str) -> bool:
    """Принят ли хоть один ответ Executor (результат или feedback) этой миссии."""
    return conn.execute(
        "SELECT 1 FROM steps JOIN answers ON answers.step_id = steps.id"
        " WHERE steps.mission_id = ? AND steps.stage = ? LIMIT 1",
        (mission_id, process.EXECUTOR)).fetchone() is not None


def _cards_with_fix_cards(conn: sqlite3.Connection, mission_id: str,
                          fix_cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """cards_json принятого плана плюс fix-карточки возврата (D-016) в хвост.

    Покрытие замечаний проверено на валидации ответа; здесь второй барьер:
    id обязаны оставаться уникальными, а ``covers_remarks`` в хранение не
    попадает (остаётся в деталях события final_return_applied).
    """
    row = conn.execute("SELECT cards_json FROM missions WHERE id = ?", (mission_id,)).fetchone()
    cards = json.loads(row["cards_json"] or "[]")
    ids = {card["id"] for card in cards}
    for fix in fix_cards:
        if fix["id"] in ids:
            raise ValidationError(f"fix_cards: карточка {fix['id']} уже есть в принятом плане")
        ids.add(fix["id"])
        cards.append({key: value for key, value in fix.items() if key != "covers_remarks"})
    return cards


def _cards_with_revision(view: dict[str, Any], revised_card: dict[str, Any]) -> list[dict[str, Any]]:
    """cards_json с одной заменённой карточкой (resolution revise_card).

    Покрытие критериев миссии перепроверяется здесь же — в той же транзакции,
    что и замена cards_json: ревизия проверяется вместе со всеми карточками
    миссии, и если после замены критерий остался без покрытия, отказ откатывает
    всю запись (answers проверяет то же самое до записи — это второй барьер).
    """
    cards = [revised_card if record["card"]["id"] == revised_card["id"] else record["card"]
             for record in view["cards"]]
    require_criterion_coverage(cards, view["mission"].get("criteria"))
    # Ревизия не должна молча вернуть в параллельный план пересечение
    # allowed_paths одновременно готовых карточек (D-014).
    if _is_parallel(view["mission"]):
        require_disjoint_allowed_paths(cards)
    return cards


def _advance(conn: sqlite3.Connection, view: dict[str, Any], transition: Transition,
             payload: dict[str, Any], feedback: list[dict[str, str]] | None = None) -> dict[str, Any]:
    """Записать ответ, его feedback и все переходы в одну транзакцию."""
    feedback = feedback or []
    project_id, mission_id, step = view["project"]["id"], view["mission"]["id"], view["step"]
    # Регистрация фазы находится в той же транзакции, что ответ, миссия и
    # карточки. Любая ошибка гейтов откатывает и phase_created, и proposal.
    phase = None
    if (transition.event == "mission_proposal_applied" and transition.proposal
            and transition.proposal.get("phase") is not None):
        phase = _apply_phase(conn, project_id, transition.proposal["phase"])
    # card-5: сохраняем revision_kind в payload для replay.
    # card-6 (критерий 7): отпечаток считаем по присланному ответу, без
    # дописанного программой revision_kind — иначе повтор уже принятого ответа
    # с revise_card сравнивался бы с другим отпечатком и получал отказ «ответ
    # устарел» вместо дубля. revision_kind остаётся в payload_json: replay и
    # бюджеты читают его оттуда и не зависят от отпечатка.
    payload_for_db = payload
    if transition.revision_kind:
        payload_for_db = {**payload, "revision_kind": transition.revision_kind}
    conn.execute("INSERT INTO answers (step_id, fingerprint, payload_json, created_at) VALUES (?, ?, ?, ?)",
                 (step["id"], fingerprint(payload), json.dumps(payload_for_db, ensure_ascii=False), now()))
    conn.execute("UPDATE steps SET status = 'answered', closed_at = ? WHERE id = ?", (now(), step["id"]))

    opened = [_open_issue(conn, view, issue) for issue in transition.opened_issues]
    feedback_links, feedback_opened = _record_tool_feedback(conn, view, feedback)
    opened.extend(feedback_opened)
    # В параллельной миссии другая проверка могла закрыть ту же проблему, пока
    # этот промпт был выдан: её запись о закрытии не перезаписываем (ответ этого
    # шага с основанием всё равно сохранён целиком в answers). Проблемы, закрытые
    # в базе, но снова открытые по области (см. _load_issues), сюда не попадают:
    # view["closed_issues"] — только эффективно закрытые на момент ответа.
    already_closed_ids = {issue["id"] for issue in view["closed_issues"]}
    actually_closed: list[str] = []
    already_closed: list[str] = []
    for issue_id, basis in transition.closed_issues.items():
        if issue_id in already_closed_ids:
            already_closed.append(issue_id)
            continue
        conn.execute(
            "UPDATE security_issues SET status = 'closed', closed_step_id = ?, closed_sha = ?, closed_basis = ?,"
            " closed_at = ? WHERE project_id = ? AND number = ?",
            (step["id"], view["result"]["sha"], basis, now(), project_id, _issue_number(issue_id)))
        actually_closed.append(issue_id)

    # D-11: замечания pass аудитора регистрируются минорами в реестре проекта,
    # а диспозиции финальной приёмки применяются к реестру — всё в той же
    # транзакции, что ответ и переход.
    registered_minors: list[str] = []
    if transition.event == "auditor_pass" and transition.minor_remarks:
        registered_minors = _register_minors(conn, view, transition.minor_remarks)
    if transition.event == "final_acceptance_applied":
        _apply_minor_dispositions(conn, view, transition.details.get("minor_dispositions", []))
    # Этап 4, card-2: skill_candidates из ответа исполнителя сохраняются в inbox.
    if transition.event == "executor_result_applied" and transition.details.get("skill_candidates"):
        _save_skill_candidates(conn, project_id, mission_id, step["id"],
                               transition.details["skill_candidates"])

    if process.is_parallel(view):
        return _advance_parallel(conn, view, transition, opened, actually_closed, already_closed,
                                 feedback_links, feedback, phase=phase,
                                 minor_remarks=registered_minors)

    changes: dict[str, Any] = {
        "stage": transition.stage,
        "status": {process.COMPLETED: "completed", process.STOPPED: "stopped"}.get(transition.stage, "active"),
        "current_card_index": transition.card_index,
        "attempt": transition.attempt,
        "clarifications_used": transition.clarifications_used,
        "stop_kind": transition.stop_kind,
        "stop_reason": transition.stop_reason,
    }
    if transition.blocked:
        # D-7: статус blocked; шаг-продолжение открывается замороженным ниже.
        changes["status"] = "blocked"
    if transition.proposal:
        changes["goal"] = transition.proposal["goal"]
        changes["cards_json"] = json.dumps(transition.proposal["cards"], ensure_ascii=False)
        # Объект phase связывает миссию с новой/существующей фазой. Отсутствующий
        # или null блок не меняет привязку: у legacy-миссии она остаётся NULL,
        # а у миссии, созданной с phase_id, привязка не теряется. У несхемы 6
        # колонки нет, и прежний ответ без фазы всё равно должен применяться.
        if phase is not None and "phase_id" in view["mission"].keys():
            changes["phase_id"] = phase["id"]
    elif transition.revised_card:
        # Resolution revise_card: заменяется только эта карточка (новая версия
        # уже несёт version+1); остальные и цель миссии не трогаются.
        changes["cards_json"] = json.dumps(
            _cards_with_revision(view, transition.revised_card), ensure_ascii=False)
    elif transition.fix_cards:
        # D-016: fix-карточки дописываются в конец принятого плана; принятые
        # карточки не меняются. covers_remarks хранится только в событии
        # перехода, в cards_json карточка — обычная карточка плана.
        changes["cards_json"] = json.dumps(
            _cards_with_fix_cards(conn, mission_id, transition.fix_cards), ensure_ascii=False)
    _update_mission(conn, mission_id, **{
        name: value for name, value in changes.items() if value is not None or name == "phase_id"
    })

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
    if phase is not None:
        details["phase_id"] = phase["id"]
    if feedback:
        details["tool_feedback"] = [link["id"] for link in feedback_links]
        details["tool_feedback_links"] = feedback_links
    if transition.blocked:
        details["blocked"] = True
    if registered_minors:
        details["minor_remarks"] = registered_minors
    if transition.stop_kind:
        details.update(stop_kind=transition.stop_kind, stop_reason=transition.stop_reason)
    _add_event(conn, project_id, mission_id, transition.event, step["stage"], transition.stage, details,
               answer_step_id=step["id"])
    unchanged = [] if not transition.closed_issues else [
        f"{issue['id']}: {issue['note']}." for issue in _load_issues(conn, project_id)
        if issue["id"] in transition.closed_issues and issue["note"]]
    warning = " ".join([*([transition.warning] if transition.warning else []), *unchanged,
                        _feedback_warning(feedback_links)])
    return {
        "applied": True,
        "duplicate": False,
        "message": f"Ответ принят на шаге {step['id']}.",
        **({"warning": warning} if warning else {}),
        "opened_security_issues": opened,
        "closed_security_issues": list(transition.closed_issues),
        **({"minor_remarks": registered_minors} if registered_minors else {}),
        **({"tool_feedback": [link["id"] for link in feedback_links],
            "tool_feedback_links": feedback_links} if feedback else {}),
        **_position(conn, mission_id),
    }


def _require_clean_git_tree(folder: str | None, what: str) -> None:
    """Отказ старта/синхронизации параллельной карточки при грязном дереве (D-014).

    Проверяется только заданная папка репозитория проекта на этой машине:
    нет папки, нет git или папка не рабочее дерево — проверять нечего (прежнее
    поведение). Непустой ``git status --porcelain`` — отказ с именованием
    файлов; force checkout/clean/reset программа не выполняет никогда —
    владелец сам приводит дерево в порядок и повторяет действие.
    """
    if not folder or not Path(folder).is_dir():
        return
    try:
        probe = subprocess.run(["git", "-C", folder, "rev-parse", "--is-inside-work-tree"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=30, check=False)
        if probe.returncode != 0 or probe.stdout.strip() != "true":
            return
        shown = subprocess.run(["git", "-C", folder, "status", "--porcelain"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return
    if shown.returncode != 0:
        return
    lines = [line for line in shown.stdout.splitlines() if line.strip()]
    if lines:
        raise ValidationError(
            f"{what}: дерево {folder} не чистое (git status --porcelain):\n"
            + "\n".join(lines)
            + "\nПриведите дерево в порядок вручную и повторите: программа "
              "force checkout/clean/reset не выполняет и чужие правки не трогает.")


def _advance_parallel(conn: sqlite3.Connection, view: dict[str, Any], transition: Transition,
                        opened: list[str], actually_closed: list[str], already_closed: list[str],
                        feedback_links: list[dict[str, str | None]],
                        feedback: list[dict[str, str]], *, phase: dict[str, Any] | None = None,
                        minor_remarks: list[str] | None = None) -> dict[str, Any]:
    """Параллельный переход: следующий шаг открывается карточке-субъекту, а pass —
    ещё и карточкам, чьи зависимости выполнены. Счётчики миссии не трогаются:
    попытка и разъяснения у каждой карточки свои и выводятся из её шагов."""
    project_id, mission_id, step = view["project"]["id"], view["mission"]["id"], view["step"]
    changes: dict[str, Any] = {
        "stage": (process.FINAL if transition.stage == process.FINAL else
                  {process.COMPLETED: process.COMPLETED, process.STOPPED: process.STOPPED}
                  .get(transition.stage, process.PARALLEL)),
        "status": {process.COMPLETED: "completed", process.STOPPED: "stopped"}.get(transition.stage, "active"),
        "stop_kind": transition.stop_kind,
        "stop_reason": transition.stop_reason,
    }
    if transition.blocked:
        # D-7: статус blocked; шаг-продолжение открывается замороженным ниже.
        changes["status"] = "blocked"
    if transition.proposal:
        changes["goal"] = transition.proposal["goal"]
        changes["cards_json"] = json.dumps(transition.proposal["cards"], ensure_ascii=False)
        if phase is not None and "phase_id" in view["mission"].keys():
            changes["phase_id"] = phase["id"]
    elif transition.revised_card:
        changes["cards_json"] = json.dumps(
            _cards_with_revision(view, transition.revised_card), ensure_ascii=False)
    elif transition.fix_cards:
        # D-016 (параллельная ветка): fix-карточки дописываются в хвост плана;
        # принятые карточки и их интегрированные результаты не меняются.
        changes["cards_json"] = json.dumps(
            _cards_with_fix_cards(conn, mission_id, transition.fix_cards), ensure_ascii=False)
    _update_mission(conn, mission_id, **{
        name: value for name, value in changes.items() if value is not None or name == "phase_id"
    })

    next_step_ids: list[str] = []
    cancelled_ids: list[str] = []
    if transition.stage == process.STOPPED:
        # Исчерпание попыток/разъяснений одной карточки останавливает миссию целиком:
        # зависимые от неё карточки всё равно никогда не откроются, а молча ждать
        # в status было бы хуже, чем явная остановка с причиной (как последовательно).
        cancelled_ids = _cancel_open_steps(conn, mission_id)
    elif transition.stage == process.COMPLETED:
        cancelled_ids = _cancel_open_steps(conn, mission_id)
    elif transition.stage == process.FINAL:
        next_step_ids = [_open_step(conn, project_id, mission_id, process.FINAL)]
    elif transition.event in ("mission_proposal_applied", "auditor_pass", "final_return_applied"):
        if transition.event == "mission_proposal_applied":
            # Перевыдача плана до первого промпта Executor: прежние открытые
            # executor-шаги закрываются отменой, карточки откроются заново.
            cancelled_ids = _cancel_open_steps(conn, mission_id)
        # Старт карточек (proposal) и синхронизация зависимой карточки (pass
        # зависимости) отказываются при грязном дереве — до открытия шагов,
        # транзакция откатит и сам принятый ответ (D-014). Возврат на доработку
        # (D-016) открывает только новые fix-карточки, эпоха — текущий шаг.
        _require_clean_git_tree(
            view["project"].get("repo_folder"),
            "Старт карточек параллельной миссии" if transition.event == "mission_proposal_applied"
            else "Синхронизация зависимой карточки параллельной миссии")
        fresh = conn.execute("SELECT * FROM missions WHERE id = ?", (mission_id,)).fetchone()
        # Эпоха плана: шаги старого плана (номер <= шага, принявшего proposal)
        # не считаются при открытии карточек нового плана.
        plan_after = step["number"] if transition.event in (
            "mission_proposal_applied", "final_return_applied") else _plan_epoch(conn, mission_id)
        next_step_ids = _open_ready_cards(conn, fresh, plan_after=plan_after)
    else:
        subject = transition.card_index
        assert subject is not None  # параллельные переходы всегда называют свою карточку
        if transition.stage == process.EXECUTOR:
            next_step_ids = [_open_step(conn, project_id, mission_id, transition.stage,
                                        card_index=subject, attempt=transition.attempt)]
        elif transition.stage == process.AUDITOR:
            next_step_ids = [_open_step(conn, project_id, mission_id, transition.stage,
                                        card_index=subject, attempt=step["attempt"],
                                        audited_step_id=transition.audited_step_id)]
        else:  # CLARIFICATION и FEEDBACK: шаг Reviewer по карточке-субъекту
            next_step_ids = [_open_step(conn, project_id, mission_id, transition.stage,
                                        card_index=subject, attempt=step["attempt"],
                                        audited_step_id=transition.audited_step_id)]

    details = {**transition.details, "execution_mode": process.PARALLEL_MODE,
               "opened_security_issues": opened, "closed_security_issues": actually_closed,
               "next_step_id": next_step_ids[0] if next_step_ids else None,
               "next_step_ids": next_step_ids}
    if phase is not None:
        details["phase_id"] = phase["id"]
    if already_closed:
        details["already_closed_security_issues"] = already_closed
    if cancelled_ids:
        details["cancelled_step_ids"] = cancelled_ids
    if minor_remarks:
        details["minor_remarks"] = minor_remarks
    if feedback:
        details["tool_feedback"] = [link["id"] for link in feedback_links]
        details["tool_feedback_links"] = feedback_links
    if transition.blocked:
        details["blocked"] = True
    if transition.stop_kind:
        details.update(stop_kind=transition.stop_kind, stop_reason=transition.stop_reason)
    _add_event(conn, project_id, mission_id, transition.event, step["stage"], transition.stage, details,
               answer_step_id=step["id"])
    parts = [transition.warning] if transition.warning else []
    if already_closed:
        parts.append(
            f"Проблемы {', '.join(already_closed)} уже закрыты параллельной проверкой, пока этот шаг был "
            "открыт: запись о закрытии не перезаписана, основание этого ответа сохранено в его payload.")
    parts.append(_feedback_warning(feedback_links))
    warning = " ".join(part for part in parts if part)
    return {
        "applied": True,
        "duplicate": False,
        "message": f"Ответ принят на шаге {step['id']}.",
        **({"warning": warning} if warning else {}),
        "opened_security_issues": opened,
        "closed_security_issues": actually_closed,
        **({"minor_remarks": minor_remarks} if minor_remarks else {}),
        "next_step_ids": next_step_ids,
        **({"already_closed_security_issues": already_closed} if already_closed else {}),
        **({"tool_feedback": [link["id"] for link in feedback_links],
            "tool_feedback_links": feedback_links} if feedback else {}),
        **_position(conn, mission_id),
    }


def _cancel_open_steps(conn: sqlite3.Connection, mission_id: str) -> list[str]:
    rows = conn.execute("SELECT id FROM steps WHERE mission_id = ? AND status = 'open' ORDER BY number",
                        (mission_id,)).fetchall()
    conn.execute("UPDATE steps SET status = 'cancelled', closed_at = ? WHERE mission_id = ? AND status = 'open'",
                 (now(), mission_id))
    return [row["id"] for row in rows]


def _plan_epoch(conn: sqlite3.Connection, mission_id: str) -> int:
    """Номер шага, принявшего последний proposal: шаги <= него — старый план."""
    row = conn.execute(
        "SELECT steps.number FROM events JOIN steps ON steps.id = events.answer_step_id"
        " WHERE events.mission_id = ? AND events.event_type = 'mission_proposal_applied'"
        " ORDER BY events.id DESC LIMIT 1", (mission_id,)).fetchone()
    return row[0] if row else 0


def _open_ready_cards(conn: sqlite3.Connection, mission: sqlite3.Row, *,
                      plan_after: int = 0) -> list[str]:
    """Открыть executor первой попытки карточкам без единого шага, чьи зависимости приняты."""
    records, _, _ = _replay(conn, mission)
    accepted_ids = {record["card"]["id"] for record in records if record["accepted"] is not None}
    opened: list[str] = []
    for index, record in enumerate(records):
        if record["accepted"] is not None:
            continue
        if any(dep not in accepted_ids for dep in record["card"].get("depends_on") or []):
            continue
        # Шаги старого плана (номер <= эпохи последнего proposal) и отменённые
        # не считаются: перевыдача плана (D-7) открывает карточки заново.
        if conn.execute("SELECT 1 FROM steps WHERE mission_id = ? AND card_index = ?"
                        " AND status != 'cancelled' AND number > ?",
                        (mission["id"], index, plan_after)).fetchone():
            continue
        opened.append(_open_step(conn, mission["project_id"], mission["id"], process.EXECUTOR,
                                 card_index=index, attempt=1))
    return opened


def _check_feedback_transition(conn: sqlite3.Connection, view: dict[str, Any], transition: Transition,
                               feedback: list[dict[str, str]]) -> None:
    """Не дать pass/accept обойти критичное замечание об инструменте.

    Обычное пожелание не участвует в переходе. Критичное наблюдение при
    pass/accept не сохраняется: агент должен вернуть допустимый rework,
    clarification или reject с тем же наблюдением. При итоговой приёмке также
    проверяется, что прежние критичные наблюдения этой миссии вручную
    разобраны владельцем/Reviewer после owner decision и закрытия связанных
    проблем. На другие проекты это ограничение не распространяется.
    """
    allowed_concerns = process.possible_concerns(view)
    for index, item in enumerate(feedback):
        if item["severity"] == CRITICAL and item["concerns"] not in allowed_concerns:
            raise ValidationError(
                f"tool_feedback[{index}].concerns: «{item['concerns']}» не может быть установлено по данным "
                f"этого шага; допустимы: {', '.join(allowed_concerns)}. Не угадывайте область проблемы"
            )
    critical = [item for item in feedback if item["severity"] == CRITICAL]
    if critical and (transition.event == "auditor_pass" or transition.stage == process.COMPLETED):
        raise ValidationError(
            "critical tool_feedback нельзя объединять с pass или accept: ответ не применён и ничего не сохранено. "
            "Верните rework/clarification для аудитора или reject для Reviewer с тем же tool_feedback; "
            "критичное замечание нельзя понизить до wish или закрыть экспортом"
        )
    if transition.stage != process.COMPLETED:
        return
    pending = [
        record for record in _feedback_records(conn, view["project"]["id"])
        if record["severity"] == CRITICAL and record["status"] != "resolved"
    ]
    if pending:
        names = ", ".join(record["id"] for record in pending)
        unconfirmed = next((record for record in pending if not record["scope_classified"]), None)
        if unconfirmed is not None:
            raise ValidationError(
                f"accept невозможен: критичное замечание {unconfirmed['id']} не имеет подтверждённой владельцем области. "
                + unconfirmed["next_action"]
            )
        raise ValidationError(
            f"accept невозможен: критичные замечания об инструментах {names} этого проекта ещё не разобраны. "
            "Сначала закройте все связанные критичные проблемы обычным аудитом, затем выполните feedback-triage "
            "с decision=resolved, основанием и impact-check. Экспорт и публикация этого не заменяют"
        )


def _record_tool_feedback(conn: sqlite3.Connection, view: dict[str, Any],
                          feedback: list[dict[str, str]]) -> tuple[list[dict[str, str | None]], list[str]]:
    """Создать ссылки и, для critical, обычную критичную проблему проекта.

    Все операции вызываются из ``_advance`` между INSERT answer и INSERT event,
    поэтому SQLite откатит ответ, проблему и feedback вместе при любом сбое.
    """
    links: list[dict[str, str | None]] = []
    opened: list[str] = []
    for index, item in enumerate(feedback):
        identifier = feedback_id(view["step"]["id"], index)
        security_issue = None
        if item["severity"] == CRITICAL:
            description = (f"{identifier}: критичное замечание об инструменте {item['tool']} ({item['version']}): "
                           f"{item['actual']}")
            security_issue = _open_issue(conn, view, {
                "description": description, "concerns": item.get("concerns", UNCLEAR),
            })
            opened.append(security_issue)
        links.append({"id": identifier, "security_issue": security_issue})
    return links, opened


def _feedback_warning(links: list[dict[str, str | None]]) -> str:
    critical = [link for link in links if link["security_issue"]]
    if not critical:
        return ""
    names = ", ".join(f"{link['id']} → {link['security_issue']}" for link in critical)
    return (f"Критичное feedback сохранено как критичные проблемы: {names}. Владелец и Reviewer видят его в "
            "status, промптах и feedback-list. Закрыть проблему может только существующий аудит с основанием; "
            "агентское code/text нужно явно подтвердить владельцем через issue-type --confirm (unclear требует "
            "выбора code/text/both). После этого нужен feedback-triage с impact-check. Публичный экспорт не закрывает замечание")


def _open_step(conn: sqlite3.Connection, project_id: str, mission_id: str, stage: str, *,
               card_index: int | None = None, attempt: int | None = None,
               audited_step_id: str | None = None) -> str:
    # Схемы 2–3 гарантировали один открытый шаг частичным индексом; параллельной
    # миссии он мешает. Все записи идут одной IMMEDIATE-транзакцией, поэтому для
    # последовательной миссии проверку можно делать здесь, внутри транзакции:
    # второй открытый шаг не появится, а параллельная миссия открывается честно.
    row = conn.execute("SELECT execution_mode FROM missions WHERE id = ?", (mission_id,)).fetchone()
    if row is not None and row[0] != process.PARALLEL_MODE:
        if conn.execute("SELECT 1 FROM steps WHERE mission_id = ? AND status = 'open'",
                        (mission_id,)).fetchone():
            raise StateError(
                "Внутренняя ошибка: у последовательной миссии не должно быть второго открытого шага.")
    number = conn.execute("SELECT COUNT(*) FROM steps WHERE mission_id = ?", (mission_id,)).fetchone()[0] + 1
    step_id = f"step-{number}-{uuid.uuid4().hex[:16]}"
    conn.execute(
        "INSERT INTO steps (id, project_id, mission_id, number, stage, card_index, attempt, audited_step_id,"
        " status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)",
        (step_id, project_id, mission_id, number, stage, card_index, attempt, audited_step_id, now()))
    return step_id


def _open_issue(conn: sqlite3.Connection, view: dict[str, Any], issue: dict[str, str]) -> str:
    project_id = view["project"]["id"]
    number = conn.execute("SELECT COUNT(*) FROM security_issues WHERE project_id = ?",
                          (project_id,)).fetchone()[0] + 1
    card_id = view["current"]["card"]["id"] if view["current"] else None
    # Аудитор смотрит один результат, итоговая приёмка — принятые результаты всех карточек.
    checked = ([view["result"]] if view["result"] else [record["accepted"] for record in view["cards"]])
    checked = [result for result in checked if result is not None]
    conn.execute(
        "INSERT INTO security_issues (project_id, number, mission_id, card_id, description, concerns,"
        " opened_step_id, opened_sha, opened_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (project_id, number, view["mission"]["id"], card_id, issue["description"], issue["concerns"],
         view["step"]["id"], _code_sha(checked), now()))
    return f"sec-{number}"


def _other_records(conn: sqlite3.Connection, project_id: str, issue: dict[str, Any]) -> list[dict[str, Any]]:
    """Другие записи той же проблемы."""
    return [other for other in _load_issues(conn, project_id) if other["id"] in issue["same_as"]]


def _add_second_record(conn: sqlite3.Connection, project_id: str, issue: dict[str, Any], concerns: str,
                       reason: str) -> str:
    """Записать ту же проблему для второй области. Где и когда её нашли, остаётся как в первой записи."""
    for other in _other_records(conn, project_id, issue):
        if process.area(other["concerns"]) == concerns:
            raise StateError(f"Вторая запись об этой проблеме уже есть: {other['id']}, concerns: {other['concerns']}. "
                             "Укажите тип у каждой записи отдельно.")
    number = conn.execute("SELECT COUNT(*) FROM security_issues WHERE project_id = ?",
                          (project_id,)).fetchone()[0] + 1
    conn.execute(
        "INSERT INTO security_issues (project_id, number, mission_id, card_id, description, concerns,"
        " concerns_reason, opened_step_id, opened_sha, opened_at)"
        " SELECT project_id, ?, mission_id, card_id, description, ?, ?, opened_step_id, opened_sha, opened_at"
        " FROM security_issues WHERE project_id = ? AND number = ?",
        (number, concerns, reason, project_id, _issue_number(issue["id"])))
    return f"sec-{number}"


def _type_report(conn: sqlite3.Connection, project_id: str, before: dict[str, Any],
                 added_id: str | None) -> dict[str, Any]:
    """Что изменило решение владельца и что делать дальше. Прошлые проверки и приёмка сами не повторяются."""
    issue = _issue(conn, project_id, before["id"])
    added = {"added_issue": _issue(conn, project_id, added_id)} if added_id else {}
    said = [f"Появилась вторая запись — {added_id}."] if added else []
    said.append(f"Ваше решение о {issue['id']}: "
                f"{process.type_meaning(issue['concerns'], _other_records(conn, project_id, issue))}. Это ваше мнение, "
                "а не проверка.")
    if (before["status"], issue["status"]) == ("closed", "open"):
        said.append(f"{issue['id']} снова открыта. Запись о закрытии и прошлая приёмка остались в истории, но заново "
                    "ничего не проверено.")
    elif (before["status"], issue["status"]) == ("open", "closed"):
        said.append(f"{issue['id']} снова считается закрытой и приёмке не мешает: после вашего решения засчитано "
                    f"прежнее закрытие ({issue['closed_context']}). Новой проверки не было.")
    if _active_mission(conn, project_id):
        said.append("Если промпт текущего шага уже выдан, получите его заново: требования к ответу могли измениться.")
    elif added or issue["status"] == "open":
        said.append("Закрыть открытую проблему может только проверка в новой миссии: команда new-mission.")
    elif before["status"] == "closed":
        said.append(f"{issue['id']} остаётся закрытой.")
    said.append("Причину прочитают агенты, в том числе независимый аудитор.")
    return {**issue, **added, "next_action": " ".join(said)}


def _issue_number(issue_id: str) -> int:
    return int(issue_id.removeprefix("sec-"))


def _minor_number(minor_id: str) -> int:
    return int(minor_id.removeprefix("minor-"))


def _register_minors(conn: sqlite3.Connection, view: dict[str, Any],
                     texts: list[str]) -> list[str]:
    """Зарегистрировать минорные замечания pass аудитора (D-11).

    Номера minor-N — проектные, как sec-N: COUNT(*)+1 внутри IMMEDIATE-транзакции
    ответа. Минор не блокирует карточку: запись только в реестре проекта.
    """
    project_id = view["project"]["id"]
    number = conn.execute("SELECT COUNT(*) FROM minor_remarks WHERE project_id = ?",
                          (project_id,)).fetchone()[0]
    card_id = view["current"]["card"]["id"] if view["current"] else None
    registered = []
    for text in texts:
        number += 1
        conn.execute(
            "INSERT INTO minor_remarks (project_id, number, mission_id, card_id, step_id, text,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (project_id, number, view["mission"]["id"], card_id, view["step"]["id"], text, now()))
        registered.append(f"minor-{number}")
    return registered


def _apply_minor_dispositions(conn: sqlite3.Connection, view: dict[str, Any],
                              dispositions: list[dict[str, Any]]) -> None:
    """Применить диспозиции финальной приёмки к реестру миноров (D-11).

    fix_by_card и dismiss закрывают минор (resolved_step_id — этот шаг приёмки);
    defer оставляет минор открытым с сохранённым основанием отсрочки.
    Проверка покрытия — process/answers; здесь только запись, и каждая строка
    обязана обновиться ровно одна (иначе транзакция целиком откатывается).
    """
    if not dispositions:
        return
    project_id, mission_id = view["project"]["id"], view["mission"]["id"]
    for item in dispositions:
        number = _minor_number(item["issue"])
        if item["disposition"] == "defer":
            cursor = conn.execute(
                "UPDATE minor_remarks SET basis = ? WHERE project_id = ? AND number = ?"
                " AND mission_id = ? AND status = 'open'",
                (item["basis"], project_id, number, mission_id))
        else:
            cursor = conn.execute(
                "UPDATE minor_remarks SET status = ?, resolved_step_id = ?, basis = ?"
                " WHERE project_id = ? AND number = ? AND mission_id = ? AND status = 'open'",
                ("fixed" if item["disposition"] == "fix_by_card" else "dismissed",
                 view["step"]["id"], item["basis"], project_id, number, mission_id))
        if cursor.rowcount != 1:
            raise StateError(f"minor_dispositions: минор {item['issue']} не обновлён")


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

def _feedback_card_capabilities(conn: sqlite3.Connection, project_id: str) -> tuple[dict[str, dict[str, bool]], bool]:
    """Какие области проверяет каждая миссия проекта, без изменения плана."""
    by_mission: dict[str, dict[str, bool]] = {}
    project_has_code = False
    for row in conn.execute("SELECT id, cards_json FROM missions WHERE project_id = ?", (project_id,)):
        try:
            cards = json.loads(row["cards_json"] or "[]")
        except (TypeError, ValueError):
            cards = []
        if not isinstance(cards, list):
            cards = []
        flags = {
            "code": any(isinstance(card, dict) and bool(card.get("code_change")) for card in cards),
            "text": any(isinstance(card, dict) and not bool(card.get("code_change")) for card in cards),
        }
        by_mission[row["id"]] = flags
        project_has_code = project_has_code or flags["code"]
    return by_mission, project_has_code


def _feedback_records(conn: sqlite3.Connection, project_id: str,
                      lang: str = "ru") -> list[dict[str, Any]]:
    """Восстановить feedback из принятых ответов и append-only событий.

    Отдельной таблицы не нужно: payload answer и детали перехода записаны в
    одной транзакции, а id стабильно выводятся из step_id и номера пункта.
    Поэтому старые базы без tool_feedback читаются как пустой список. Повтор
    того же ответа не создаёт запись; то же наблюдение на другом step_id — новый
    случай, а не глобальный дубликат.
    """
    answers = conn.execute(
        "SELECT steps.id AS step_id, steps.mission_id, steps.number AS step_number, answers.payload_json"
        " FROM answers JOIN steps ON steps.id = answers.step_id"
        " WHERE steps.project_id = ? ORDER BY steps.number, steps.rowid", (project_id,)).fetchall()
    events = conn.execute(
        "SELECT id, mission_id, event_type, answer_step_id, details_json, created_at FROM events"
        " WHERE project_id = ? ORDER BY id", (project_id,)).fetchall()
    links_by_step: dict[str, dict[str, dict[str, Any]]] = {}
    triages: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        details = json.loads(event["details_json"])
        if event["answer_step_id"] and "tool_feedback_links" in details:
            links_by_step[event["answer_step_id"]] = {
                link["id"]: link for link in details["tool_feedback_links"]
            }
        if event["event_type"] == "tool_feedback_triaged" and details.get("feedback_id"):
            triages.setdefault(details["feedback_id"], []).append({
                "event_id": event["id"], "created_at": event["created_at"], "mission_id": event["mission_id"],
                "decision": details["decision"], "basis": details["basis"],
                "impact_check": details.get("impact_check"),
            })
    issues: dict[str, dict[str, Any]] | None = None
    capabilities: tuple[dict[str, dict[str, bool]], bool] | None = None
    records: list[dict[str, Any]] = []
    for answer in answers:
        payload = json.loads(answer["payload_json"])
        for index, item in enumerate(read_tool_feedback(payload)):
            identifier = feedback_id(answer["step_id"], index)
            link = links_by_step.get(answer["step_id"], {}).get(identifier, {})
            security_issue_id = link.get("security_issue")
            if capabilities is None:
                capabilities = _feedback_card_capabilities(conn, project_id)
            if item["severity"] == CRITICAL and issues is None:
                issues = {issue["id"]: issue for issue in _load_issues(conn, project_id)}
            issue = issues.get(security_issue_id) if issues is not None and security_issue_id else None
            related = ([issue] if issue else []) + [
                issues[other] for other in (issue["same_as"] if issue else [])
                if other in issues
            ]
            related_closed = bool(related) and all(candidate["status"] == "closed" for candidate in related)
            scope_event_ids = [candidate.get("scope_decision_event_id") for candidate in related]
            scope_confirmation_required = [
                {"issue": candidate["id"], "concerns": candidate["concerns"]}
                for candidate in related
                if candidate["concerns"] == UNCLEAR
                or not isinstance(candidate.get("concerns_set_by"), str)
                or not candidate["concerns_set_by"].startswith("владелец")
            ]
            # Агентское code/text/unclear — только предложение. Для resolved
            # нужен owner decision по каждой связанной записи, включая both.
            scope_classified = item["severity"] == WISH or (bool(related) and not scope_confirmation_required)
            scope_event_id = max((event_id for event_id in scope_event_ids if event_id is not None), default=0)
            cap = capabilities[0].get(answer["mission_id"], {}) if capabilities is not None else {}
            history = triages.get(identifier, [])
            latest = history[-1] if history else None
            if item["severity"] == WISH:
                status = latest["decision"] if latest else "open"
            elif issue is None or not related_closed:
                status = "reviewed" if latest and latest["decision"] == "reviewed" else "open"
            elif (latest and latest["decision"] == "resolved" and scope_classified
                  and latest["event_id"] > scope_event_id):
                status = "resolved"
            else:
                # Закрытие проблемы само по себе не снимает ручную блокировку:
                # каждый агентский тип сначала подтверждает владелец, а после
                # изменения области нужно новое решение владельца.
                status = "awaiting_owner"
            record = {
                **item, "id": identifier, "project_id": project_id, "mission_id": answer["mission_id"],
                "step_id": answer["step_id"], "answer_step_id": answer["step_id"], "index": index + 1,
                "security_issue": security_issue_id, "security_issue_record": issue,
                "security_issue_status": issue["status"] if issue else None,
                "related_security_issues": [candidate["id"] for candidate in related],
                "related_concerns": [candidate["concerns"] for candidate in related],
                "related_issues_closed": related_closed,
                "code_issue_open": any(candidate["concerns"] == CODE and candidate["status"] != "closed"
                                       for candidate in related),
                "mission_has_code_card": cap.get("code", False),
                "mission_has_text_card": cap.get("text", False),
                "project_has_code_card": capabilities[1] if capabilities is not None else False,
                "scope_confirmation_required": scope_confirmation_required,
                "scope_classified": scope_classified, "scope_decision_event_id": scope_event_id or None,
                "status": status, "triage": latest, "triage_history": history,
            }
            record["next_action"] = feedback_owner_action(record, lang)
            records.append(record)
    return records


def _find_feedback(conn: sqlite3.Connection, project_id: str, identifier: str) -> dict[str, Any]:
    for record in _feedback_records(conn, project_id):
        if record["id"] == identifier:
            return record
    raise ValidationError(f"feedback: такого отзыва {identifier} в проекте нет. Список — команда feedback-list.")




def _stored_gates(value: str) -> Any:
    try:
        return json.loads(value)
    except (TypeError, ValueError) as exc:
        raise StateError(f"gates: сохранённое значение не является JSON ({exc}); база требует проверки") from exc


def _canonical_json(value: Any) -> str:
    return canonical_json(value)


_GATE_RESULT_STATUSES = ("green", "blocked", "red")


def _phase_gate_ids(gates: Any) -> list[str]:
    """Идентификаторы гейтов из списка или карты ``{id: описание}``."""
    if isinstance(gates, dict) and isinstance(gates.get("id"), str):
        gates = [gates]
    if isinstance(gates, list):
        raw_ids = []
        for index, gate in enumerate(gates):
            if not isinstance(gate, dict) or not isinstance(gate.get("id"), str):
                raise StateError(f"gates[{index}]: ожидается объект с строковым id")
            raw_ids.append(gate["id"])
    elif isinstance(gates, dict):
        raw_ids = list(gates)
    else:
        raise StateError("gates: сохранённый набор должен быть списком или картой гейтов")
    ids = []
    for raw_id in raw_ids:
        try:
            ids.append(require_id(raw_id, "gates.id"))
        except ValidationError as exc:
            raise StateError(f"gates: недопустимый id гейта {raw_id!r}") from exc
    if len(set(ids)) != len(ids):
        raise StateError("gates: идентификаторы гейтов должны быть уникальными")
    return ids


def _parse_gate_results(specification: Any) -> list[dict[str, str]]:
    """Разобрать полный список результатов гейтов без побочных эффектов."""
    if isinstance(specification, dict) and "results" in specification:
        specification = specification["results"]
    if not isinstance(specification, list):
        raise ValidationError("gate results: ожидается список объектов {id, status, basis}")
    results = []
    seen = set()
    for index, item in enumerate(specification):
        where = f"gate results[{index}]"
        if not isinstance(item, dict):
            raise ValidationError(f"{where}: ожидается JSON-объект")
        missing = {"id", "status", "basis"} - item.keys()
        unknown = item.keys() - {"id", "status", "basis"}
        if missing:
            raise ValidationError(f"{where}: отсутствуют поля: {', '.join(sorted(missing))}")
        if unknown:
            raise ValidationError(f"{where}: неизвестные поля: {', '.join(sorted(unknown))}")
        gate_id = require_id(item["id"], f"{where}.id")
        if gate_id in seen:
            raise ValidationError(f"{where}.id: дубликат гейта {gate_id}")
        seen.add(gate_id)
        status = require_choice(item["status"], f"{where}.status", _GATE_RESULT_STATUSES)
        basis = require_text(item["basis"], f"{where}.basis")
        results.append({"id": gate_id, "status": status, "basis": basis})
    return results


def _check_gate_result_coverage(gate_ids: list[str], results: list[dict[str, str]]) -> None:
    actual = {item["id"] for item in results}
    expected = set(gate_ids)
    missing = [gate_id for gate_id in gate_ids if gate_id not in actual]
    extra = sorted(actual - expected)
    if missing or extra:
        details = []
        if missing:
            details.append(f"отсутствуют: {', '.join(missing)}")
        if extra:
            details.append(f"неизвестные гейты: {', '.join(extra)}")
        raise ValidationError("gate results: набор не соответствует гейтам фазы (" + "; ".join(details) + ")")


def _latest_gate_results(conn: sqlite3.Connection, phase: sqlite3.Row) -> list[dict[str, str]] | None:
    rows = conn.execute(
        "SELECT details_json FROM events WHERE project_id = ? AND event_type = ? ORDER BY id",
        (phase["project_id"], "phase_gate_status_recorded")).fetchall()
    for event in reversed(rows):
        try:
            details = json.loads(event["details_json"])
        except (TypeError, ValueError) as exc:
            raise StateError("phase gate results: повреждён details_json события") from exc
        if not isinstance(details, dict):
            raise StateError("phase gate results: details_json события должен быть объектом")
        if (details.get("phase_id") != phase["id"]
                or details.get("gates_version") != phase["gates_version"]):
            continue
        raw = details.get("results", details.get("gate_results"))
        try:
            return _parse_gate_results(raw)
        except ValidationError as exc:
            raise StateError(f"phase gate results: повреждён результат события: {exc}") from exc
    return None


def _embedded_gate_results(gates: Any) -> list[dict[str, str]] | None:
    """Поддержать результат, уже записанный в неизменяемом JSON гейтов.

    Это начальная evidence, а не способ тихо изменить спецификацию: последующая
    команда phase-gate-status записывает новый результат отдельным событием.
    """
    if isinstance(gates, dict) and isinstance(gates.get("id"), str):
        gates = [gates]
    if not isinstance(gates, list) or not gates:
        return None
    if not all(isinstance(gate, dict) and ("status" in gate or "basis" in gate) for gate in gates):
        return None
    try:
        return _parse_gate_results([
            {"id": gate.get("id"), "status": gate.get("status"), "basis": gate.get("basis")}
            for gate in gates
        ])
    except ValidationError:
        return None


def _gate_results_for_close(conn: sqlite3.Connection, phase: sqlite3.Row) -> list[dict[str, str]] | None:
    results = _latest_gate_results(conn, phase)
    if results is not None:
        return results
    return _embedded_gate_results(_stored_gates(phase["gates"]))


def _phase_exit_report(phase: sqlite3.Row, missions: list[sqlite3.Row], gate_ids: list[str],
                       by_id: dict[str, dict[str, str]], reason: str | None) -> str:
    lines = [
        f"PHASE-EXIT: {phase['id']}",
        f"Phase: {phase['name']}",
        "Status: closed",
        f"Gates version: {phase['gates_version']}",
        "Missions:",
    ]
    lines.extend(f"- {row['id']}: completed" for row in missions)
    lines.append("Gates:")
    lines.extend(f"- {gate_id}: green — {by_id[gate_id]['basis']}" for gate_id in gate_ids)
    lines.append("Owner confirmation: --confirm")
    if reason is not None:
        lines.append(f"Reason: {reason}")
    lines.append("External phase auditor: not invoked before Stage 3.")
    return "\n".join(lines)


def _phase_record(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    mission_count = conn.execute(
        "SELECT COUNT(*) FROM missions WHERE phase_id = ? AND project_id = ?",
        (row["id"], row["project_id"])).fetchone()[0]
    gates = _stored_gates(row["gates"])
    results = _latest_gate_results(conn, row)
    if results is None:
        results = _embedded_gate_results(gates)
    return {
        "id": row["id"], "status": row["status"], "gates_version": row["gates_version"],
        "mission_count": mission_count, "project_id": row["project_id"], "name": row["name"],
        "gates": gates, "gate_results": results or [],
    }


def _project(conn: sqlite3.Connection, project_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if row is None:
        raise ValidationError("Проект с таким id не найден. Список проектов: команда project-list.")
    return dict(row)


def _project_roles(conn: sqlite3.Connection, project_id: str) -> list[dict[str, Any]]:
    """Загрузить роли проекта из project_roles (Этап 4).

    Возвращает список записей с разобранными allowed_paths и min_commands.
    Если таблица project_roles ещё не создана (старая база до миграции),
    возвращается пустой список — проверка ролей пропускается.
    """
    try:
        rows = conn.execute(
            "SELECT id, role_type, allowed_paths, min_commands, built_in"
            " FROM project_roles WHERE project_id = ? ORDER BY id",
            (project_id,)).fetchall()
    except sqlite3.OperationalError:
        return []
    roles = []
    for row in rows:
        roles.append({
            "id": row["id"],
            "role_type": row["role_type"],
            "allowed_paths": json.loads(row["allowed_paths"]),
            "min_commands": json.loads(row["min_commands"]),
            "built_in": bool(row["built_in"]),
        })
    return roles


def _save_skill_candidates(conn: sqlite3.Connection, project_id: str, mission_id: str,
                           step_id: str, candidates: list[dict[str, Any]]) -> None:
    """Сохранить skill_candidates из ответа исполнителя в inbox (Этап 4, card-2)."""
    for candidate in candidates:
        existing = conn.execute(
            "SELECT slug FROM skill_candidates WHERE project_id = ? AND slug = ? AND mission_id = ?",
            (project_id, candidate["slug"], mission_id)).fetchone()
        if not existing:
            conn.execute(
                "INSERT INTO skill_candidates (project_id, slug, mission_id, step_id, why, commands, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (project_id, candidate["slug"], mission_id, step_id, candidate["why"],
                 json.dumps(candidate["commands"], ensure_ascii=False), now()))


def _front_matter_value(front_matter_lines: list[str], field: str) -> str:
    """Значение поля front-matter (``field: значение``) без пробелов и кавычек по краям."""
    for line in front_matter_lines:
        if line.startswith(f"{field}:"):
            return line[len(field) + 1:].strip().strip("\"'").strip()
    return ""


def _validate_skill_md(skill_md: str, verify_command: str, slug: str) -> None:
    """Проверить формат SKILL.md: front-matter и verify-команда (Этап 4, card-2).

    SKILL.md должен содержать:
    - front-matter с полями slug, title, description (между ---); slug внутри
      совпадает с аргументом --slug, title и description непусты
    - явную запись verify: <command> (начинается с 'verify:' в начале строки)
    """
    if not skill_md.strip():
        raise ValidationError("skill_md: документ не может быть пустым")
    lines = skill_md.split("\n")
    # Проверка front-matter
    if not lines or lines[0].strip() != "---":
        raise ValidationError("skill_md: отсутствует front-matter (должен начинаться с ---)")
    front_matter_end = None
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            front_matter_end = i
            break
    if front_matter_end is None:
        raise ValidationError("skill_md: front-matter не закрыт (ожидается вторая ---)")
    front_matter_lines = lines[1:front_matter_end]
    required_fields = {"slug", "title", "description"}
    found_fields = set()
    for line in front_matter_lines:
        for field in required_fields:
            if line.startswith(f"{field}:"):
                found_fields.add(field)
                break
    missing = required_fields - found_fields
    if missing:
        raise ValidationError(f"skill_md: front-matter отсутствует обязательные поля: {', '.join(sorted(missing))}")
    values = {field: _front_matter_value(front_matter_lines, field) for field in sorted(required_fields)}
    if values["slug"] != slug:
        raise ValidationError(
            f"skill_md: slug во front-matter ({values['slug'] or 'пусто'!r}) не равен --slug ({slug!r})")
    for field in ("title", "description"):
        if not values[field]:
            raise ValidationError(f"skill_md: поле {field} во front-matter пусто")
    # Явная запись verify: обязательна, непуста и должна совпадать с verify_command (finding-1).
    expected = verify_command.strip()
    if not expected:
        raise ValidationError("verify_command: ожидается непустая verify-команда")
    verify_values = [line.strip()[len("verify:"):].strip()
                     for line in lines if line.strip().startswith("verify:")]
    if not verify_values:
        raise ValidationError(
            "skill_md: отсутствует явная запись verify: (должна начинаться с 'verify:' в начале строки)")
    for value in verify_values:
        if not value:
            raise ValidationError("skill_md: пустая запись verify: — ожидается непустая verify-команда")
        if value != expected:
            raise ValidationError("skill_md: запись verify: не совпадает с verify_command")


def _is_bridge_project(project: dict[str, Any]) -> bool:
    """Bridge-режим проекта (D-010): доступ к ПК владельца — только через мост."""
    return str(project.get("access_mode") or "").strip().casefold() == "through the bridge"


def _check_answer_filename(conn: sqlite3.Connection, step: sqlite3.Row, answer_filename: str | None) -> None:
    """Каноническое имя файла ответа для bridge-проекта (D-010).

    Проверяется только прямой путь ``validate``/``apply --file`` (имя передаёт
    командная строка): новый ответ bridge-проекта принимается лишь под именем
    ``answer-<step_id>.json``. Проекты без bridge-режима и ответы из stdin или
    ``--json`` (имени файла нет) проверку не проходят — их промпты и прежний
    приём ответов остаются прежними. Дежурная приёмка ``watch`` имя не проверяет
    и продолжает разбирать файлы ``inbox`` со старыми именами.
    """
    if answer_filename is None:
        return
    project = _project(conn, step["project_id"])
    if not _is_bridge_project(project):
        return
    expected = answer_file_name(step["id"])
    if answer_filename != expected:
        raise ValidationError(
            f"Имя файла ответа: для этого проекта ожидается {expected} — каноническое имя шага "
            f"{step['id']}, а получено {answer_filename}. Переименуйте файл в {expected} и повторите."
        )


def _step(conn: sqlite3.Connection, step_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM steps WHERE id = ?", (step_id,)).fetchone()


def _mission(conn: sqlite3.Connection, mission_id: str) -> sqlite3.Row:
    """Проверить существование миссии и вернуть её запись."""
    row = conn.execute("SELECT * FROM missions WHERE id = ?", (mission_id,)).fetchone()
    if row is None:
        raise ValidationError(f"mission: миссии {mission_id} не существует.")
    return row


def _record_prompt_issued(conn: sqlite3.Connection, step: sqlite3.Row) -> None:
    """Журнал выдачи промпта шагу: одна запись при первой выдаче Executor-промпта.

    Идёт внутри уже начатой транзакции вызывающего кода. Назначение — зафиксировать
    границу переиздания плана по критерию 5 (первый выданный, а не первый принятый
    ответ Executor): ``_require_reproposal_allowed`` проверяет именно этот журнал
    (событие ``prompt_issued``). Повторная выдача того же шага запись не плодит:
    проверка EXISTS под записью-блокировкой IMMEDIATE отсекает гонки.
    """
    if process.role_of(step["stage"]) != "executor":
        return
    already = conn.execute(
        "SELECT 1 FROM events WHERE mission_id = ? AND event_type = 'prompt_issued'",
        (step["mission_id"],),
    ).fetchone()
    if already is not None:
        return
    # answer_step_id здесь пуст намеренно: он ссылается на принятый ответ
    # (FK на answers), а на выданном шаге ответа ещё нет. Шаг называет
    # details_json — по нему запись читается в истории/аудите.
    conn.execute(
        "INSERT INTO events (project_id, mission_id, event_type, details_json, created_at)"
        " VALUES (?, ?, 'prompt_issued', ?, ?)",
        (step["project_id"], step["mission_id"],
         json.dumps({"step_id": step["id"], "stage": step["stage"]}, ensure_ascii=False), now()),
    )

def _require_step(conn: sqlite3.Connection, project_id: str, step_id: str) -> sqlite3.Row:
    step = _step(conn, step_id)
    if step is None or step["project_id"] != project_id:
        raise ValidationError(f"step: шага {step_id} в этом проекте нет.")
    return step


def _active_mission(conn: sqlite3.Connection, project_id: str) -> sqlite3.Row | None:
    # D-7: blocked — тоже «активная» миссия: она держит единственность активной
    # миссии проекта, её шаг виден в status, а resume продолжает её же.
    return conn.execute("SELECT * FROM missions WHERE project_id = ? AND status IN ('active', 'blocked')",
                        (project_id,)).fetchone()


def _require_active_mission(conn: sqlite3.Connection, project_id: str) -> sqlite3.Row:
    _project(conn, project_id)
    mission = _active_mission(conn, project_id)
    if mission is None:
        raise StateError("У проекта нет активной миссии. Новую начинает владелец командой new-mission.")
    return mission


def _is_parallel(mission: sqlite3.Row) -> bool:
    return "execution_mode" in mission.keys() and mission["execution_mode"] == process.PARALLEL_MODE


def _mission_bootstrap(conn: sqlite3.Connection, mission_id: str) -> bool:
    """Планировочная ли миссия: флаг bootstrap записан при старте в деталях события
    ``mission_started`` (отдельной колонки и миграции схемы для этого не нужно;
    миссии прежних версий флага не имеют и считаются обычными)."""
    row = conn.execute(
        "SELECT details_json FROM events WHERE mission_id = ? AND event_type = 'mission_started'"
        " ORDER BY id LIMIT 1", (mission_id,)).fetchone()
    if row is None:
        return False
    try:
        details = json.loads(row["details_json"])
    except (TypeError, ValueError):
        return False
    return bool(details.get("bootstrap"))


def _open_step_ref(step: sqlite3.Row, mission: sqlite3.Row) -> str:
    """Короткая ссылка на открытый шаг для отказов и подсказок: id, этап, карточка, попытка."""
    parts = [step["id"], step["stage"]]
    card_id = _step_card_id(mission, step) if mission["cards_json"] else None
    if card_id is not None:
        parts.append(f"карточка {card_id}")
    if step["attempt"] is not None:
        parts.append(f"попытка {step['attempt']}")
    return f"{parts[0]} ({', '.join(parts[1:])})" if len(parts) > 1 else step["id"]


def _card_index_by_id(mission: sqlite3.Row, card_id: str) -> int:
    cards = json.loads(mission["cards_json"]) if mission["cards_json"] else []
    if not cards:
        raise StateError("У активной миссии ещё нет карточек: сначала примите planning Reviewer (mission_proposal).")
    for index, card in enumerate(cards):
        if card["id"] == card_id:
            return index
    raise ValidationError(f"card: карточки {card_id} в активной миссии нет. Список карточек — в status.")


def _card_not_ready_reason(conn: sqlite3.Connection, mission: sqlite3.Row, index: int, card_id: str) -> str:
    records, _, _ = _replay(conn, mission)
    record = records[index]
    if record["accepted"] is not None:
        return f"Карточка {card_id} уже принята аудитором: открытого шага у неё больше нет."
    accepted_ids = {item["card"]["id"] for item in records if item["accepted"] is not None}
    unmet = [dep for dep in record["card"].get("depends_on") or [] if dep not in accepted_ids]
    if unmet:
        return (f"Карточка {card_id} ещё не готова: не приняты зависимости {', '.join(unmet)}. "
                "Её промпт откроется после pass каждой из них.")
    return (f"У карточки {card_id} нет открытого шага (миссия сейчас: {mission['stage']}). "
            "Открытые шаги перечисляет status.")


def _card_id_from_json(cards_json: str | None, card_index: int | None) -> str | None:
    if card_index is None:
        return None
    cards = json.loads(cards_json) if cards_json else []
    return cards[card_index]["id"]


def _step_card_id(mission: sqlite3.Row, step: sqlite3.Row) -> str | None:
    return _card_id_from_json(mission["cards_json"], step["card_index"])


def _project_label_map(conn: sqlite3.Connection, project_id: str) -> dict[str, str]:
    """Текущие назначенные метки шагов проекта, восстановленные из append-only журнала events."""
    labels: dict[str, str] = {}
    for row in conn.execute(
        "SELECT event_type, details_json FROM events WHERE project_id = ?"
        " AND event_type IN ('session_label_set', 'session_label_cleared') ORDER BY id",
        (project_id,),
    ):
        details = json.loads(row["details_json"])
        step_id = details.get("step_id")
        if not isinstance(step_id, str):
            continue
        if row["event_type"] == "session_label_set" and isinstance(details.get("label"), str):
            labels[step_id] = details["label"]
        elif row["event_type"] == "session_label_cleared":
            labels.pop(step_id, None)
    return labels


def _label_for_step(conn: sqlite3.Connection, project_id: str, step_id: str) -> dict[str, Any] | None:
    label = _project_label_map(conn, project_id).get(step_id)
    if label is None:
        return None
    step = _step(conn, step_id)
    if step is None or step["project_id"] != project_id:
        return None
    mission = conn.execute("SELECT * FROM missions WHERE id = ?", (step["mission_id"],)).fetchone()
    return _label_binding(project_id, step, _step_card_id(mission, step), label)


def _project_session_label_bindings(conn: sqlite3.Connection, project_id: str, *,
                                    mission_id: str | None = None) -> list[dict[str, Any]]:
    """Все назначенные метки проекта (или одной миссии) в порядке создания шагов."""
    labels = _project_label_map(conn, project_id)
    if not labels:
        return []
    sql = ("SELECT steps.*, missions.cards_json FROM steps"
           " JOIN missions ON missions.id = steps.mission_id"
           " WHERE steps.project_id = ?")
    params: tuple[Any, ...] = (project_id,)
    if mission_id is not None:
        sql += " AND steps.mission_id = ?"
        params = (project_id, mission_id)
    sql += " ORDER BY missions.rowid, steps.number"
    bindings = []
    for row in conn.execute(sql, params):
        label = labels.get(row["id"])
        if label is not None:
            card_id = _card_id_from_json(row["cards_json"], row["card_index"])
            bindings.append(_label_binding(project_id, row, card_id, label))
    return bindings


def _label_event_details(label: str | None, previous_label: str | None,
                         step: sqlite3.Row, card_id: str | None) -> dict[str, Any]:
    return {
        "label": label,
        "previous_label": previous_label,
        "step_id": step["id"],
        "step_number": step["number"],
        "role": process.role_of(step["stage"]),
        "stage": step["stage"],
        "card_id": card_id,
        "attempt": step["attempt"],
        "step_status": step["status"],
    }


def _label_binding(project_id: str, step: sqlite3.Row, card_id: str | None,
                   label: str | None, *, note: str = process.SESSION_LABEL_NOTE) -> dict[str, Any]:
    return {
        "label": label,
        "project_id": project_id,
        "mission_id": step["mission_id"],
        "role": process.role_of(step["stage"]),
        "stage": step["stage"],
        "step_id": step["id"],
        "step_number": step["number"],
        "card_id": card_id,
        "attempt": step["attempt"],
        "step_status": step["status"],
        "note": note,
    }


def _short_step_ref(step: sqlite3.Row, card_id: str | None) -> str:
    parts = [f"шаг {step['id']}", f"миссия {step['mission_id']}", f"роль {process.role_of(step['stage'])}"]
    if card_id is not None:
        parts.append(f"карточка {card_id}")
    if step["attempt"] is not None:
        parts.append(f"попытка {step['attempt']}")
    parts.append(f"статус {step['status']}")
    return f"{parts[0]} ({', '.join(parts[1:])})"


def _label_set_next_action(conn: sqlite3.Connection, step: sqlite3.Row,
                           label: str, previous_label: str | None) -> str:
    manual = "Оркестратор не создаёт и не переименовывает чаты Arena: делайте это вручную."
    if step["status"] != "open":
        return (f"Метка {label} записана для закрытого шага {step['id']} (статус: {step['status']}). "
                f"Промпт для закрытого шага команда prompt не выдаёт. {manual}")
    mission = conn.execute("SELECT * FROM missions WHERE id = ?", (step["mission_id"],)).fetchone()
    if mission["paused"]:
        return f"Миссия приостановлена: промпт с меткой {label} будет доступен после команды resume. {manual}"
    if previous_label is not None:
        return (f"Метка изменена с {previous_label} на {label}. Если промпт шага {step['id']} уже скопирован "
                f"в чат Arena, получите его заново командой prompt. {manual}")
    return f"Передайте агенту промпт из команды prompt — в нём будет указана метка {label}. {manual}"


def _label_clear_next_action(step: sqlite3.Row, previous_label: str) -> str:
    manual = "Оркестратор не создаёт и не переименовывает чаты Arena."
    if step["status"] != "open":
        return (f"Метка {previous_label} снята с закрытого шага {step['id']}; прежняя запись осталась в history. "
                f"{manual}")
    return (f"Метка {previous_label} снята с шага {step['id']}; прежняя запись осталась в history. "
            f"Если промпт уже скопирован в чат Arena, получите его заново командой prompt: метки в нём не будет. "
            f"{manual}")


def _position(conn: sqlite3.Connection, mission_id: str) -> dict[str, Any]:
    """Где сейчас миссия и что делать дальше. В параллельном режиме открытых шагов
    может быть несколько: они перечислены в ``open_steps`` (у каждого своя метка),
    а поля ``step_id``/``role``/``session_label`` описывают единственный открытый
    шаг, иначе остаются пустыми — угадывать «текущий» программа не будет."""
    mission = conn.execute("SELECT * FROM missions WHERE id = ?", (mission_id,)).fetchone()
    open_steps = conn.execute(
        "SELECT * FROM steps WHERE mission_id = ? AND status = 'open' ORDER BY number",
        (mission_id,)).fetchall()
    step = open_steps[0] if len(open_steps) == 1 else None
    # Пауза есть только у активной миссии. Метка у законченной не должна звать к resume: он ей откажет.
    paused = bool(mission["paused"]) and mission["status"] == "active"
    label = _label_for_step(conn, mission["project_id"], step["id"]) if step else None
    position = {
        "project_id": mission["project_id"],
        "mission_id": mission_id,
        "status": mission["status"],
        "stage": mission["stage"],
        "phase_id": mission["phase_id"] if "phase_id" in mission.keys() else None,
        "bootstrap": _mission_bootstrap(conn, mission_id),
        "role": process.role_of(step["stage"]) if step else None,
        "paused": paused,
        "step_id": step["id"] if step else None,
        "session_label": label,
    }
    if mission["stop_kind"]:
        position.update(stop_kind=mission["stop_kind"], stop_reason=mission["stop_reason"])
    action = process.next_action(mission["stage"], paused)
    if mission["stop_kind"] == "final_rejected":
        # Владельцу не нужно самому собирать причины из history: новая миссия
        # начнётся с готового промпта восстановления Reviewer (T3.2).
        action = ("Миссия отклонена при итоговой приёмке и остановлена. Начните новую миссию командой "
                  "new-mission: её первый промпт Reviewer будет готовым промптом восстановления "
                  "с причинами этого отклонения.")
    if mission["status"] == "blocked":
        position["blocked"] = True
        action = (f"Миссия заблокирована: {mission['stop_reason']}. После устранения причины "
                  "продолжите командой resume: тот же шаг и счётчики сохранены.")
    if label is not None:
        action = f"{action} Метка сессии шага: {label['label']} (справочная)."
    if _is_parallel(mission):
        entries = [{
            "step_id": row["id"],
            "stage": row["stage"],
            "role": process.role_of(row["stage"]),
            "card_id": _step_card_id(mission, row),
            "attempt": row["attempt"],
            "session_label": _label_for_step(conn, mission["project_id"], row["id"]),
        } for row in open_steps]
        position["execution_mode"] = process.PARALLEL_MODE
        position["open_steps"] = entries
        if not paused and mission["status"] == "active":
            if mission["stage"] == process.FINAL:
                action = ("Все карточки приняты аудиторами по отдельности. Теперь нужна явная ручная "
                          "интеграция: Reviewer собирает интегрированный результат, проверяет конфликты "
                          "и запускает проверки на нём целиком (prompt --step <id> шага приёмки).")
            elif entries:
                refs = "; ".join(_open_step_ref(row, mission) for row in open_steps)
                action = (f"Параллельная миссия: открыто шагов {len(entries)} ({refs}). Промпт каждой готовой "
                          "карточки: prompt --step <id> или --card <id>. Зависимая карточка откроется после "
                          "pass аудитором карточек, от которых она зависит.")
            else:
                action = process.next_action(mission["stage"], paused)
    position["next_action"] = action
    return position


def _progress(conn: sqlite3.Connection, mission: sqlite3.Row) -> dict[str, Any]:
    """Подробности миссии для команды status."""
    summary = {"owner_goal": mission["owner_goal"], "goal": mission["goal"], "base_sha": mission["base_sha"]}
    if mission["base_sha"] is None:
        return {**summary, "note": "Миссия версии 0.1.0: ход карточек сохранился только в history."}
    records, _, result_sha = _replay(conn, mission)
    if _is_parallel(mission):
        return {**summary, "execution_mode": process.PARALLEL_MODE, "result_sha": result_sha,
                "integration_required": any(record["card"]["code_change"] for record in records),
                "integration": "accepted" if mission["stage"] == process.COMPLETED else "pending",
                "cards": _parallel_card_progress(conn, mission, records)}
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


def _parallel_card_progress(conn: sqlite3.Connection, mission: sqlite3.Row,
                              records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Карточки параллельной миссии для status: зависимости, статус своей цепочки,
    свои попытки и разъяснения. Готовность зависимой карточки не угадывается:
    blocked — пока не принята хоть одна зависимость."""
    accepted_ids = {record["card"]["id"] for record in records if record["accepted"] is not None}
    open_by_card = {row["card_index"]: row["stage"] for row in conn.execute(
        "SELECT card_index, stage FROM steps WHERE mission_id = ? AND status = 'open' AND card_index IS NOT NULL",
        (mission["id"],))}
    stepped = {row[0] for row in conn.execute(
        "SELECT DISTINCT card_index FROM steps WHERE mission_id = ? AND card_index IS NOT NULL",
        (mission["id"],))}
    # integrated_sha после принятой итоговой приёмки фиксируется на каждой
    # принятой карточке (D-014): карточка слита в общий результат миссии.
    final_row = conn.execute(
        "SELECT details_json FROM events WHERE mission_id = ?"
        " AND event_type = 'final_acceptance_applied' ORDER BY id DESC LIMIT 1",
        (mission["id"],)).fetchone()
    integrated_sha = None
    if final_row is not None:
        final_details = json.loads(final_row["details_json"])
        if final_details.get("decision") == "accept":
            integrated_sha = final_details.get("integrated_sha")
    progress = []
    for index, record in enumerate(records):
        card = record["card"]
        deps = list(card.get("depends_on") or [])
        if record["accepted"] is not None:
            card_status = "accepted"
        elif any(dep not in accepted_ids for dep in deps):
            card_status = "blocked"
        elif index in open_by_card:
            card_status = "in_progress"
        elif index in stepped:
            card_status = "in_progress"
        else:
            card_status = "ready"
        progress.append({
            "id": card["id"], "title": card["title"], "depends_on": deps,
            "base_sha": record["base_sha"], "accepted": record["accepted"] is not None,
            "accepted_sha": record["accepted"]["sha"] if record["accepted"] else None,
            "branch": record["accepted"].get("branch") if record["accepted"] else None,
            "integrated_sha": integrated_sha if record["accepted"] else None,
            "status": card_status,
            "rejected_attempts": len(record["rejected"]),
            "clarifications_used": len(record["clarifications"]),
        })
    return progress


def _step_creation_event_id(conn: sqlite3.Connection, mission_id: str, step_id: str) -> int | None:
    """Событие, открывшее шаг (по нему видно, что было известно при открытии)."""
    for row in conn.execute(
            "SELECT id, details_json FROM events WHERE mission_id = ? ORDER BY id", (mission_id,)):
        details = json.loads(row["details_json"])
        opened = details.get("next_step_ids") or ([details["next_step_id"]]
                                                  if details.get("next_step_id") else [])
        if step_id in opened:
            return row["id"]
    return None


def _prompt_rejected_shas(conn: sqlite3.Connection, mission_id: str, step: sqlite3.Row) -> list[str] | None:
    """Отклонённые коммиты, известные при открытии аудиторского шага.

    События ``auditor_rework`` после события открытия шага в снимок не входят:
    их sibling-аудитор мог отклонить уже после выдачи промпта, и устаревший
    ответ обязан это показать явно (см. answers._read_unavailable).
    """
    creation_id = _step_creation_event_id(conn, mission_id, step["id"])
    if creation_id is None:
        return None  # шаг прежних версий без события открытия: снимок не угадываем
    shas: list[str] = []
    for row in conn.execute(
            "SELECT details_json FROM events WHERE mission_id = ? AND event_type = 'auditor_rework'"
            " AND id < ? ORDER BY id", (mission_id, creation_id)):
        sha = json.loads(row["details_json"]).get("sha")
        if sha and sha.lower() not in shas:
            shas.append(sha.lower())
    return shas


def _mission_criteria(conn: sqlite3.Connection, mission_id: str) -> list[dict[str, str]] | None:
    """Критерии миссии v2 — из последнего применённого proposal; None для legacy v1.

    Отдельного хранения нет: критерии живут в details_json события применения
    плана, поэтому переиздание плана (reproposal) автоматически заменяет набор,
    а миссия, применённая до v2, остаётся без критериев и без новых проверок.
    """
    row = conn.execute(
        "SELECT details_json FROM events WHERE mission_id = ?"
        " AND event_type = 'mission_proposal_applied' ORDER BY id DESC LIMIT 1",
        (mission_id,)).fetchone()
    if row is None:
        return None
    return json.loads(row["details_json"]).get("criteria") or None


def _rehearsal_state(conn: sqlite3.Connection, mission_id: str) -> dict[str, Any]:
    """Состояние репетиции B0 для гейта ядра и промптов.

    ``required`` — обычная миссия proposal v2 с критериями миссии; bootstrap-
    миссия репетицию не требует (README, «Репетиция перед стартом»), даже если
    у её плана есть критерии; ``clear`` — последняя запись ``rehearsal_result``
    новее последнего применённого плана и без blocked; ``stale`` — запись есть,
    но старше последнего плана (перевыдача обнуляет прежнюю).
    """
    bootstrap = _mission_bootstrap(conn, mission_id)
    plan_row = conn.execute(
        "SELECT id FROM events WHERE mission_id = ?"
        " AND event_type = 'mission_proposal_applied' ORDER BY id DESC LIMIT 1",
        (mission_id,)).fetchone()
    rehearsal_row = conn.execute(
        "SELECT id, details_json FROM events WHERE mission_id = ?"
        " AND event_type = 'rehearsal_result' ORDER BY id DESC LIMIT 1",
        (mission_id,)).fetchone()
    required = _mission_criteria(conn, mission_id) is not None and not bootstrap
    if rehearsal_row is None:
        return {"required": required, "bootstrap": bootstrap, "clear": False,
                "stale": False, "blocked": []}
    blocked = process.blocked_cards(json.loads(rehearsal_row["details_json"]).get("results") or [])
    stale = plan_row is not None and rehearsal_row["id"] <= plan_row["id"]
    return {"required": required, "bootstrap": bootstrap, "clear": not stale and not blocked,
            "stale": stale, "blocked": blocked}


def _append_start_blockers(view: dict[str, Any], *, issued: bool) -> None:
    """Гейт репетиции B0 в данных промпта Executor (замечание 8).

    Пока работа не началась и актуальной чистой репетиции нет, в промпт —
    и в показ (``next_prompt``), и в выдачу (``issue_prompt``/``handoff``) —
    добавляется ``start_blockers`` с причиной и бюджетом перевыдач плана.
    Показ стартом не считается: журнал не пишется, поэтому просмотр страницы
    интерфейса план не замораживает (бюджет и started не меняются).
    """
    if (view.get("step") or {}).get("stage") != process.EXECUTOR:
        return
    rehearsal = view.get("rehearsal") or {}
    if not rehearsal.get("required") or rehearsal.get("clear") or process.execution_started(view):
        return
    card_id = (view.get("current") or {}).get("card", {}).get("id")
    if rehearsal.get("blocked"):
        kind, budget = "blocked", None
    elif rehearsal.get("stale"):
        kind = "stale"
        budget = max(0, process.MAX_PLAN_REVISIONS - int(view.get("executor_answers") or 0))
    else:
        kind = "missing"
        budget = max(0, process.MAX_PLAN_REVISIONS - int(view.get("executor_answers") or 0))
    view["start_blockers"] = [{
        "kind": kind,
        "issued": issued,
        "budget": budget,
        "message": process.rehearsal_refusal_text(rehearsal, card_id),
    }]


def _view(conn: sqlite3.Connection, mission: sqlite3.Row, step: sqlite3.Row,
          lang: str = "ru") -> dict[str, Any]:
    """Всё, что нужно для промпта и проверки ответа на шаг.

    ``lang`` выбирает язык только у сгенерированных программой подсказок внутри
    view: промпт английский, а проверка ответа и сообщения владельцу остаются
    русскими. Данные процесса (запросы, ответы, история) не переводятся никогда.
    """
    records, results, result_sha = _replay(conn, mission)
    issues = _load_issues(conn, mission["project_id"], lang=lang)
    label = _label_for_step(conn, mission["project_id"], step["id"])
    executor_results = []
    executor_result_steps = []
    for row in conn.execute(
            "SELECT steps.id, steps.card_index, steps.attempt FROM steps"
            " JOIN answers ON answers.step_id = steps.id"
            " WHERE steps.mission_id = ? AND steps.stage = ? ORDER BY steps.number",
            (mission["id"], process.EXECUTOR)):
        result = results.get(row["id"])
        if not result:
            continue
        item = {
            "step_id": row["id"], "card_id": records[row["card_index"]]["card"]["id"],
            "attempt": row["attempt"], "sha": result["sha"],
        }
        # Шаги всех результатов исполнителя (кодовых и текстовых, sha у
        # текстовых None) — для Arbiter: спору нужен step_id оспариваемого
        # результата любой карточки. executor_results ниже остаётся списком
        # только SHA-результатов: его семантику («есть кодовый результат»)
        # пинят гейты B0 и дедупликация коммитов.
        executor_result_steps.append(item)
        if result["sha"]:
            executor_results.append(item)
    return {
        "project": _project(conn, mission["project_id"]),
        "mission": {**{name: mission[name] for name in
                       ("id", "owner_goal", "goal", "base_sha", "clarifications_used")},
                    **({"phase_id": mission["phase_id"]} if "phase_id" in mission.keys() else {}),
                    "execution_mode": (mission["execution_mode"]
                                       if "execution_mode" in mission.keys() else process.SEQUENTIAL),
                    "bootstrap": _mission_bootstrap(conn, mission["id"]),
                    "criteria": _mission_criteria(conn, mission["id"]),
                    "result_sha": result_sha},
        "step": {name: step[name] for name in ("id", "stage", "attempt", "audited_step_id", "card_index",
                                               "created_at", "number")},
        "executor_results": executor_results,
        "executor_result_steps": executor_result_steps,
        "executor_answers": conn.execute(
            "SELECT COUNT(*) FROM steps JOIN answers ON answers.step_id = steps.id"
            " WHERE steps.mission_id = ? AND steps.stage = ?", (mission["id"], process.EXECUTOR)).fetchone()[0],
        # D-016: сколько раз миссию возвращали на доработку с финальной приёмки;
        # счётчик по журналу и никогда не сбрасывается (успешный финал не обнуляет).
        "final_returns_used": conn.execute(
            "SELECT COUNT(*) FROM events WHERE mission_id = ?"
            " AND event_type = 'final_return_applied'", (mission["id"],)).fetchone()[0],
        "rehearsal": _rehearsal_state(conn, mission["id"]),
        # Журнал выдачи: сколько промптов Executor уже выдано этой миссии (0 или 1 —
        # пишется только первая выдача). Граница переиздания плана (критерий 5).
        "executor_prompts": conn.execute(
            "SELECT COUNT(*) FROM events WHERE mission_id = ? AND event_type = 'prompt_issued'",
            (mission["id"],)).fetchone()[0],
        "prompt_rejected_shas": _prompt_rejected_shas(conn, mission["id"], step),
        "session_label": label,
        "cards": records,
        "current": None if step["card_index"] is None else records[step["card_index"]],
        "result": results.get(step["audited_step_id"]),
        "open_minors": [
            {"id": f"minor-{row['number']}", "number": row["number"],
             "card_id": row["card_id"], "text": row["text"]}
            for row in conn.execute(
                "SELECT number, card_id, text FROM minor_remarks"
                " WHERE mission_id = ? AND status = 'open' ORDER BY number", (mission["id"],))],
        "open_issues": [issue for issue in issues if issue["status"] == "open"],
        "closed_issues": [issue for issue in issues if issue["status"] == "closed"],
        "tool_feedback": _feedback_records(conn, mission["project_id"], lang=lang),
        "previous_rejection": _previous_final_rejection(conn, mission),
        "roles": _project_roles(conn, mission["project_id"]),
    }


def _previous_final_rejection(conn: sqlite3.Connection, mission: sqlite3.Row) -> dict[str, Any] | None:
    """Последняя прежняя миссия проекта, отклонённая при итоговой приёмке и с тех
    пор ещё не «закрытая» завершённой миссией, — для промпта восстановления
    следующей миссии (T3.2). Нет такой — ``None``, и промпт байт-в-байт прежний.
    Как только после отклонённой миссии принимается хотя бы одна миссия
    (``completed``), причины учтены и recovery больше не показывается."""
    row = conn.execute(
        "SELECT r.* FROM missions r WHERE r.project_id = ? AND r.id != ?"
        " AND r.stop_kind = 'final_rejected'"
        " AND r.rowid < (SELECT rowid FROM missions WHERE id = ?)"
        " AND NOT EXISTS (SELECT 1 FROM missions c WHERE c.project_id = r.project_id"
        " AND c.status = 'completed' AND c.rowid > r.rowid)"
        " ORDER BY r.rowid DESC LIMIT 1",
        (mission["project_id"], mission["id"], mission["id"])).fetchone()
    if row is None:
        return None
    remarks: list[str] = []
    step = conn.execute(
        "SELECT id FROM steps WHERE mission_id = ? AND stage = ? AND status = 'answered'",
        (row["id"], process.FINAL)).fetchone()
    if step is not None:
        answer = conn.execute("SELECT payload_json FROM answers WHERE step_id = ?", (step["id"],)).fetchone()
        if answer is not None:
            remarks = [str(item) for item in json.loads(answer["payload_json"]).get("remarks") or []]
    return {"mission_id": row["id"], "goal": row["goal"], "remarks": remarks}


def _load_issues(conn: sqlite3.Connection, project_id: str,
                 lang: str = "ru") -> list[dict[str, Any]]:
    """Критичные проблемы проекта.

    Закрытой считается только та, чьё закрытие проверяло то, чего она касается. Одной записи о закрытии
    мало: версии 0.2 принимали проверку любой карточки, а владелец мог исправить тип уже после закрытия.
    Записи одной и той же проблемы узнаются по шагу и дословно одинаковому описанию.
    """
    decisions, explanations = _owner_words(conn, project_id)
    issues, same = [], {}
    for row in conn.execute("SELECT * FROM security_issues WHERE project_id = ? ORDER BY number", (project_id,)):
        issue = {"id": f"sec-{row['number']}", **{name: row[name] for name in row.keys()
                                                  if name not in ("project_id", "number")}}
        opened = _checked_at(conn, row["opened_step_id"], lang=lang)
        closed = _checked_at(conn, row["closed_step_id"], lang=lang) if row["closed_step_id"] else {}
        for moment, checked in (("opened", opened), ("closed", closed)):
            issue.update({f"{moment}_{name}": checked.get(name) for name in ("sha", "repo_sha", "context")})
        issue["opened_text_steps"] = [*opened["accepted_texts"], *opened["texts"]]
        if opened["accepted_texts"]:
            issue["opened_context"] += ("; also saw texts accepted earlier — from step " if lang == "en" else
                                        "; видел и тексты, принятые раньше, — из шага ") + (
                ", from step " if lang == "en" else ", из шага ").join(opened["accepted_texts"])
        decided = decisions.get(issue["id"], [])
        issue["concerns_reason"] = decided[-1]["reason"] if decided else None
        issue["scope_decision_event_id"] = decided[-1]["event_id"] if decided else None
        issue["concerns_set_by"] = (
            None if issue["concerns"] == UNCLEAR else "владелец; это его решение, а не проверка" if decided else
            "агент; программа этого не проверяла, сверьте с описанием")
        issue["owner_explanation"] = explanations.get(issue["id"])
        issue["note"] = None
        if issue["status"] == "closed":
            by_code = issue["closed_sha"] is not None
            if audit_checks(by_code, issue["concerns"]):
                restored = any(said["event_id"] > closed["event_id"] and not audit_checks(by_code, said["previous"])
                               for said in decided)
                place = _seen_before(conn, opened, closed, lang=lang)
                restored_note = ("The previous closure counts after the owner's decision on the type; "
                                 "no new check was made" if lang == "en" else
                                 "Прежнее закрытие засчитано после решения владельца о типе, новой проверки не было")
                place_note = (f"Closed on the {place}: possibly a false alarm, but the fix is not proven"
                              if lang == "en" else
                              f"Закрыта на {place}: возможно, это ложная тревога, но исправление не доказано")
                issue["note"] = ". ".join([
                    *([restored_note] if restored else []),
                    *([place_note] if place else [])]) or None
            else:
                issue["status"] = "open"
                if lang == "en":
                    issue["note"] = "The previous closure does not count: " + (
                        "only code was checked, while the problem is in the text" if by_code else
                        "only text was checked, while the problem is, or may be, in code")
                else:
                    issue["note"] = "Прежнее закрытие не засчитано: " + (
                        "проверяли только код, а проблема в тексте" if by_code else
                        "проверяли только текст, а проблема есть или может быть в коде")
        issues.append(issue)
        same.setdefault((issue["opened_step_id"], issue["description"]), []).append(issue["id"])
    for issue in issues:
        records = same[issue["opened_step_id"], issue["description"]]
        issue["same_as"] = [other for other in records if other != issue["id"]]
        # Версия 0.3.1 позволяла исправить тип одной из двух записей так, что другая область оставалась без проверки.
        if (any(said["concerns"] == BOTH for said in decisions.get(issue["id"], ()))
                and len({process.area(other["concerns"]) for other in issues if other["id"] in records}) == 1):
            closing = issue["note"] or (("Closed" if lang == "en" else "Закрыта")
                                       if issue["status"] == "closed" else "")
            # «both» — решение владельца: записи второй области нет, и проверки никто не потребует.
            if lang == "en":
                place = "text" if process.area(issue["concerns"]) == CODE else "code"
                message = (f"The owner said it is also in the {place}, but there is no record of that, and "
                           "no check will be required. The issue-type command with --concerns both "
                           "restores the record")
            else:
                place = "тексте" if process.area(issue["concerns"]) == CODE else "коде"
                message = (f"Владелец указал, что она есть и в {place}, но записи об этом нет, и проверки "
                           "никто не потребует. Вернёт запись команда issue-type с --concerns both")
            issue["note"] = f"{closing}{'. ' if closing else ''}{message}"
    return issues


def _is_decision(event_type: str, said: dict[str, Any]) -> bool:
    """Решил ли владелец, чего касается проблема: указал новый тип, ``both`` или явно подтвердил прежний.

    Версия 0.3.1 записывала пояснение как повтор прежнего типа. Подтверждал ли его владелец, по такой записи не
    узнать, поэтому решением она не считается.
    """
    return event_type == "issue_type_set" and (said["concerns"] != said["previous"] or said.get("confirmed", False))


def _owner_words(conn: sqlite3.Connection,
                 project_id: str) -> tuple[dict[str, list[dict[str, Any]]], dict[str, str]]:
    """Что владелец сказал о каждой проблеме: все решения о типе по порядку и последнее пояснение."""
    decisions: dict[str, list[dict[str, Any]]] = {}
    explanations: dict[str, str] = {}
    for row in conn.execute("SELECT id, event_type, details_json FROM events WHERE project_id = ?"
                            " AND event_type IN ('issue_type_set', 'issue_explained') ORDER BY id", (project_id,)):
        said = {**json.loads(row["details_json"]), "event_id": row["id"]}
        decided = _is_decision(row["event_type"], said)
        for issue_id in (said["issue"], *([said["added_issue"]] if "added_issue" in said else [])):
            if decided:
                decisions.setdefault(issue_id, []).append(said)
            else:
                explanations[issue_id] = said["reason"]
    return decisions, explanations


def _issue(conn: sqlite3.Connection, project_id: str, issue_id: str) -> dict[str, Any]:
    _project(conn, project_id)
    for issue in _load_issues(conn, project_id):
        if issue["id"] == issue_id:
            return issue
    raise ValidationError(f"issue: проблемы {issue_id} в этом проекте нет. Список — в выводе status.")


def _checked_at(conn: sqlite3.Connection, step_id: str, lang: str = "ru") -> dict[str, Any]:
    """Что проверяли на шаге: где именно, результаты каких шагов, SHA кода и состояние репозитория.

    У текста своего SHA нет. ``repo_sha`` — коммит, с которым его сверяли, а не SHA самого текста.
    ``texts`` — шаги с проверенными текстами, ``accepted_texts`` — с принятыми раньше: их только показали.
    ``lang`` меняет только язык сгенерированного описания: им пользуется промпт, а данные
    шагов и ответов остаются как есть.
    """
    en = lang == "en"
    event = conn.execute("SELECT id, mission_id, stage_from, details_json FROM events WHERE answer_step_id = ?",
                         (step_id,)).fetchone()
    details = json.loads(event["details_json"])
    passed = [json.loads(row["details_json"]) for row in conn.execute(
        "SELECT details_json FROM events WHERE mission_id = ? AND event_type = 'auditor_pass' AND id < ?"
        " ORDER BY id", (event["mission_id"], event["id"]))]
    if event["stage_from"] == process.PROPOSAL:
        # Feedback на планировании не проверял код или текст карточки. Не
        # пытаться читать audited_step_id/сha, которых в этом событии нет.
        mission = conn.execute("SELECT base_sha FROM missions WHERE id = ?", (event["mission_id"],)).fetchone()
        role, repo_sha, results, passed = ("mission planning" if en else "планирование миссии"), \
            mission["base_sha"], [], []
    elif event["stage_from"] == process.EXECUTOR:
        # Исполнитель описывает собственный результат; audited_step_id есть
        # только у следующего (аудиторского) шага.
        role, results = ("executor result" if en else "результат исполнителя"), [details]
        repo_sha = details.get("sha") or details.get("base_sha")
    elif event["stage_from"] == process.FINAL:
        role, repo_sha, results, passed = ("final acceptance" if en else "итоговая приёмка"), \
            details["sha"], passed, []
    else:
        role, results = ("check" if en else "проверка"), [details]
        repo_sha = details["sha"] or json.loads(conn.execute(
            "SELECT details_json FROM events WHERE answer_step_id = ?",
            (details["audited_step_id"],)).fetchone()["details_json"]).get("base_sha")
    sha = _code_sha(results)
    described = [
        (f"card {result['card_id']}, attempt {result['attempt']} — "
         f"{'SHA ' + result['sha'] if result['sha'] else 'text'} from step "
         f"{result.get('audited_step_id', step_id)}") if en else
        (f"карточка {result['card_id']}, попытка {result['attempt']} — "
         f"{'SHA ' + result['sha'] if result['sha'] else 'текст'} из шага "
         f"{result.get('audited_step_id', step_id)}")
        for result in results]
    if sha is None and repo_sha:
        described.append(f"repository state for comparison — {repo_sha}" if en else
                         f"состояние репозитория для сверки — {repo_sha}")
    texts, accepted_texts = ([item.get("audited_step_id", step_id) for item in items if not item["sha"]]
                             for items in (results, passed))
    return {"event_id": event["id"], "sha": sha, "repo_sha": repo_sha, "texts": texts, "accepted_texts": accepted_texts,
            "step_ids": [*(item.get("audited_step_id", step_id) for item in results), step_id],
            "context": (f"mission {event['mission_id']}, {role} at step {step_id}: {'; '.join(described)}"
                        if en else
                        f"миссия {event['mission_id']}, {role} на шаге {step_id}: {'; '.join(described)}")}


def _seen_before(conn: sqlite3.Connection, opened: dict[str, Any], closed: dict[str, Any],
                 lang: str = "ru") -> str | None:
    """Где закрыли проблему, если то же самое видел уже нашедший её: на том же коммите или таком же тексте."""
    en = lang == "en"
    if closed["sha"]:
        return ("same commit where it was found" if en else "том же коммите, где её нашли") \
            if closed["sha"] == opened["repo_sha"] else None
    checked, shown, now = ({_payload(conn, step_id)["result_text"] for step_id in step_ids}
                           for step_ids in (opened["texts"], opened["accepted_texts"], closed["texts"]))
    if now <= checked:
        return "same text where it was found" if en else "том же тексте, где её нашли"
    if now <= shown:
        return "text accepted before it was found" if en else \
            "тексте, который приняли ещё до того, как её нашли"
    return None


def _payload(conn: sqlite3.Connection, step_id: str) -> dict[str, Any]:
    return json.loads(conn.execute("SELECT payload_json FROM answers WHERE step_id = ?",
                                   (step_id,)).fetchone()["payload_json"])


def _code_sha(results: list[dict[str, Any]]) -> str | None:
    """SHA проверенного кода. Если проверяли и текст, SHA не указал бы, где искать проблему: ``None``."""
    return results[-1]["sha"] if results and all(result["sha"] for result in results) else None


def _events(conn: sqlite3.Connection, condition: str, values: tuple[Any, ...],
            for_auditor: bool) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT events.*, answers.payload_json FROM events"
                        " LEFT JOIN answers ON answers.step_id = events.answer_step_id"
                        f" WHERE {condition}", values)
    return [{
        "id": row["id"],
        "created_at": row["created_at"],
        "mission_id": row["mission_id"],
        "event_type": row["event_type"],
        "stage_from": row["stage_from"],
        "stage_to": row["stage_to"],
        "details": json.loads(row["details_json"]),
        "answer": _answer(row["payload_json"], for_auditor),
        **_kept_by_0_1_0(conn, row, for_auditor),
    } for row in rows]


def _answer(payload_json: str | None, for_auditor: bool) -> dict[str, Any] | None:
    answer = json.loads(payload_json) if payload_json else None
    return _result(answer, for_auditor) if answer and answer["type"] == "executor_result" else answer


def _result(result: dict[str, Any], for_auditor: bool) -> dict[str, Any]:
    """Результат исполнителя. Для аудитора — без объяснений, но с пометкой, что скрыто."""
    if not for_auditor:
        return result
    return {**{name: value for name, value in result.items() if name not in _EXPLANATIONS},
            "hidden_from_auditor": list(_EXPLANATIONS)}


def _kept_by_0_1_0(conn: sqlite3.Connection, event: sqlite3.Row, for_auditor: bool) -> dict[str, Any]:
    """Что версия 0.1.0 хранила не в событиях, а в строке миссии: карточки и непроверенный результат."""
    planned = event["event_type"] == "mission_proposal_applied" and event["answer_step_id"] is None
    if not planned and event["event_type"] != "stopped_by_migration":
        return {}
    mission = conn.execute("SELECT * FROM missions WHERE id = ?", (event["mission_id"],)).fetchone()
    if planned:
        return {"cards": json.loads(mission["cards_json"])}
    if mission["pending_summary"] is None:
        return {}
    return {"unchecked_result": _result({
        "sha": mission["pending_sha"], "summary": mission["pending_summary"],
        "files_changed": json.loads(mission["pending_files_json"] or "[]")}, for_auditor)}


def _step_record(conn: sqlite3.Connection, step: sqlite3.Row, for_auditor: bool) -> dict[str, Any]:
    """Шаг, его задача и событие, которым он закончился: ответ или остановка. У открытого шага события ещё нет."""
    condition, value = "events.answer_step_id = ?", step["id"]
    if step["status"] == "cancelled":
        condition, value = "events.event_type = 'stopped_by_owner' AND events.mission_id = ?", step["mission_id"]
    mission = conn.execute("SELECT * FROM missions WHERE id = ?", (step["mission_id"],)).fetchone()
    card = None if step["card_index"] is None else json.loads(mission["cards_json"])[step["card_index"]]
    events = _events(conn, condition, (value,), for_auditor)
    if step["status"] == "cancelled" and not events:
        # Параллельную миссию могла остановить не только команда stop, но и исчерпание
        # попытки/разъяснения чужой карточки: отменивший шаг назван в деталях того события.
        events = [event for event in _events(conn, "events.mission_id = ? AND events.details_json LIKE ?",
                                             (step["mission_id"], f'%"{step["id"]}"%'), for_auditor)
                  if step["id"] in event["details"].get("cancelled_step_ids", [])]
    return {
        "step_id": step["id"],
        **{name: step[name] for name in ("mission_id", "stage", "attempt", "audited_step_id", "status",
                                         "created_at", "closed_at")},
        "role": process.role_of(step["stage"]),
        "card_id": card and card["id"],
        "session_label": _label_for_step(conn, step["project_id"], step["id"]),
        "owner_goal": mission["owner_goal"],
        "goal": mission["goal"],
        "card": card,
        "events": events,
    }


def _replay(conn: sqlite3.Connection,
            mission: sqlite3.Row) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], str]:
    """Восстановить ход карточек из принятых ответов.

    Возвращает карточки с их историей, результаты исполнителя по id шага и
    итоговый SHA миссии. Ответы не изменяются, поэтому вид карточки всегда
    соответствует истории.
    """
    cards = json.loads(mission["cards_json"]) if mission["cards_json"] else []
    records = [{"card": card, "number": number, "total": len(cards), "remarks": [], "rejected": [],
                "findings": [], "clarifications": [], "feedbacks": [],
                "revisions": 0, "spec_revisions": 0, "scope_revisions": 0,
                "accepted": None,
                "depends_on": list(card.get("depends_on") or [])}
               for number, card in enumerate(cards, start=1)]
    results: dict[str, dict[str, Any]] = {}
    for step in _answered_card_steps(conn, mission["id"]):
        record, payload = records[step["card_index"]], json.loads(step["payload_json"])
        if step["stage"] == process.EXECUTOR and payload.get("type") == "executor_feedback":
            # Feedback вместо результата: результата у шага нет, запись уходит в
            # историю карточки; блокирующий ждёт resolution Reviewer.
            record["feedbacks"].append({
                "step_id": step["id"], "attempt": step["attempt"],
                "kind": payload.get("kind"), "message": payload.get("message"),
                "blocking": bool(payload.get("blocking")),
                "requested_paths": payload.get("requested_paths") or [],
                "finding_ids": payload.get("finding_ids") or [],
                "status": "pending" if payload.get("blocking") else "noted",
                "resolution": None, "answer": None,
            })
        elif step["stage"] == process.EXECUTOR:
            sha = payload.get("sha")
            results[step["id"]] = {"attempt": step["attempt"], "sha": sha.lower() if sha else None,
                                   "branch": payload.get("branch"), "pushed": payload.get("pushed"),
                                   "text": payload.get("result_text")}
        elif step["stage"] == process.CLARIFICATION:
            record["clarifications"][-1]["answer"] = payload["answer"]
            record["clarifications"][-1]["resolution"] = payload.get("resolution", "answer")
            if payload.get("resolution") == "revise_card":
                # BAD_SPEC (clarification без answer до этого) считается spec-ревизией
                rev_kind = payload.get("revision_kind", "spec")
                if rev_kind == "scope":
                    record["scope_revisions"] += 1
                else:
                    record["spec_revisions"] += 1
                record["revisions"] = record["spec_revisions"] + record["scope_revisions"]
        elif step["stage"] == process.FEEDBACK:
            pending = next((item for item in reversed(record["feedbacks"])
                            if item["status"] == "pending"), None)
            if pending is not None:
                pending.update(status="resolved", resolution=payload.get("resolution", "answer"),
                               answer=payload.get("answer"))
            if payload.get("resolution") == "revise_card":
                rev_kind = payload.get("revision_kind", "spec")
                if rev_kind == "scope":
                    record["scope_revisions"] += 1
                else:
                    record["spec_revisions"] += 1
                record["revisions"] = record["spec_revisions"] + record["scope_revisions"]
        else:
            _replay_audit(record, results[step["audited_step_id"]], step, payload)

    if _is_parallel(mission):
        # Независимые карточки ветвятся от базового SHA миссии; цепочки «результат
        # предыдущей карточки — база следующей» здесь нет и быть не должно: иначе
        # порядок плана молча стал бы порядком выполнения. Итоговый SHA даст только
        # явная интеграция на итоговой приёмке (integrated_sha в её ответе).
        by_id = {record["card"]["id"]: record for record in records}
        for record in records:
            record.update(base_sha=mission["base_sha"], base_card_id=None,
                          clarifications_used=len(record["clarifications"]),
                          dependency_results=[
                              {"card_id": dep,
                               "accepted": by_id[dep]["accepted"] is not None,
                               "sha": by_id[dep]["accepted"]["sha"] if by_id[dep]["accepted"] else None,
                               "text": by_id[dep]["accepted"]["text"] if by_id[dep]["accepted"] else None}
                              for dep in record["depends_on"] if dep in by_id])
        final = conn.execute(
            "SELECT answers.payload_json FROM steps JOIN answers ON answers.step_id = steps.id"
            " WHERE steps.mission_id = ? AND steps.stage = ? ORDER BY steps.number DESC LIMIT 1",
            (mission["id"], process.FINAL)).fetchone()
        integrated = json.loads(final["payload_json"]).get("integrated_sha") if final else None
        return records, results, integrated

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
            "unavailable_commits": [sha.lower() for sha in payload.get("unavailable_commits") or []],
        }
        return
    # Замечания из rework и clarification нумеруются по порядку внутри карточки.
    first = len(record["remarks"]) + 1
    record["remarks"] += [{"id": f"remark-{number}", "attempt": step["attempt"], "text": text}
                          for number, text in enumerate(payload["remarks"], start=first)]
    if payload.get("arbiter_verdict") == "BAD_SPEC":
        # finding-1: каждая принятая BAD_SPEC — ровно одна spec-ревизия в
        # replay. Записи clarification она не создаёт: вопроса, ждущего
        # answer, у BAD_SPEC нет (шаг уходит исполнителю с новой спекой), а
        # фантомное неотвеченное clarification раньше прятало этот расход
        # от промптов и бюджетов feedback/clarification.
        record["spec_revisions"] = record.get("spec_revisions", 0) + 1
        record["revisions"] = record["spec_revisions"] + record.get("scope_revisions", 0)
        return
    if payload["verdict"] == "rework":
        record["rejected"].append({**result, "criteria_results": payload["criteria_results"]})
        # D-034: находки доходят до следующего агента целиком — все поля, с номером попытки.
        record["findings"] += [{**finding, "attempt": step["attempt"]}
                               for finding in payload.get("blocking_findings") or []]
    else:
        record["clarifications"].append({"question": payload["clarification_question"], "answer": None})


def _same_repo(first: str, second: str) -> bool:
    def normalized(url: str) -> str:
        return url.strip().rstrip("/").removesuffix(".git").casefold()
    return normalized(first) == normalized(second)
