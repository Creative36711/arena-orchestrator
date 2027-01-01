"""Отчёт владельцу: markdown-файл рядом с базой (Этап 4, card-4).

Команда ``report`` собирает в один markdown то, что владелец иначе собирал бы
руками: таймлайн миссии, карточки с попытками и SHA, вопросы аудитора и
находки, гейты фазы и следующий шаг. Отчёт только читает базу через
``status``/``history`` и фазу миссии: он не открывает шагов, не меняет
состояние и ничего не выполняет из ответов агентов.

Стоимость в долларах не считается (D-1): тарифов, цен и денежных сумм в
отчёте нет — это работа процесса, а не смета.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import process
from .answers import MAX_REHEARSAL_RUNS
from .errors import StateError, ValidationError
from .files import publish, sha256_hex
from .store import MAX_HISTORY_LIMIT

# Имя отчёта — рядом с базой и всегда одно и то же для этой базы: повторный
# отчёт обновляет свой файл, а не плодит копии.
REPORT_SUFFIX = ".report.md"
COST_NOTE = "Стоимость в долларах не считается (решение владельца D-1)."
# Разделы отчёта по порядку. Список — часть контракта: по нему видно, что
# отчёт полный, а не только что файл создан.
SECTIONS = (
    "Миссия",
    "Таймлайн",
    "Карточки, попытки и SHA",
    "Вопросы и ответы",
    "Находки и замечания",
    "Гейты",
    "Следующий шаг",
)
# Больше строк в таймлайне подряд всё равно не читают; остаток сворачивается в
# строку с числом, чтобы отчёт не превращался в дамп журнала.
MAX_TIMELINE_ROWS = 500
_SHORT_SHA = 12

EVENT_TITLES = {
    "mission_started": "миссия начата",
    "mission_proposal_applied": "план принят",
    "executor_result_applied": "результат исполнителя",
    "executor_feedback_applied": "feedback исполнителя",
    "feedback_resolution_applied": "резолюция по feedback",
    "auditor_pass": "аудит: pass",
    "auditor_rework": "аудит: rework",
    "auditor_clarification": "аудит: вопрос Reviewer",
    "arbiter_bad_spec": "арбитраж: негодная спецификация",
    "clarification_answer_applied": "ответ Reviewer на вопрос",
    "resume_applied": "возобновление после блокера",
    "final_acceptance_applied": "итоговая приёмка",
    "final_return_applied": "возврат миссии на доработку",
    "stopped_by_owner": "остановлено владельцем",
    "paused": "пауза",
    "resumed": "продолжение",
    "unblocked": "разблокировка",
    "phase_created": "фаза создана",
    "phase_closed": "фаза закрыта",
    "phase_gate_status_recorded": "результаты гейтов записаны",
    "issue_type_set": "тип проблемы задан владельцем",
    "issue_explained": "проблема объяснена агентам",
    "session_label_set": "метка сессии назначена",
    "session_label_cleared": "метка сессии снята",
    "rehearsal_result": "репетиция B0 записана",
    "prompt_issued": "промпт выдан",
    "invalid_answer_detected": "ответ отклонён по формату",
    "correction_issued": "выдана коррекция ответа",
    "invalid_answer_corrected": "ответ исправлен по коррекции",
    "skill_candidate_added": "кандидат в навыки добавлен",
}
# Статусы записи репетиции B0 (answers.REHEARSAL_STATUSES) — по-русски, но с
# кодом в скобках: по нему аудитор сверяет отчёт с журналом.
_REHEARSAL_STATUS = {
    "ready-now": "готова (ready-now)",
    "future-card-ready": "проверена заранее (future-card-ready)",
    "blocked": "заблокирована (blocked)",
}
_RESOLUTIONS = {"answer": "ответ", "revise_card": "новая версия карточки"}
_FEEDBACK_KINDS = {
    "question": "вопрос",
    "blocker": "блокер",
    "scope_request": "запрос области",
    "spec_conflict": "конфликт спецификации",
    "proposal": "предложение",
    "dispute": "спор",
}
_CARD_STATUS = {"accepted": "принята", "in_progress": "в работе", "ready": "готова",
                "blocked": "ждёт зависимость"}


def report_name(db_path: str | Path) -> str:
    """Имя отчёта для этой базы: ``orch.db`` → ``orch.report.md``."""
    stem = Path(db_path).stem or "orchestrator"
    return f"{stem}{REPORT_SUFFIX}"


def report_path(db_path: str | Path) -> Path:
    """Путь отчёта рядом с базой."""
    database = Path(db_path)
    return database.with_name(report_name(database))


def due(mission: dict[str, Any] | None) -> bool:
    """Пора ли писать отчёт: миссия завершена или остановлена.

    Идущую миссию владелец смотрит командой status, а завершённая и
    остановленная уже не изменится: по ним отчёт и пишется (D-1 — отчёт после
    миссии и фазы вместо ручного сбора истории).
    """
    return bool(mission) and mission.get("status") in ("completed", "stopped")


def collect(store: Any, project_id: str, *, events_limit: int = MAX_HISTORY_LIMIT) -> dict[str, Any]:
    """Собрать снимок для отчёта: только чтение базы.

    Таймлайн — журнал событий миссии, самые старые сверху; карточки и итоговый
    SHA — из ``status``, гейты — из фазы миссии. Чего движок не хранит,
    того в отчёте нет: додумывать за него отчёт не должен.
    """
    status = store.status(project_id)
    mission = status.get("mission")
    events = store.history(project_id, events_limit)
    mission_id = mission.get("mission_id") if mission else None
    timeline = [event for event in reversed(events) if event.get("mission_id") == mission_id]
    return {
        "project": status["project"],
        "mission": mission,
        # Фаза именно этой миссии (mission.phase_id), а не текущая фаза проекта:
        # после создания следующей фазы отчёт по старой миссии иначе показал
        # бы чужие гейты и потерял свои.
        "phase": _mission_phase(store, project_id, mission),
        "timeline": timeline,
        "timeline_truncated": len(events) >= events_limit,
        "security_issues": status.get("security_issues") or [],
        "next_action": status.get("next_action") or "",
    }


def _mission_phase(store: Any, project_id: str,
                   mission: dict[str, Any] | None) -> dict[str, Any] | None:
    """Фаза миссии — по ``mission.phase_id``, а не текущая фаза проекта.

    phase_status отдаёт текущую фазу проекта; если за её время создали фазу
    позднее, отчёт по старой миссии показал бы чужие гейты. Миссия с привязкой
    показывает свою фазу, миссия без привязки — прямо пишет, что фазы у неё
    нет. Текущую фазу проекта показываем только когда миссии нет.
    """
    if mission is None:
        record = store.phase_status(project_id)
        return record["phase"] if "phase" in record else record
    phase_id = mission.get("phase_id")
    if not phase_id:
        return None
    return _phase_by_id(store, project_id, phase_id)


def _phase_by_id(store: Any, project_id: str, phase_id: str) -> dict[str, Any] | None:
    """Читать фазу по её id тем же способом, как ``Store.phase_status``.

    Схема и формат записей одинаковые: рекорд фазы, счётчик миссий и результаты
    гейтов (последняя запись событий, иначе встроенная evidence).
    """
    with store._read() as conn:
        row = conn.execute("SELECT * FROM phases WHERE id = ? AND project_id = ?",
                           (phase_id, project_id)).fetchone()
        if row is None:
            return None
        mission_count = conn.execute(
            "SELECT COUNT(*) FROM missions WHERE phase_id = ? AND project_id = ?",
            (phase_id, project_id)).fetchone()[0]
        gates = _loads_gates(row["gates"])
        return {"id": row["id"], "status": row["status"], "gates_version": row["gates_version"],
                "mission_count": mission_count, "project_id": row["project_id"],
                "name": row["name"], "gates": gates,
                "gate_results": _gate_results(conn, project_id, phase_id, row["gates_version"], gates)}


def _loads_gates(value: str) -> Any:
    try:
        return json.loads(value)
    except (TypeError, ValueError) as exc:
        raise StateError(f"gates: сохранённое значение не является JSON ({exc}); база требует проверки") from exc


def _gate_results(conn: Any, project_id: str, phase_id: str, gates_version: Any,
                  gates: Any) -> list[dict[str, str]]:
    """Результаты гейтов фазы: последняя запись событий, иначе встроенная evidence.

    Повтор записи добавляет новое событие: берётся последнее для этой версии
    гейтов, как при закрытии фазы.
    """
    rows = conn.execute(
        "SELECT details_json FROM events WHERE project_id = ? AND event_type = ? ORDER BY id",
        (project_id, "phase_gate_status_recorded")).fetchall()
    for event in reversed(rows):
        try:
            details = json.loads(event["details_json"])
        except (TypeError, ValueError) as exc:
            raise StateError("phase gate results: повреждён details_json события") from exc
        if not isinstance(details, dict):
            raise StateError("phase gate results: details_json события должен быть объектом")
        if details.get("phase_id") != phase_id or details.get("gates_version") != gates_version:
            continue
        return _parse_results(details.get("results", details.get("gate_results")))
    embedded = _embedded_results(gates)
    return embedded if embedded is not None else []


def _parse_results(specification: Any) -> list[dict[str, str]]:
    """Разобрать список результатов гейтов {id, status, basis} без побочных эффектов."""
    if isinstance(specification, dict) and "results" in specification:
        specification = specification["results"]
    if not isinstance(specification, list):
        raise StateError("phase gate results: ожидается список объектов {id, status, basis}")
    results: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, item in enumerate(specification):
        where = f"phase gate results[{index}]"
        if not isinstance(item, dict) or {"id", "status", "basis"} - item.keys():
            raise StateError(f"{where}: ожидается объект с полями id, status, basis")
        gate_id = str(item["id"])
        if gate_id in seen:
            raise StateError(f"{where}: дубликат гейта {gate_id}")
        seen.add(gate_id)
        results.append({"id": gate_id, "status": str(item["status"]), "basis": str(item["basis"])})
    return results


def _embedded_results(gates: Any) -> list[dict[str, str]] | None:
    """Поддержать результат, уже записанный в неизменяемом JSON гейтов."""
    if isinstance(gates, dict) and isinstance(gates.get("id"), str):
        gates = [gates]
    if not isinstance(gates, list) or not gates:
        return None
    if not all(isinstance(gate, dict) and ("status" in gate or "basis" in gate) for gate in gates):
        return None
    try:
        return _parse_results([{"id": gate.get("id"), "status": gate.get("status"),
                                "basis": gate.get("basis")} for gate in gates])
    except StateError:
        return None


def render(snapshot: dict[str, Any], *, created_at: datetime | None = None) -> str:
    """Собрать markdown-отчёт из снимка ``collect``."""
    project = snapshot.get("project") or {}
    mission = snapshot.get("mission")
    timeline = snapshot.get("timeline") or []
    issues = snapshot.get("security_issues") or []
    facts, reviews = _card_facts(timeline)
    lines: list[str] = [f"# Отчёт владельцу: {_text(project.get('name'))}", ""]
    lines += _header(snapshot, created_at or datetime.now(timezone.utc))
    lines += _section_mission(mission)
    lines += _section_timeline(timeline, bool(snapshot.get("timeline_truncated")))
    lines += _section_cards(mission, facts)
    lines += _section_questions(facts)
    lines += _section_findings(facts, issues)
    lines += _section_gates(mission, snapshot.get("phase"), _plan_criteria(timeline), reviews,
                            _rehearsal_facts(timeline, mission))
    lines += _section_next(snapshot.get("next_action") or "")
    lines += ["", f"_{COST_NOTE}_", ""]
    return _normalize(lines)


def write(store: Any, project_id: str, db_path: str | Path, *, out: str | Path | None = None,
          created_at: datetime | None = None) -> dict[str, Any]:
    """Записать отчёт рядом с базой (или в новый файл ``out``).

    Разница между путями — не косметика. Файл рядом с базой принадлежит
    программе и у него постоянное имя: повтор отчёта обновляет его — но
    только если там уже лежит отчёт этой команды; чужой файл или ссылка
    с этим именем — отказ с кодом 2, а не тихая замена. ``--out``
    выбирает владелец, под этим именем может лежать что угодно — вплоть до
    самой базы, — поэтому там имя только занимается, а занятое имя это отказ,
    как у ``prompt --out``: тихая замена чужого файла недопустима.
    """
    snapshot = collect(store, project_id)
    text = render(snapshot, created_at=created_at)
    data = _encoded(text)
    if out is None:
        target = report_path(db_path)
        _replace(target, data, project_id)
    else:
        target = Path(out)
        _create(target, data)
    mission = snapshot.get("mission") or {}
    return {
        "saved": str(target),
        "bytes": len(data),
        "sha256": sha256_hex(data),
        "project_id": project_id,
        "mission_id": mission.get("mission_id"),
        "mission_status": mission.get("status"),
        "sections": list(SECTIONS),
        "next_action": snapshot["next_action"],
    }


def _encoded(text: str) -> bytes:
    """Байты отчёта: в Windows с BOM, чтобы блокнот и PowerShell видели кириллицу."""
    encoding = "utf-8-sig" if os.name == "nt" else "utf-8"
    return f"{text.rstrip()}\n".replace("\n", os.linesep).encode(encoding)


def _replace(target: Path, data: bytes, project_id: str) -> None:
    """Заменить файл отчёта целиком: черновик рядом, потом одно действие системы.

    Отчёт — собственный файл программы с постоянным именем, поэтому обновлять
    его можно — но только если на месте уже лежит отчёт этой команды для того
    же проекта. Чужой файл, отчёт другого проекта или ссылка с этим именем
    затираются молча меньше не при каких условиях: это отказ с кодом 2, как у
    ``--out``. Прерванная запись оставит черновик, а не половину отчёта.
    """
    if not target.parent.is_dir():
        raise ValidationError(f"Папка отчёта не существует: {target.parent}.")
    if target.is_symlink():
        raise ValidationError(
            f"Файл {target} — символическая ссылка, а не отчёт команды report: он не будет "
            "заменён. Удалите ссылку вручную или укажите другой путь через --out.")
    if target.exists():
        _check_own_report(target, project_id)
    draft = target.with_name(f"{target.name}-{uuid.uuid4().hex}.draft")
    try:
        with open(draft, "xb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(draft, target)
    except OSError as exc:
        try:
            draft.unlink()
        except OSError:
            pass
        raise ValidationError(f"Не удалось записать отчёт {target}: {exc.strerror or exc}.") from exc


def _check_own_report(target: Path, project_id: str) -> None:
    """Существующий файл — отчёт этой команды для этого проекта? Иначе отказ.

    Файл рядом с базой держит отчёт одного проекта: повтор отчёта обновляет
    его только если там уже лежит отчёт этого же проекта. Сверка по заголовку
    из render: первая строка «# Отчёт владельцу:» и строка «Проект» с id —
    с учётом BOM и CRLF. Всё остальное (чужой файл, отчёт другого проекта,
    повреждённый текст) — не наш: его не трогать, как файл под ``--out``.
    """
    try:
        text = target.read_bytes().decode("utf-8-sig")
    except OSError as exc:
        raise ValidationError(f"Не удалось прочитать файл {target}: {exc.strerror or exc}.") from exc
    except UnicodeDecodeError as exc:
        raise ValidationError(
            f"Файл {target} не является отчётом команды report (не UTF-8): он не будет перезаписан.") from exc
    if _report_header(text).startswith("# Отчёт владельцу:") and (
            f"| Проект | `{project_id}`" in _report_header(text)):
        return
    raise ValidationError(
        f"Файл {target} уже существует, но не является отчётом команды report для проекта "
        f"{project_id}: он не будет перезаписан. Удалите файл вручную или укажите другой "
        "путь через --out.")


def _report_header(text: str) -> str:
    """Заголовок отчёта с учётом BOM и CRLF: BOM декодирован, переносы унифицированы."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _create(target: Path, data: bytes) -> None:
    """Занять свободное имя под отчёт (``--out``), не заменяя существующий файл.

    Имя занимается одним действием системы (``files.publish``), поэтому
    чужой файл не может быть затёрт даже наполовину: занятое имя — это отказ с
    понятным текстом, а черновик рядом удаляется. Путь, который не признаёт
    имя файла (пустая строка, корень, папка) — тоже отказ, а не сбой.
    """
    if not target.parent.is_dir():
        raise ValidationError(f"Папка отчёта не существует: {target.parent}.")
    if not target.name:
        raise ValidationError(
            f"Путь {target} не содержит имя файла: --out требует путь к файлу, а не к папке.")
    if target.is_dir():
        raise ValidationError(
            f"Путь {target} — папка, а не файл: --out требует имя файла, куда записать отчёт.")
    draft = target.with_name(f"{target.name}-{uuid.uuid4().hex}.draft")
    try:
        with open(draft, "xb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        if not publish(draft, target):
            raise ValidationError(
                f"Файл {target} не создан: на этом диске нет жёстких ссылок, а без них "
                "сохранение могло бы затереть чужой файл. Укажите папку на другом диске "
                "или повторите команду без --out.")
    except FileExistsError as exc:
        raise ValidationError(
            f"Файл {target} уже существует и не будет перезаписан: --out сохраняет только "
            "в новый файл. Укажите другое имя или удалите этот файл вручную.") from exc
    except OSError as exc:
        raise ValidationError(f"Не удалось записать отчёт {target}: {exc.strerror or exc}.") from exc
    finally:
        try:
            os.remove(draft)  # в Linux после publish у файла два имени
        except OSError:
            pass


def _header(snapshot: dict[str, Any], created_at: datetime) -> list[str]:
    project = snapshot.get("project") or {}
    mission, phase = snapshot.get("mission"), snapshot.get("phase")
    rows: list[tuple[Any, ...]] = [
        ("Проект", f"`{_code(project.get('id'))}` — {_text(project.get('name'))}"),
        ("Репозиторий", f"`{_code(project.get('repo_url'))}`"),
    ]
    if mission:
        rows += [
            ("Миссия", f"`{_code(mission.get('mission_id'))}`"),
            ("Состояние миссии", _state_text(mission)),
            ("Режим", "параллельный" if mission.get("execution_mode") == process.PARALLEL_MODE
             else "последовательный"),
            ("База миссии (SHA)", f"`{_code(mission.get('base_sha'))}`"),
            (_sha_label(mission),
             f"`{_code(mission.get('result_sha') or mission.get('integrated_sha'))}`"),
        ]
    else:
        rows.append(("Миссия", "миссий ещё не было"))
    if phase:
        rows.append(("Фаза", f"`{_code(phase.get('id'))}` — {_text(phase.get('name'))}; статус "
                              f"{_text(phase.get('status'))}, гейты версии "
                              f"{_text(phase.get('gates_version'))}"))
    elif mission:
        rows.append(("Фаза", "у миссии нет привязанной фазы"))
    else:
        rows.append(("Фаза", "фазы нет"))
    rows += [
        ("Отчёт создан (UTC)", _stamp(created_at.isoformat())),
        ("Стоимость", "не считается (D-1), денежных сумм в отчёте нет"),
    ]
    return _table(rows, ("Поле", "Значение"))


def _section_mission(mission: dict[str, Any] | None) -> list[str]:
    lines = ["", f"## {SECTIONS[0]}", ""]
    if not mission:
        return lines + ["Миссий ещё не было: первую владелец начинает командой new-mission.", ""]
    rows: list[tuple[Any, ...]] = [
        ("Цель владельца", _text(mission.get("owner_goal"))),
        ("Цель плана", _text(mission.get("goal"))),
        ("Статус", _text(mission.get("status"))),
        ("Этап", f"`{_code(mission.get('stage'))}`"),
    ]
    if mission.get("base_sha") is None:
        rows.append(("Ход карточек", "миссия версии 0.1.0: он сохранился только в history"))
    else:
        rows.append(("База миссии (SHA)", f"`{_code(mission.get('base_sha'))}`"))
        rows.append((_sha_label(mission),
                     f"`{_code(mission.get('result_sha') or mission.get('integrated_sha'))}`"))
    current = mission.get("current_card")
    if current:
        rows.append(("Текущая карточка", f"`{_code(current.get('id'))}`; попытка "
                                         f"{_text(current.get('attempt'))}; разъяснения "
                                         f"{_text(current.get('clarifications'))}"))
    if mission.get("integration_required"):
        rows.append(("Интеграция", _text(mission.get("integration"))))
    if mission.get("paused"):
        rows.append(("Пауза", "миссия приостановлена"))
    if mission.get("stop_kind"):
        rows.append(("Остановка", f"{_text(mission.get('stop_kind'))}: "
                                  f"{_text(mission.get('stop_reason'))}"))
    if mission.get("open_minors") is not None:
        rows.append(("Открытые миноры", _text(mission.get("open_minors"))))
    return lines + _table(rows, ("Поле", "Значение"))


def _section_timeline(timeline: list[dict[str, Any]], truncated: bool) -> list[str]:
    lines = ["", f"## {SECTIONS[1]}", ""]
    if not timeline:
        return lines + ["Событий этой миссии пока нет.", ""]
    shown = timeline[-MAX_TIMELINE_ROWS:]
    if truncated or len(shown) < len(timeline):
        lines += [f"Показаны последние {len(shown)} событий из {len(timeline)}: более ранние "
                  "остались в журнале (history).", ""]
    rows = [(_stamp(event.get("created_at")),
             _event_title(event.get("event_type")),
             _transition(event),
             f"`{_code(_card_of(event))}`",
             _short((event.get("details") or {}).get("sha")),
             _event_details(event))
            for event in shown]
    return lines + _table(rows, ("Когда (UTC)", "Событие", "Переход", "Карточка", "SHA",
                                "Подробности"))


def _section_cards(mission: dict[str, Any] | None, facts: dict[str, dict[str, Any]]) -> list[str]:
    lines = ["", f"## {SECTIONS[2]}", ""]
    cards = (mission or {}).get("cards") or []
    if not cards:
        if mission and mission.get("base_sha") is None:
            # Миссия версии 0.1.0: карточки и попытки в базе не хранились —
            # они сохранились только в истории и таймлайне отчёта. Сказать,
            # что «план ещё не принят», при completed/stopped было бы неправдой.
            return lines + ["Карточек и попыток в базе нет: миссия версии 0.1.0 — они "
                            "сохранились только в истории и таймлайне отчёта (history).", ""]
        return lines + ["Карточек пока нет: план миссии ещё не принят.", ""]
    rows = []
    for number, card in enumerate(cards, start=1):
        fact = facts.get(card.get("id")) or _empty_fact()
        rows.append((str(number),
                     f"`{_code(card.get('id'))}`",
                     _text(card.get("title")),
                     _short(card.get("base_sha")),
                     f"`{_code(card.get('accepted_sha') or fact['accepted_sha'])}`",
                     _attempts(fact),
                     _clarifications(card, fact),
                     _text(_card_status(card, fact))))
    lines += _table(rows, ("#", "Карточка", "Заголовок", "База (SHA)", "Принято (SHA)",
                          "Попытки", "Разъяснения", "Статус"))
    if (mission or {}).get("integration_required"):
        lines += ["", f"Интеграция принятых карточек: {_text((mission or {}).get('integration'))}."]
    return lines


def _section_questions(facts: dict[str, dict[str, Any]]) -> list[str]:
    lines = ["", f"## {SECTIONS[3]}", ""]
    asked = 0
    for card_id in sorted(facts):
        fact = facts[card_id]
        for number, item in enumerate(fact["questions"], start=1):
            asked += 1
            lines.append(f"- `{_code(card_id)}`, вопрос {number} (попытка "
                         f"{_text(item.get('attempt'))}): «{_text(item.get('question'))}»")
            answer = f"  - Ответ Reviewer: «{_text(item.get('answer'))}»"
            if item.get("resolution"):
                answer += f"; резолюция: {_resolutions(item['resolution'])}"
            lines.append(answer)
        for number, item in enumerate(fact["feedbacks"], start=1):
            asked += 1
            lines.append(f"- `{_code(card_id)}`, feedback {number} (попытка "
                         f"{_text(item.get('attempt'))}): {_feedback_kind(item.get('kind'))}, "
                         f"{'блокирующий' if item.get('blocking') else 'неблокирующий'}: "
                         f"«{_text(item.get('message'))}»")
            if item.get("requested_paths"):
                lines.append("  - Запрошены пути: " + ", ".join(
                    f"`{_code(path)}`" for path in item["requested_paths"]))
            if item.get("resolution") or item.get("answer"):
                lines.append(f"  - Резолюция Reviewer: {_resolutions(item.get('resolution'))}; "
                             f"«{_text(item.get('answer'))}»")
    if not asked:
        return lines + ["Вопросов и блокирующих feedback у этой миссии не было.", ""]
    return lines + [""]


def _section_findings(facts: dict[str, dict[str, Any]], issues: list[dict[str, Any]]) -> list[str]:
    lines = ["", f"## {SECTIONS[4]}", ""]
    findings = [(card_id, item) for card_id in sorted(facts) for item in facts[card_id]["findings"]]
    remarks = [(card_id, item) for card_id in sorted(facts) for item in facts[card_id]["remarks"]]
    if findings:
        lines += ["### Находки аудитора (blocking_findings)", ""]
        for card_id, item in findings:
            lines.append(f"- `{_code(item.get('id'))}` — `{_code(card_id)}`, попытка "
                         f"{_text(item.get('attempt'))}: {_text(item.get('symptom'))}")
            if item.get("file"):
                lines.append(f"  - Файл: `{_code(item['file'])}`")
            if item.get("failing_check"):
                lines.append(f"  - Упавшая проверка: {_text(item['failing_check'])}")
            if item.get("required_fix"):
                lines.append(f"  - Требуется: {_text(item['required_fix'])}")
        lines.append("")
    if remarks:
        lines += ["### Замечания аудитора", ""]
        for card_id, item in remarks:
            lines.append(f"- `{_code(card_id)}`, попытка {_text(item.get('attempt'))} "
                         f"({_event_title(item.get('verdict'))}): {_text(item.get('text'))}")
        lines.append("")
    lines += ["### Критичные проблемы проекта", ""]
    if not issues:
        lines.append("Критичных проблем безопасности в проекте не было.")
    else:
        lines += [f"- `{_code(issue.get('id'))}` ({_text(issue.get('status'))}, "
                  f"{_text(issue.get('concerns'))}): {_text(issue.get('description'))}"
                  for issue in issues]
        opened = [issue for issue in issues if issue.get("status") == "open"]
        if opened:
            lines += ["", f"Открытых проблем: {len(opened)} — их ещё не закрыла ни одна проверка."]
    return lines + [""]


def _section_gates(mission: dict[str, Any] | None, phase: dict[str, Any] | None,
                   criteria: list[dict[str, Any]], reviews: dict[str, dict[str, Any]],
                   rehearsal: dict[str, Any]) -> list[str]:
    lines = ["", f"## {SECTIONS[5]}", ""]
    lines += ["### Критерии миссии", ""]
    if criteria:
        lines += _table([(f"`{_code(item.get('id'))}`", _text(item.get("text")))
                         for item in criteria], ("Критерий", "Формулировка"))
    else:
        lines += ["Критериев миссии нет: план либо не принят, либо принят без критериев.", ""]
    lines += ["### Итоговая приёмка карточек", ""]
    if reviews:
        lines += [f"Карточек подтверждено: {_confirmed(reviews)} из {len(reviews)}.", ""]
        lines += _table([(f"`{_code(card_id)}`", _text(item.get("result")), _text(item.get("basis")))
                         for card_id, item in reviews.items()],
                        ("Карточка", "Результат", "Основание"))
    else:
        lines += ["Итоговой приёмки ещё не было.", ""]
    lines += ["### Гейты фазы", ""]
    if phase and phase.get("gates"):
        results = {item["id"]: item for item in phase.get("gate_results") or []}
        rows = []
        for gate in _gate_list(phase.get("gates")):
            result = results.get(gate["id"]) or {}
            rows.append((f"`{_code(gate['id'])}`", _text(gate["text"]),
                         _text(result.get("status") or "результата нет"),
                         _text(result.get("basis"))))
        lines += _table(rows, ("Гейт", "Что проверяет", "Статус", "Основание"))
        lines += ["", f"Фаза `{_code(phase.get('id'))}`: статус {_text(phase.get('status'))}, "
                      f"гейты версии {_text(phase.get('gates_version'))}, миссий в фазе "
                      f"{_text(phase.get('mission_count'))}.", ""]
    elif phase:
        lines += [f"У фазы `{_code(phase.get('id'))}` гейтов нет.", ""]
    elif mission:
        lines += ["У миссии нет привязанной фазы: гейтов фазы нет.", ""]
    else:
        lines += ["Фаза не заведена: гейтов фазы нет.", ""]
    lines += ["### Репетиция B0", ""]
    if mission is None:
        lines += ["Миссии нет — репетиции B0 не к чему относиться.", ""]
        return lines
    lines += _table([("Требуется", _rehearsal_required_text(rehearsal)),
                     ("Записана", _rehearsal_record_text(rehearsal)),
                     ("Действует", _rehearsal_force_text(rehearsal))],
                    ("Поле", "Значение"))
    if not rehearsal["recorded"]:
        lines += ["Записи репетиции нет: в журнале этой миссии нет события rehearsal_result, "
                  "поэтому статусов карточек из details.results тоже нет.", ""]
        return lines
    if not rehearsal["results"]:
        lines += ["Карточек в записи репетиции нет: событие rehearsal_result не несёт results.", ""]
        return lines
    runs = sum(1 for item in rehearsal["results"] if item.get("ran"))
    lines += [f"Записи по карточкам (details.results), прогонов oracle: {runs} из "
              f"{MAX_REHEARSAL_RUNS}.", ""]
    lines += _table([(f"`{_code(item.get('card_id'))}`",
                      _REHEARSAL_STATUS.get(str(item.get("status")), _text(item.get("status"))),
                      "был" if item.get("ran") else "не было",
                      _text(item.get("detail")))
                     for item in rehearsal["results"]],
                    ("Карточка", "Статус", "Прогон oracle", "Подробности"))
    return lines


def _rehearsal_facts(timeline: list[dict[str, Any]],
                     mission: dict[str, Any] | None) -> dict[str, Any]:
    """Что журнал знает о репетиции B0: нужна ли, когда записана, действует ли.

    Правило берётся у гейта старта, а не у отчёта: репетиция требуется
    ровно тогда, когда у последнего принятого плана есть критерии миссии —
    bootstrap-миссия с критериями требует её так же, как обычная, а плану без
    критериев — нет; запись действует, только если она новее последнего
    принятого плана (перевыдача обнуляет прежнюю) и в ней нет blocked.
    """
    bootstrap: bool | None = None
    plan_index = plan_at = None
    rehearsal_index = None
    record: dict[str, Any] = {}
    for index, event in enumerate(timeline):
        kind = event.get("event_type")
        details = event.get("details") or {}
        if kind == "mission_started" and bootstrap is None:
            bootstrap = bool(details.get("bootstrap"))
        elif kind == "mission_proposal_applied":
            plan_index, plan_at = index, event.get("created_at")
        elif kind == "rehearsal_result":
            rehearsal_index = index
            record = {"created_at": event.get("created_at"), **details}
    if bootstrap is None:
        bootstrap = bool((mission or {}).get("bootstrap"))
    criteria = _plan_criteria(timeline)
    results = [item for item in record.get("results") or [] if isinstance(item, dict)]
    blocked = [str(item.get("card_id")) for item in results if item.get("status") == "blocked"]
    stale = (rehearsal_index is not None and plan_index is not None
             and rehearsal_index <= plan_index)
    return {
        "bootstrap": bootstrap,
        "required": bool(criteria),
        "has_criteria": bool(criteria),
        "recorded": rehearsal_index is not None,
        "recorded_at": record.get("created_at"),
        "recorded_sha": record.get("base_sha"),
        "plan_at": plan_at,
        "results": results,
        "blocked": blocked,
        "stale": stale,
        "in_force": rehearsal_index is not None and not stale and not blocked,
    }


def _rehearsal_required_text(rehearsal: dict[str, Any]) -> str:
    if rehearsal["required"]:
        return ("да: у последнего принятого плана есть критерии миссии — до первого промпта "
                "Executor нужна чистая запись репетиции")
    if rehearsal["bootstrap"]:
        return "нет: миссия планировочная (bootstrap) — репетиция B0 не требуется"
    if not rehearsal["has_criteria"]:
        return "нет: у последнего принятого плана нет критериев миссии"
    return "нет"


def _rehearsal_record_text(rehearsal: dict[str, Any]) -> str:
    if not rehearsal["recorded"]:
        return "записи нет: в журнале нет события rehearsal_result"
    parts = [_stamp(rehearsal["recorded_at"])]
    if rehearsal["recorded_sha"]:
        parts.append(f"база `{_code(rehearsal['recorded_sha'])}`")
    return ", ".join(parts)


def _rehearsal_force_text(rehearsal: dict[str, Any]) -> str:
    if not rehearsal["recorded"]:
        return "нечего проверять: записи нет"
    if rehearsal["stale"]:
        when = f" ({_stamp(rehearsal['plan_at'])})" if rehearsal["plan_at"] else ""
        return (f"нет: запись старше последнего принятого плана{when} — "
                "перевыдача плана обнулила её")
    if rehearsal["blocked"]:
        return ("нет: заблокированы карточки "
                + ", ".join(f"`{_code(item)}`" for item in rehearsal["blocked"]))
    return "да: запись новее последнего принятого плана, заблокированных карточек нет"


def _section_next(action: str) -> list[str]:
    return ["", f"## {SECTIONS[6]}", "",
            action.strip() or "Следующий шаг не определён: смотрите команду status.", ""]


def _table(rows: list[tuple[Any, ...]], header: tuple[str, ...]) -> list[str]:
    """Markdown-таблица: переносы строк и разделители ячеек не ломают разметку."""
    lines = ["| " + " | ".join(header) + " |",
             "|" + "|".join(" --- " for _ in header) + "|"]
    lines += ["| " + " | ".join(_cell(value) for value in row) + " |" for row in rows]
    return lines + [""]


def _normalize(lines: list[str]) -> str:
    """Убрать пустые строки-дубли: отчёт читают глазами, а не diff-ом."""
    text = "\n".join(lines)
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    return text.strip("\n") + "\n"


def _empty_fact() -> dict[str, Any]:
    return {"attempts": {}, "results": [], "remarks": [], "findings": [], "questions": [],
            "feedbacks": [], "accepted_sha": None}


def _card_facts(timeline: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]],
                                                          dict[str, dict[str, Any]]]:
    """Что известно о карточках по журналу событий: попытки, вопросы, находки, SHA.

    Разбор идёт по сохранённым ответам, а не по пересказу: у каждого замечания,
    вопроса и находки остаётся своя попытка и свой SHA.
    """
    facts: dict[str, dict[str, Any]] = {}
    reviews: dict[str, dict[str, Any]] = {}
    for event in timeline:
        details = event.get("details") or {}
        answer = event.get("answer") or {}
        if not isinstance(answer, dict):
            answer = {}
        kind = event.get("event_type")
        attempt = details.get("attempt")
        if kind == "final_acceptance_applied":
            for review in answer.get("card_reviews") or []:
                if isinstance(review, dict) and review.get("card_id"):
                    reviews[review["card_id"]] = review
            continue
        card_id = details.get("card_id") or answer.get("card_id")
        if not card_id:
            continue
        fact = facts.setdefault(card_id, _empty_fact())
        if attempt is not None:
            fact["attempts"][attempt] = kind
        if kind == "executor_result_applied":
            fact["results"].append({"attempt": attempt, "sha": details.get("sha"),
                                    "branch": details.get("branch")})
        elif kind == "executor_feedback_applied":
            fact["feedbacks"].append({"attempt": attempt, "kind": answer.get("kind"),
                                      "message": answer.get("message"),
                                      "blocking": answer.get("blocking"),
                                      "requested_paths": answer.get("requested_paths") or [],
                                      "resolution": None, "answer": None})
        elif kind == "feedback_resolution_applied":
            pending = next((item for item in reversed(fact["feedbacks"])
                            if item["resolution"] is None), None)
            if pending is not None:
                pending["resolution"] = answer.get("resolution")
                pending["answer"] = answer.get("answer")
        elif kind == "auditor_pass":
            fact["accepted_sha"] = details.get("sha")
            _add_remarks(fact, answer, attempt, kind)
        elif kind == "auditor_rework":
            _add_remarks(fact, answer, attempt, kind)
            for finding in answer.get("blocking_findings") or []:
                if isinstance(finding, dict):
                    fact["findings"].append({**finding, "attempt": attempt})
        elif kind == "auditor_clarification":
            _add_remarks(fact, answer, attempt, kind)
            if answer.get("clarification_question"):
                fact["questions"].append({"attempt": attempt,
                                          "question": answer["clarification_question"],
                                          "answer": None, "resolution": None})
        elif kind == "clarification_answer_applied":
            pending = next((item for item in reversed(fact["questions"])
                            if item["answer"] is None), None)
            if pending is not None:
                pending["answer"] = answer.get("answer")
                pending["resolution"] = answer.get("resolution")
    return facts, reviews


def _add_remarks(fact: dict[str, Any], answer: dict[str, Any], attempt: Any, verdict: str) -> None:
    for text in answer.get("remarks") or []:
        if isinstance(text, str) and text.strip():
            fact["remarks"].append({"attempt": attempt, "verdict": verdict, "text": text})


def _plan_criteria(timeline: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Критерии миссии из последнего применённого плана (proposal v2).

    Поиск назад по всем планам нельзя: перевыдача плана без критериев снимает
    их, а старые критерии уже не действуют. Берётся именно последний
    ``mission_proposal_applied`` — с критериями или без.
    """
    for event in reversed(timeline):
        if event.get("event_type") == "mission_proposal_applied":
            criteria = (event.get("details") or {}).get("criteria")
            return [item for item in criteria or [] if isinstance(item, dict)]
    return []


def _gate_list(gates: Any) -> list[dict[str, str]]:
    """Гейты фазы как список ``{id, text}``: список объектов или карта id → описание."""
    if isinstance(gates, dict) and isinstance(gates.get("id"), str):
        gates = [gates]
    if isinstance(gates, list):
        return [{"id": str(gate.get("id")), "text": _gate_text(gate)}
                for gate in gates if isinstance(gate, dict) and gate.get("id")]
    if isinstance(gates, dict):
        return [{"id": str(gate_id), "text": _gate_text(text)} for gate_id, text in gates.items()]
    return []


def _gate_text(gate: Any) -> str:
    if isinstance(gate, dict):
        return str(gate.get("text") or gate.get("description") or gate.get("title") or "")
    return "" if gate is None else str(gate)


def _attempts(fact: dict[str, Any]) -> str:
    used = max(fact["attempts"]) if fact["attempts"] else len(fact["results"])
    return "0" if not used else f"{_text(used)} из {process.MAX_ATTEMPTS}"


def _clarifications(card: dict[str, Any], fact: dict[str, Any]) -> str:
    used = card.get("clarifications_used")
    if used is None:
        used = len(fact["questions"])
    return "0" if not used else f"{_text(used)} из {process.MAX_CLARIFICATIONS}"


def _card_status(card: dict[str, Any], fact: dict[str, Any]) -> str:
    known = card.get("status")
    if isinstance(known, str):
        return _CARD_STATUS.get(known, known)
    if card.get("accepted") or fact.get("accepted_sha"):
        return "принята"
    if fact["results"] or fact["attempts"]:
        return "в работе"
    return "не начата"


def _confirmed(reviews: dict[str, dict[str, Any]]) -> int:
    return sum(1 for item in reviews.values() if item.get("result") == "confirmed")


def _card_of(event: dict[str, Any]) -> Any:
    answer = event.get("answer") or {}
    return (event.get("details") or {}).get("card_id") or (
        answer.get("card_id") if isinstance(answer, dict) else None)


def _sha_label(mission: dict[str, Any]) -> str:
    """У законченной миссии SHA итоговый, у идущей — тот, на котором она стоит сейчас."""
    return "Итоговый SHA" if mission.get("status") in ("completed", "stopped") else "Текущий SHA"


def _state_text(mission: dict[str, Any]) -> str:
    status = _text(mission.get("status"))
    stage = mission.get("stage")
    return f"{status}, этап `{_code(stage)}`" if stage else status


def _event_title(event_type: Any) -> str:
    name = str(event_type or "")
    return EVENT_TITLES.get(name, f"`{_code(name)}`")


def _transition(event: dict[str, Any]) -> str:
    source, target = event.get("stage_from"), event.get("stage_to")
    if not source and not target:
        return ""
    if not source or not target:
        return f"`{_code(source or target)}`"
    return f"`{_code(source)}` → `{_code(target)}`"


def _event_details(event: dict[str, Any]) -> str:
    """Короткая суть события: попытка, вердикт, проблемы, следующий шаг."""
    details = event.get("details") or {}
    answer = event.get("answer") or {}
    if not isinstance(answer, dict):
        answer = {}
    parts: list[str] = []
    if details.get("attempt") is not None:
        parts.append(f"попытка {_text(details['attempt'])}")
    if answer.get("verdict"):
        parts.append(f"вердикт {_text(answer['verdict'])}")
    if answer.get("decision"):
        parts.append(f"решение {_text(answer['decision'])}")
    if answer.get("resolution"):
        parts.append(f"резолюция {_resolutions(answer['resolution'])}")
    if answer.get("blocking"):
        parts.append("блокирующий")
    if details.get("stop_kind"):
        parts.append(f"остановка {_text(details['stop_kind'])}")
    if details.get("phase_id"):
        parts.append(f"фаза `{_code(details['phase_id'])}`")
    if answer.get("criteria_results"):
        parts.append(f"критериев {len(answer['criteria_results'])}")
    if answer.get("remarks"):
        parts.append(f"замечаний {len(answer['remarks'])}")
    if details.get("blocking_findings"):
        parts.append(f"находок {len(details['blocking_findings'])}")
    opened = [issue.get("id") for issue in details.get("opened_security_issues") or []
              if isinstance(issue, dict)]
    if opened:
        parts.append("открыто проблем: " + ", ".join(f"`{_code(item)}`" for item in opened))
    if details.get("closed_security_issues"):
        parts.append(f"закрыто проблем {len(details['closed_security_issues'])}")
    if details.get("minor_remarks"):
        parts.append(f"миноров {len(details['minor_remarks'])}")
    if details.get("next_step_id"):
        parts.append(f"дальше шаг `{_code(details['next_step_id'])}`")
    return "; ".join(parts)


def _resolutions(value: Any) -> str:
    return _RESOLUTIONS.get(str(value), _text(value)) if value else "нет"


def _feedback_kind(value: Any) -> str:
    return _FEEDBACK_KINDS.get(str(value), _text(value))


def _stamp(value: Any) -> str:
    """Метка времени в UTC без микросекунд: одинаково читается в Linux и Windows."""
    if value is None:
        return ""
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return str(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _cell(value: Any) -> str:
    """Ячейка таблицы: перенос строки и разделитель не должны ломать разметку."""
    if value is None:
        return "—"
    text = str(value).replace("|", "\\|")
    return " ".join(text.split()) or "—"


def _short(sha: Any) -> str:
    text = str(sha or "")
    return f"`{text[:_SHORT_SHA]}`…" if len(text) > _SHORT_SHA else (f"`{text}`" if text else "—")


def _code(value: Any) -> str:
    """Значение для обратных кавычек; пустое — прочерк."""
    if value is None or str(value).strip() == "":
        return "—"
    return str(value).replace("`", "'").strip()


def _text(value: Any) -> str:
    if value is None:
        return "—"
    return " ".join(str(value).split()) or "—"
