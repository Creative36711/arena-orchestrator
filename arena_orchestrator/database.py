"""Файл базы: проверка принадлежности, создание, миграция и транзакции.

Программа работает только со своей базой и узнаёт её по метке
``application_id`` в заголовке SQLite. Пока метка не проверена, файл
открывается только для чтения. Чужая, повреждённая или более новая база —
отказ без изменений. Новая база создаётся только явной командой ``init``.
"""

from __future__ import annotations

import os
import sqlite3
import stat
import uuid
from contextlib import closing, contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import quote

from .errors import ConcurrencyError, DatabaseFileError, OrchestratorError, UnconfirmedWriteError
from .files import can_publish, publish

APPLICATION_ID = 0x41524F52  # «AROR»
SCHEMA_VERSION = 9
BUSY_TIMEOUT_MS = 5000

MISSING = "missing"
EMPTY = "empty"
LEGACY = "legacy"    # база версии 0.1.0: без метки, распознаётся по точному набору таблиц
PREVIOUS = "previous"  # база версий 0.2.0 и 0.2.1: схема 2
PREVIOUS3 = "previous3"  # база версий 0.3.x: схема 3
PREVIOUS4 = "previous4"  # база версии 0.4.x: схема 4
PREVIOUS5 = "previous5"  # база схемы 5: контекст ПК проекта
PREVIOUS6 = "previous6"  # база схемы 6: фазы и привязка миссий к фазам
PREVIOUS7 = "previous7"  # база схемы 7: реестр минорных замечаний
PREVIOUS8 = "previous8"  # база схемы 8: реестр ролей проекта
CURRENT = "current"

_OLD_VERSIONS = {LEGACY: "0.1.0", PREVIOUS: "0.2", PREVIOUS3: "0.3", PREVIOUS4: "0.4", PREVIOUS5: "0.4",
               PREVIOUS6: "0.4", PREVIOUS7: "0.4", PREVIOUS8: "0.4"}

_LEGACY_COLUMNS = {
    "projects": {"id", "name", "repo_url", "created_at"},
    "settings": {"key", "value"},
    "missions": {"id", "project_id", "goal", "cards_json", "status", "stage", "current_card_index",
                 "attempt", "paused", "pending_sha", "pending_summary", "pending_files_json",
                 "clarification_question", "accepted_cards_json", "created_at", "updated_at"},
    "events": {"id", "project_id", "mission_id", "event_type", "stage_from", "stage_to",
               "details_json", "created_at"},
    "applied_results": {"project_id", "mission_id", "result_type", "fingerprint", "created_at"},
}

_BASE_TABLES = (
    """
    CREATE TABLE projects (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        repo_url TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE missions (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id),
        goal TEXT,
        cards_json TEXT,
        status TEXT NOT NULL,
        stage TEXT NOT NULL,
        current_card_index INTEGER NOT NULL DEFAULT 0,
        attempt INTEGER NOT NULL DEFAULT 1,
        paused INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id TEXT NOT NULL,
        mission_id TEXT,
        event_type TEXT NOT NULL,
        stage_from TEXT,
        stage_to TEXT,
        details_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )
    """,
)

# Всё, что добавила версия 2. Те же команды обновляют базу версии 0.1.0:
# ни одна таблица, строка или колонка при этом не удаляется.
_NEW_MISSION_COLUMNS = (
    "ALTER TABLE missions ADD COLUMN owner_goal TEXT",
    "ALTER TABLE missions ADD COLUMN base_sha TEXT",
    "ALTER TABLE missions ADD COLUMN clarifications_used INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE missions ADD COLUMN stop_kind TEXT",
    "ALTER TABLE missions ADD COLUMN stop_reason TEXT",
    # Режим миссии включает только владелец (new-mission --parallel): без него миссия
    # идёт по прежним последовательным правилам, а базы прежних версий получают
    # 'sequential' при миграции и продолжают начатое как раньше.
    "ALTER TABLE missions ADD COLUMN execution_mode TEXT NOT NULL DEFAULT 'sequential'"
    " CHECK (execution_mode IN ('sequential', 'parallel'))",
)
_NEW_TABLES = (
    "CREATE UNIQUE INDEX one_active_mission ON missions(project_id) WHERE status = 'active'",
    # Шаг — один выданный промпт. Его id агент обязан вернуть в ответе.
    """
    CREATE TABLE steps (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id),
        mission_id TEXT NOT NULL REFERENCES missions(id),
        number INTEGER NOT NULL,
        stage TEXT NOT NULL,
        card_index INTEGER,
        attempt INTEGER,
        audited_step_id TEXT REFERENCES steps(id),
        status TEXT NOT NULL CHECK (status IN ('open', 'answered', 'cancelled')),
        created_at TEXT NOT NULL,
        closed_at TEXT,
        UNIQUE (mission_id, number),
        CHECK (stage NOT IN ('awaiting_auditor', 'awaiting_clarification') OR audited_step_id IS NOT NULL)
    )
    """,
    # Индекс one_open_step из схем 2–3 здесь больше не создаётся: параллельная миссия
    # держит несколько открытых шагов. Один открытый шаг последовательной миссии
    # теперь гарантирует код внутри IMMEDIATE-транзакции (см. store._open_step):
    # частичный индекс не может зависеть от строки missions, а SQLite всё равно
    # сериализует запись. Миграция прежнего индекса снимает DROP INDEX ниже.
    # Принятые ответы целиком: по ним восстанавливаются история и состояние карточек.
    """
    CREATE TABLE answers (
        step_id TEXT PRIMARY KEY REFERENCES steps(id),
        fingerprint TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    "ALTER TABLE events ADD COLUMN answer_step_id TEXT REFERENCES answers(step_id)",
    # Критичные проблемы принадлежат проекту: незакрытая переходит в следующую миссию.
    """
    CREATE TABLE security_issues (
        project_id TEXT NOT NULL REFERENCES projects(id),
        number INTEGER NOT NULL,
        mission_id TEXT NOT NULL REFERENCES missions(id),
        card_id TEXT,
        description TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
        opened_step_id TEXT NOT NULL REFERENCES answers(step_id),
        opened_sha TEXT,
        opened_at TEXT NOT NULL,
        closed_step_id TEXT REFERENCES answers(step_id),
        closed_sha TEXT,
        closed_basis TEXT,
        closed_at TEXT,
        PRIMARY KEY (project_id, number),
        CHECK ((status = 'closed') = (closed_step_id IS NOT NULL AND closed_basis IS NOT NULL))
    )
    """,
)

# Всё, что добавила версия 3: чего касается критичная проблема. Прежние версии этого не
# записывали, поэтому их проблемы получают «неясно» — тип не угадывается.
_ISSUE_COLUMNS = (
    "ALTER TABLE security_issues ADD COLUMN concerns TEXT NOT NULL DEFAULT 'unclear'"
    " CHECK (concerns IN ('code', 'text', 'unclear'))",
    "ALTER TABLE security_issues ADD COLUMN concerns_reason TEXT",  # если тип указал владелец
)

# Всё, что добавила версия 4: режим миссии и отказ от индекса одного открытого шага.
# Колонка добавляется со значением 'sequential', поэтому активные и остановленные
# миссии прежних версий продолжаются по прежним правилам, а не превращаются в
# параллельные задним числом. DROP INDEX IF EXISTS идемпотентен при повторе migrate.
_PARALLEL_COLUMNS = (
    "ALTER TABLE missions ADD COLUMN execution_mode TEXT NOT NULL DEFAULT 'sequential'"
    " CHECK (execution_mode IN ('sequential', 'parallel'))",
    "DROP INDEX IF EXISTS one_open_step",
)

# Всё, что добавила версия 5: необязательный контекст ПК владельца для проекта
# (UI-PILOT-04). Колонки пустые (NULL), пока владелец их не задаст, поэтому
# промпты прежних баз остаются байт-в-байт прежними.
_PC_COLUMNS = (
    "ALTER TABLE projects ADD COLUMN repo_folder TEXT",
    "ALTER TABLE projects ADD COLUMN host_name TEXT",
    "ALTER TABLE projects ADD COLUMN access_mode TEXT",
)

# Всё, что добавила версия 6: фазы проекта и необязательные связи/заметки.
# Новые колонки nullable, поэтому старые миссии и проекты остаются валидными.
_PHASE_SCHEMA = (
    """
    CREATE TABLE phases (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id),
        name TEXT NOT NULL,
        gates TEXT NOT NULL,
        gates_version INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed', 'blocked', 'superseded'))
    )
    """,
    "ALTER TABLE missions ADD COLUMN phase_id TEXT REFERENCES phases(id)",
    "ALTER TABLE projects ADD COLUMN operator_note TEXT",
)

# Всё, что добавила версия 7: реестр минорных замечаний аудита (D-11). Замечание
# из pass аудитора не блокирует карточку, но не теряется: финальный Reviewer
# обязан дать по каждому открытому минору своей миссии диспозицию (исправить
# карточкой / отложить с обоснованием / отклонить).
_MINOR_SCHEMA = (
    """
    CREATE TABLE minor_remarks (
        project_id TEXT NOT NULL REFERENCES projects(id),
        number INTEGER NOT NULL,
        mission_id TEXT NOT NULL REFERENCES missions(id),
        card_id TEXT,
        step_id TEXT NOT NULL REFERENCES steps(id),
        text TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'fixed', 'dismissed')),
        resolved_step_id TEXT REFERENCES steps(id),
        basis TEXT,
        created_at TEXT NOT NULL,
        PRIMARY KEY (project_id, number),
        CHECK ((status = 'open') = (resolved_step_id IS NULL))
    )
    """,
)

# Всё, что добавила версия 8: реестр ролей проекта (Этап 4, card-1). Роли
# определяют допустимые пути записи для карточек proposal v2: allowed_paths
# карточки обязаны лежать внутри glob-шаблонов роли. Встроенная роль
# process_curator разрешает только skills/docs-процессные пути.
_ROLE_SCHEMA = (
    """
    CREATE TABLE project_roles (
        project_id TEXT NOT NULL REFERENCES projects(id),
        id TEXT NOT NULL,
        role_type TEXT NOT NULL CHECK (role_type IN ('executor', 'audit', 'curator')),
        allowed_paths TEXT NOT NULL,
        min_commands TEXT NOT NULL DEFAULT '[]',
        built_in INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        PRIMARY KEY (project_id, id)
    )
    """,
)

# Всё, что добавила версия 9: skills-inbox и реестр активных скиллов (Этап 4, card-2).
# skill_candidates — inbox предложений скиллов из ответов агентов; skills — активные скиллы.
_SKILLS_SCHEMA = (
    """
    CREATE TABLE skill_candidates (
        project_id TEXT NOT NULL REFERENCES projects(id),
        slug TEXT NOT NULL,
        mission_id TEXT NOT NULL REFERENCES missions(id),
        step_id TEXT NOT NULL REFERENCES steps(id),
        why TEXT NOT NULL,
        commands TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (project_id, slug, mission_id)
    )
    """,
    """
    CREATE TABLE skills (
        project_id TEXT NOT NULL REFERENCES projects(id),
        slug TEXT NOT NULL,
        skill_md TEXT NOT NULL,
        verify_command TEXT NOT NULL,
        promoted_at TEXT NOT NULL,
        PRIMARY KEY (project_id, slug)
    )
    """,
)


def default_db_path() -> Path:
    """Путь по умолчанию — вне репозитория программы.

    Windows: ``%LOCALAPPDATA%\\arena-orchestrator\\orchestrator.db``.
    Linux и macOS: ``$XDG_DATA_HOME/arena-orchestrator/orchestrator.db``,
    иначе ``~/.local/share/arena-orchestrator/orchestrator.db``.
    Другой путь задают ``--db`` или переменная ``ORCHESTRATOR_DB``.
    """
    override = os.environ.get("ORCHESTRATOR_DB")
    if override:
        return Path(os.path.expanduser(override))
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or "~/AppData/Local"
    else:
        base = os.environ.get("XDG_DATA_HOME") or "~/.local/share"
    return Path(os.path.expanduser(base)) / "arena-orchestrator" / "orchestrator.db"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


# --- проверка принадлежности ------------------------------------------------------------

def inspect(path: Path) -> str:
    """Определить, что лежит по пути, ничего не изменяя и не создавая."""
    try:
        info = path.stat()
    except FileNotFoundError:
        return MISSING
    except OSError as exc:
        raise DatabaseFileError(f"Не удалось открыть базу {path}: {exc.strerror or exc}.") from exc
    if not stat.S_ISREG(info.st_mode):
        raise DatabaseFileError(f"{path}: это не файл базы. Проверьте --db.")
    if info.st_size == 0:
        return EMPTY
    try:
        # immutable: SQLite не берёт блокировок, не применяет чужие журналы и не создаёт файлов
        # рядом с базой. Обычный open() не подходит: его close() снимает блокировки процесса.
        with closing(_connect(path, "ro&immutable=1", 0)) as conn:
            # Заголовок можно прочитать и пока другой процесс дописывает файл; сам файл
            # открыт только для чтения.
            conn.execute("PRAGMA writable_schema = ON")
            return _identify(conn, path)
    except sqlite3.Error as exc:
        raise DatabaseFileError(
            f"{path}: файл не читается как база SQLite ({exc}). Он не изменён; проверьте --db."
        ) from exc


def _identify(conn: sqlite3.Connection, path: Path) -> str:
    application_id, version = _marks(conn)
    if application_id == APPLICATION_ID:
        if version == SCHEMA_VERSION:
            return CURRENT
        if version == 2:
            return PREVIOUS
        if version == 3:
            return PREVIOUS3
        if version == 4:
            return PREVIOUS4
        if version == 5:
            return PREVIOUS5
        if version == 6:
            return PREVIOUS6
        if version == 7:
            return PREVIOUS7
        if version == 8:
            return PREVIOUS8
        raise DatabaseFileError(
            f"{path}: база создана другой версией программы (схема {version}, поддерживается "
            f"{SCHEMA_VERSION}). Файл не изменён; используйте подходящую версию программы."
        )
    if application_id == 0 and version == 0 and _has_legacy_schema(conn):
        return LEGACY
    message = f"{path}: в этом файле SQLite нет базы этой программы. Файл не изменён; проверьте --db."
    if path.with_name(f"{path.name}-wal").exists():
        message += (" Рядом есть журнал -wal, он не прочитан. Если это база версии 0.1.0, сначала выполните с "
                    "ней project-list версии 0.1.0: SQLite перенесёт данные из журнала в файл базы.")
    raise DatabaseFileError(message)


def _marks(conn: sqlite3.Connection) -> tuple[int, int]:
    return (conn.execute("PRAGMA application_id").fetchone()[0],
            conn.execute("PRAGMA user_version").fetchone()[0])


def _has_legacy_schema(conn: sqlite3.Connection) -> bool:
    tables = {row["name"] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")}
    return tables == _LEGACY_COLUMNS.keys() and all(
        {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")} == columns
        for table, columns in _LEGACY_COLUMNS.items()
    )


def require_current(path: Path) -> None:
    """Пропустить только готовую базу этой программы."""
    state = inspect(path)
    if state in (MISSING, EMPTY):
        raise DatabaseFileError(
            f"База {path} {'не найдена' if state == MISSING else 'пуста'}. "
            "Проверьте --db или создайте новую базу командой init."
        )
    if state in _OLD_VERSIONS:
        raise DatabaseFileError(
            f"{path}: база версии {_OLD_VERSIONS[state]}. Файл не изменён. Обновите её командой migrate: "
            "программа сначала сохранит резервную копию, история останется."
        )


# --- создание и миграция -----------------------------------------------------------------

def initialize(path: Path) -> bool:
    """Создать новую базу. ``False`` — здесь уже есть готовая база программы."""
    if inspect(path) not in (MISSING, EMPTY):
        _confirm_current(path)
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DatabaseFileError(f"Не удалось создать каталог {path.parent}: {exc.strerror or exc}.") from exc
    with _open(path, "rwc", BUSY_TIMEOUT_MS) as conn, _transaction(conn, "IMMEDIATE"):
        # Пока ждали блокировку, базу по этому пути мог создать другой процесс.
        created = not conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
        if created:
            for statement in (*_BASE_TABLES, *_NEW_MISSION_COLUMNS, *_NEW_TABLES, *_ISSUE_COLUMNS, *_PC_COLUMNS,
                              *_PHASE_SCHEMA, *_MINOR_SCHEMA, *_ROLE_SCHEMA, *_SKILLS_SCHEMA):
                conn.execute(statement)
            _mark(conn)
    if not created:
        require_current(path)
    return created


def migrate(path: Path) -> dict[str, Any]:
    """Обновить базу прежней версии, сначала сохранив её копию рядом.

    При отказе и после прерывания владелец тоже узнаёт, какие файлы остались рядом с базой.
    """
    if inspect(path) not in _OLD_VERSIONS:
        _confirm_current(path)
        report: dict[str, Any] = {"migrated": False, "database": str(path)}
    else:
        ready: list[Path] = []  # копия попадает сюда, только когда она готова
        try:
            _require_safe_copying(path)
            report = _migrate(path, ready)
        except (OrchestratorError, KeyboardInterrupt) as exc:
            said = str(exc) or "База либо прежняя, либо обновлена целиком: команду migrate можно повторить."
            copies = f"Готовая резервная копия: {ready[0]}." if ready else ""
            raise type(exc)(_joined(said, copies, _about_unfinished_copies(path))) from exc
    warning = _joined(report.pop("warning", ""), _about_unfinished_copies(path))
    return {**report, "warning": warning} if warning else report


def _migrate(path: Path, ready: list[Path]) -> dict[str, Any]:
    with _open(path, "rw", BUSY_TIMEOUT_MS) as conn:
        # Версия 0.1.0 включала WAL, и тогда часть данных лежит в соседнем файле. Режим можно
        # сменить, только когда базу никто не использует, — заодно это и проверка.
        conn.execute("PRAGMA journal_mode = DELETE")
        with _transaction(conn, "IMMEDIATE"):
            state = _identify(conn, path)
            if state == CURRENT:  # базу только что обновил другой процесс
                return {"migrated": False, "database": str(path)}
            ready.append(_back_up(path, state))
            if state == LEGACY:
                stopped = _upgrade_from_0_1_0(conn)
                for statement in (*_ISSUE_COLUMNS, *_PC_COLUMNS, *_PHASE_SCHEMA, *_MINOR_SCHEMA, *_ROLE_SCHEMA, *_SKILLS_SCHEMA):
                    conn.execute(statement)
            elif state == PREVIOUS:
                stopped = []
                for statement in (*_ISSUE_COLUMNS, *_PARALLEL_COLUMNS, *_PC_COLUMNS, *_PHASE_SCHEMA,
                                  *_MINOR_SCHEMA, *_ROLE_SCHEMA, *_SKILLS_SCHEMA):
                    conn.execute(statement)
            elif state == PREVIOUS3:  # типы проблем уже записаны, неясных задним числом не появляется
                stopped = []
                for statement in (*_PARALLEL_COLUMNS, *_PC_COLUMNS, *_PHASE_SCHEMA, *_MINOR_SCHEMA,
                                  *_ROLE_SCHEMA, *_SKILLS_SCHEMA):
                    conn.execute(statement)
            elif state == PREVIOUS4:  # не хватает контекста ПК проекта и схемы фаз
                stopped = []
                for statement in (*_PC_COLUMNS, *_PHASE_SCHEMA, *_MINOR_SCHEMA, *_ROLE_SCHEMA, *_SKILLS_SCHEMA):
                    conn.execute(statement)
            elif state == PREVIOUS5:  # не хватает фаз, примечания оператора и реестра миноров
                stopped = []
                for statement in (*_PHASE_SCHEMA, *_MINOR_SCHEMA, *_ROLE_SCHEMA, *_SKILLS_SCHEMA):
                    conn.execute(statement)
            elif state == PREVIOUS6:  # не хватает только реестра минорных замечаний и ролей
                stopped = []
                for statement in (*_MINOR_SCHEMA, *_ROLE_SCHEMA, *_SKILLS_SCHEMA):
                    conn.execute(statement)
            elif state == PREVIOUS7:  # не хватает только реестра ролей проекта и скиллов
                stopped = []
                for statement in (*_ROLE_SCHEMA, *_SKILLS_SCHEMA):
                    conn.execute(statement)
            else:  # PREVIOUS8: не хватает только реестра скиллов
                stopped = []
                for statement in _SKILLS_SCHEMA:
                    conn.execute(statement)
            _mark(conn)
            unclear = _unclear_issues(conn) if state in (LEGACY, PREVIOUS) else {}
            _backfill_project_roles(conn)
    return {"migrated": True, "database": str(path), "backup": str(ready[0]), "stopped_missions": stopped, **unclear}


def _backfill_project_roles(conn: sqlite3.Connection) -> None:
    """Дозаполнить стандартные роли для существующих проектов после миграции."""
    try:
        import json as json_module
        projects = conn.execute("SELECT id FROM projects").fetchall()
        for proj in projects:
            pid = proj["id"]
            # executor: полный доступ
            existing = conn.execute(
                "SELECT id FROM project_roles WHERE project_id = ? AND id = 'executor'",
                (pid,)).fetchone()
            if not existing:
                conn.execute(
                    "INSERT OR IGNORE INTO project_roles "
                    "(project_id, id, role_type, allowed_paths, min_commands, built_in, created_at) "
                    "VALUES (?, 'executor', 'executor', ?, '[]', 0, datetime('now'))",
                    (pid, json_module.dumps(["**"], ensure_ascii=False)))
            # audit: тесты и документация
            existing = conn.execute(
                "SELECT id FROM project_roles WHERE project_id = ? AND id = 'audit'",
                (pid,)).fetchone()
            if not existing:
                conn.execute(
                    "INSERT OR IGNORE INTO project_roles "
                    "(project_id, id, role_type, allowed_paths, min_commands, built_in, created_at) "
                    "VALUES (?, 'audit', 'audit', ?, '[]', 0, datetime('now'))",
                    (pid, json_module.dumps(["tests/**", "docs/**"], ensure_ascii=False)))
            # curator: встроенная роль process_curator
            existing = conn.execute(
                "SELECT id FROM project_roles WHERE project_id = ? AND id = 'process_curator'",
                (pid,)).fetchone()
            if not existing:
                conn.execute(
                    "INSERT OR IGNORE INTO project_roles "
                    "(project_id, id, role_type, allowed_paths, min_commands, built_in, created_at) "
                    "VALUES (?, 'process_curator', 'curator', ?, '[]', 1, datetime('now'))",
                    (pid, json_module.dumps(["skills/**", "docs/process/**"], ensure_ascii=False)))
    except sqlite3.OperationalError:
        pass  # Таблица project_roles ещё не создана (старая база до миграции)


def _confirm_current(path: Path) -> None:
    """Убедиться, что база готова, открыв её через SQLite.

    ``inspect`` журналов не читает. Если ``init`` или ``migrate`` прервали в
    момент записи, файл выглядит готовым, но SQLite откатит его при открытии.
    """
    with transaction(path, "DEFERRED", BUSY_TIMEOUT_MS):
        pass


def _about_unfinished_copies(path: Path) -> str:
    """Что сказать владельцу о временных файлах прерванного копирования. Сама программа их не удаляет."""
    names = []
    with suppress(OSError):  # каталог базы может быть закрыт для чтения
        names = sorted(item.name for item in path.parent.iterdir() if item.name.startswith(f"{path.name}.partial-"))
    if not names:
        return ""
    return (f"Рядом с базой лежат временные файлы: {', '.join(names)}. Это не резервные копии: запись в них могла "
            "прерваться. Программа их не удаляет. Их можно удалить, когда команда migrate нигде не выполняется.")


def _joined(*parts: str) -> str:
    return " ".join(part for part in parts if part)


# Обходной путь — проверить, свободно ли имя, и потом занять его — в промежутке затёр бы чужой файл.
_NO_SAFE_NAME = ("Не удалось сделать резервную копию: на диске с базой нет жёстких ссылок, а без них копия могла бы "
                 "затереть чужой файл. База не изменена. Закройте другие окна программы, скопируйте файл базы (и "
                 "соседние с окончанием -wal и -journal, если они есть) в папку на другом диске и выполните migrate "
                 "там, указав --db.")


def _require_safe_copying(source: Path) -> None:
    """Отказать, пока база не тронута, если копии на этом диске нельзя дать имя, не рискуя чужим файлом."""
    try:
        safe = can_publish(source.with_name(f"{source.name}.partial-{uuid.uuid4().hex}"))
    except OSError as exc:
        raise DatabaseFileError(f"Не удалось сделать резервную копию: {exc.strerror or exc}. База не изменена, "
                                "команду можно повторить.") from exc
    if not safe:
        raise DatabaseFileError(_NO_SAFE_NAME)


def _back_up(source: Path, state: str) -> Path:
    """Сохранить копию рядом с базой. Имя ``.backup-`` она получает, только когда записана целиком и проверена.

    До этого она лежит под именем ``.partial-``: прерванную запись нельзя принять за готовую копию. При сбое
    временный файл остаётся, его имя называет ``_about_unfinished_copies``.
    """
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    draft, target = (source.with_name(f"{source.name}.{kind}-{stamp}") for kind in ("partial", "backup"))
    try:
        with open(draft, "xb"):
            pass
        # Копию снимает отдельное соединение: у соединения с открытой записью backup() ждёт само себя.
        with closing(_connect(source, "ro", BUSY_TIMEOUT_MS)) as original, \
                closing(_connect(draft, "rw", BUSY_TIMEOUT_MS)) as copy:
            original.backup(copy)
        _check_copy(draft, state)
        if not publish(draft, target):
            raise DatabaseFileError(_NO_SAFE_NAME)
    except (OSError, sqlite3.Error) as exc:
        if _is_locked(exc):
            raise
        reason = getattr(exc, "strerror", None) or exc
        raise DatabaseFileError(f"Не удалось сделать резервную копию {target}: {reason}. База не изменена, команду "
                                "можно повторить.") from exc
    with suppress(OSError):  # в Windows этого имени уже нет
        if os.path.samefile(draft, target):  # второе имя готовой копии: вместе с ним ничего не пропадёт
            os.remove(draft)
    return target


def _check_copy(copy_path: Path, state: str) -> None:
    """Убедиться, что в файле копии лежит целая база той же версии.

    Обрывок, в который не успела попасть ни одна страница, SQLite считает исправной пустой базой, поэтому
    одной ``integrity_check`` мало. Полноту самих данных эта проверка не доказывает.
    """
    with closing(_connect(copy_path, "ro", BUSY_TIMEOUT_MS)) as copy:
        try:
            whole = _identify(copy, copy_path) == state
        except DatabaseFileError:
            whole = False
        if not whole or copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise DatabaseFileError("Резервная копия не прошла проверку. База не изменена, команду можно повторить.")


def _upgrade_from_0_1_0(conn: sqlite3.Connection) -> list[str]:
    for statement in _NEW_MISSION_COLUMNS:
        conn.execute(statement)
    stopped = _stop_legacy_missions(conn)
    for statement in _NEW_TABLES:
        conn.execute(statement)
    return stopped


def _unclear_issues(conn: sqlite3.Connection) -> dict[str, Any]:
    """Проблемы без типа, которые теперь открыты: и не закрытые, и закрытые проверкой текста."""
    issues = [
        {"project_id": row["project_id"], "issue": f"sec-{row['number']}", "status_before": row["status"]}
        for row in conn.execute("SELECT project_id, number, status FROM security_issues"
                                " WHERE status = 'open' OR closed_sha IS NULL ORDER BY project_id, number")
    ]
    if not issues:
        return {}
    return {
        "unclear_issues": issues,
        "warning": "Прежняя версия не записывала, чего касаются критичные проблемы, и позволяла закрыть проблему "
                   "в коде проверкой текста. Поэтому проблемы из этого списка считаются открытыми, даже если были "
                   "закрыты: код тогда не проверяли. Закроет их только аудит карточки с кодом. Если проблема точно "
                   "была лишь в тексте, укажите это командой issue-type: прежнее закрытие проверкой текста снова "
                   "засчитают, без новой проверки. Сами записи не изменены.",
    }


def _stop_legacy_missions(conn: sqlite3.Connection) -> list[str]:
    """Остановить активные миссии 0.1.0: продолжить их безопасно нельзя.

    Версия 0.1.0 не сохраняла шаги, базовый SHA, замечания и критичные
    проблемы безопасности, поэтому восстановить их для проверки неоткуда.
    """
    reason = ("Остановлена при переходе с версии 0.1.0: в ней не сохранялись шаги, базовый SHA и "
              "критичные проблемы безопасности. Начните новую миссию.")
    rows = conn.execute(
        "SELECT id, project_id, stage FROM missions WHERE status = 'active' ORDER BY rowid").fetchall()
    for row in rows:
        conn.execute(
            "UPDATE missions SET status = 'stopped', stage = 'stopped', paused = 0, stop_kind = 'migrated',"
            " stop_reason = ?, updated_at = ? WHERE id = ?", (reason, now(), row["id"]))
        conn.execute(
            "INSERT INTO events (project_id, mission_id, event_type, stage_from, stage_to, created_at)"
            " VALUES (?, ?, 'stopped_by_migration', ?, 'stopped', ?)",
            (row["project_id"], row["id"], row["stage"], now()))
    return [row["id"] for row in rows]


def _mark(conn: sqlite3.Connection) -> None:
    conn.execute(f"PRAGMA application_id = {APPLICATION_ID}")
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


# --- соединения и транзакции ---------------------------------------------------------------

@contextmanager
def transaction(path: Path, kind: str, busy_timeout_ms: int) -> Iterator[sqlite3.Connection]:
    """Одна транзакция готовой базы: либо записано всё, либо ничего.

    ``IMMEDIATE`` сразу берёт блокировку записи, поэтому проверка состояния
    и переход неделимы. ``DEFERRED`` даёт согласованный снимок для чтения.
    """
    require_current(path)
    with _open(path, "rw", busy_timeout_ms) as conn, _transaction(conn, kind):
        if _marks(conn) != (APPLICATION_ID, SCHEMA_VERSION):
            raise DatabaseFileError(
                f"{path}: при открытии состояние базы изменилось — вероятно, SQLite отменила запись, "
                "которую прервали на середине. Повторите команду."
            )
        yield conn


@contextmanager
def _transaction(conn: sqlite3.Connection, kind: str) -> Iterator[None]:
    conn.execute(f"BEGIN {kind}")
    try:
        yield
        try:
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            if _is_locked(exc):
                raise
            raise UnconfirmedWriteError(
                f"SQLite не подтвердила запись ({exc}). Прежде чем повторять команду, проверьте "
                "состояние командами status и history."
            ) from exc
    except BaseException:
        try:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass  # важнее исходная ошибка, а закрытие соединения тоже откатывает транзакцию
        raise


@contextmanager
def _open(path: Path, mode: str, busy_timeout_ms: int) -> Iterator[sqlite3.Connection]:
    """Соединение, ошибки SQLite которого превращаются в понятный отказ."""
    try:
        with closing(_connect(path, mode, busy_timeout_ms)) as conn:
            yield conn
    except sqlite3.Error as exc:
        if _is_locked(exc):
            raise ConcurrencyError(
                "База занята другой операцией. Состояние не изменено, команду можно повторить."
            ) from exc
        raise DatabaseFileError(f"{path}: ошибка SQLite ({exc}). Состояние не изменено.") from exc


def _is_locked(exc: Exception) -> bool:
    return isinstance(exc, sqlite3.OperationalError) and "locked" in str(exc)


def _connect(path: Path, mode: str, busy_timeout_ms: int) -> sqlite3.Connection:
    location = path.absolute().as_posix()
    if not location.startswith("/"):
        location = f"/{location}"  # Windows: file:///C:/...
    conn = sqlite3.connect(f"file://{quote(os.fsencode(location), safe='/:')}?mode={mode}", uri=True,
                           timeout=busy_timeout_ms / 1000, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn
