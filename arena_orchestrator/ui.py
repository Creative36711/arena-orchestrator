"""Локальный браузерный просмотр проектов, миссий и истории (только чтение).

Это модуль отдельной команды ``python -m arena_orchestrator.ui``: существующая
командная строка (``cli.py``), схема базы и форматы промптов здесь не меняются.
Интерфейс не ведёт вторую машину состояний: этап, открытый шаг и следующее
действие берутся из ``Store.status()``, а история — из ``Store.history()`` и
``Store.step_history()``. Русские подписи ниже лишь переводят уже известные
значения ``stage``/``status``/роли для дисплея; переходы программа не вычисляет.

Запускается без Docker и без сторонних пакетов — только стандартная библиотека
Python. По умолчанию сервер слушает ``127.0.0.1`` (только этот компьютер).
Недоверенный текст (цели, названия, ответы агентов, тексты истории) везде
выводится экранированным (``html.escape``), адрес репозитория не становится
ссылкой, а запись в базу методами HTTP не выполняется вовсе.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

from . import __version__, process
from .database import default_db_path
from .errors import ConcurrencyError, DatabaseFileError, OrchestratorError, StateError, ValidationError
from .store import MAX_HISTORY_LIMIT, Store
from .validation import require_id

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_HISTORY_LIMIT = 50

# Только подписи для дисплея. Сами значения (`stage` и т. п.) программа показывает
# рядом как есть — источник правды всегда `Store`, а не эта таблица.
_STAGE_LABELS = {
    process.PROPOSAL: "Планирование",
    process.EXECUTOR: "Исполнение",
    process.AUDITOR: "Проверка аудитором",
    process.CLARIFICATION: "Разъяснение Reviewer",
    process.FINAL: "Итоговая приёмка",
    process.PARALLEL: "Параллельное выполнение карточек",
    process.COMPLETED: "Завершена",
    process.STOPPED: "Остановлена",
}
_ROLE_LABELS = {
    process.ROLE_REVIEWER: "Reviewer (планирование и приёмка)",
    process.ROLE_EXECUTOR: "Executor (исполнитель)",
    process.ROLE_AUDITOR: "Auditor (проверяющий)",
}
_MISSION_STATUS_LABELS = {
    "active": "Активна",
    "completed": "Завершена",
    "stopped": "Остановлена",
}
_MODE_LABELS = {
    process.SEQUENTIAL: "Последовательный",
    process.PARALLEL_MODE: "Параллельный",
}
_CARD_STATUS_LABELS = {
    "accepted": "Принята",
    "blocked": "Заблокирована зависимостью",
    "in_progress": "В работе",
    "ready": "Готова к открытию",
}
_ISSUE_STATUS_LABELS = {"open": "Открыта", "closed": "Закрыта"}
_STEP_STATUS_LABELS = {"open": "Открыт", "answered": "На него уже дан ответ", "cancelled": "Отменён"}

_KNOWN_EVENT_KEYS = {"id", "created_at", "mission_id", "event_type", "stage_from", "stage_to",
                     "details", "answer"}

_CSS = """
body { font-family: system-ui, sans-serif; margin: 2rem auto; max-width: 60rem; padding: 0 1rem; line-height: 1.45; }
header { border-bottom: 1px solid #999; margin-bottom: 1rem; }
pre { white-space: pre-wrap; word-break: break-word; background: #f4f4f4; padding: .75rem; overflow-x: auto; }
code { background: #f0f0f0; padding: 0 .25rem; }
table { border-collapse: collapse; }
th, td { border: 1px solid #bbb; padding: .35rem .6rem; text-align: left; vertical-align: top; }
.next-action { border: 1px solid #888; padding: .75rem; background: #fafafa; }
article.event { border-top: 1px solid #ccc; padding-top: .75rem; }
.error { border: 1px solid #a33; padding: .75rem; }
label { display: inline-block; margin-right: .75rem; }
"""


def esc(value: Any) -> str:
    """Экранировать любое значение для HTML — в том числе недоверенный текст."""
    return escape("" if value is None else str(value), quote=True)


def _text_or_dash(value: Any) -> str:
    return esc(value) if value not in (None, "") else "—"


def _code(value: Any) -> str:
    return f"<code>{esc(value)}</code>" if value not in (None, "") else "—"


def stage_label(stage: Any) -> str:
    if stage in (None, ""):
        return "—"
    return _STAGE_LABELS.get(str(stage), f"Этап {stage}")


def role_label(role: Any) -> str:
    if role in (None, ""):
        return "—"
    return _ROLE_LABELS.get(str(role), f"Роль {role}")


def _label(mapping: dict[str, str], value: Any, fallback_prefix: str) -> str:
    if value in (None, ""):
        return "—"
    return mapping.get(str(value), f"{fallback_prefix} {value}")


def _json_text(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, indent=2, default=str)
    except (TypeError, ValueError):  # данные Store сериализуемы; подстраховка, а не источник правды
        return str(value)


def _page(title: str, body: str) -> str:
    return ("<!doctype html>\n"
            '<html lang="ru">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f"<title>{esc(title)}</title>\n<style>{_CSS}</style>\n</head>\n<body>\n"
            "<header><h1>Оркестратор: проекты и миссии</h1>\n"
            '<nav><a href="/">Проекты и текущая миссия</a></nav>\n'
            "<p>Только просмотр: этот экран читает существующую базу через тот же код, "
            "что и командная строка, и ничего в ней не меняет.</p></header>\n"
            f"<main>\n{body}\n</main>\n"
            "<footer><p>Действия с миссией (промпт, ответ агента, пауза, остановка) "
            "выполняет существующая командная строка — см. README.</p></footer>\n"
            "</body>\n</html>\n")


def _error_page(heading: str, message: str) -> str:
    body = (f'<section class="error"><h2>{esc(heading)}</h2><p>{esc(message)}</p></section>\n'
            '<p><a href="/">Вернуться к списку проектов</a></p>')
    return _page(heading, body)


def _project_picker(projects: list[dict[str, Any]], selected_id: str | None, *,
                    action: str, show_limit: bool = False, limit: int = DEFAULT_HISTORY_LIMIT) -> str:
    if not projects:
        return ("<section><h2>Проектов пока нет</h2>"
                "<p>Создайте базу и проект существующими командами командной строки, например:</p>"
                "<pre>python -m arena_orchestrator init\n"
                'python -m arena_orchestrator project-create --id proj-example --name "Пример" '
                '--repo "https://example.invalid/fictional-widget"</pre>'
                "<p>Этот интерфейс ничего не создаёт и не меняет.</p></section>")
    options = []
    for project in projects:
        mark = " selected" if project.get("id") == selected_id else ""
        options.append(f'<option value="{esc(project.get("id"))}"{mark}>'
                       f'{esc(project.get("name"))} ({esc(project.get("id"))})</option>')
    limit_field = ""
    if show_limit:
        limit_field = (f'<label>Сколько событий показать '
                       f'<input type="number" name="limit" min="1" max="{MAX_HISTORY_LIMIT}" '
                       f'value="{esc(limit)}"></label>')
    return (f'<section><h2>Выберите проект</h2>'
            f'<form method="get" action="{esc(action)}">'
            f'<label>Проект <select name="project">{"".join(options)}</select></label>'
            f"{limit_field}"
            f'<button type="submit">Показать</button></form></section>')


def _session_label_text(label: Any) -> str:
    if isinstance(label, dict) and label.get("label"):
        return esc(label["label"])
    return _text_or_dash(label) if label else "—"


def _step_link(project_id: str, step_id: Any) -> str:
    query = urlencode({"project": project_id, "step": step_id})
    return f'<a href="/history?{esc(query)}">{esc(step_id)}</a>'


def _open_steps_html(mission: dict[str, Any], project_id: str) -> str:
    entries = mission.get("open_steps")
    if isinstance(entries, list) and entries:
        items = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            step_id = entry.get("step_id")
            link = _step_link(project_id, step_id) if step_id else "—"
            items.append(
                f"<li>Шаг {link}; этап: {esc(stage_label(entry.get('stage')))} "
                f"({_code(entry.get('stage'))}); роль: {esc(role_label(entry.get('role')))}; "
                f"карточка: {_code(entry.get('card_id'))}; попытка: {_text_or_dash(entry.get('attempt'))}; "
                f"метка сессии: {_session_label_text(entry.get('session_label'))}</li>")
        return "<ul>" + "".join(items) + "</ul>"
    step_id = mission.get("step_id")
    if step_id:
        link = _step_link(project_id, step_id)
        return (f"<p>Открыт шаг {link} "
                f"({esc(role_label(mission.get('role')))}; метка сессии: "
                f"{_session_label_text(mission.get('session_label'))}). Подробности — в истории шага.</p>")
    return "<p>Открытого шага сейчас нет.</p>"


def _status_section(status: dict[str, Any]) -> str:
    project = status.get("project") or {}
    project_id = str(project.get("id") or "")
    mission = status.get("mission")
    parts = [
        "<section>",
        f"<h2>Проект: {esc(project.get('name'))}</h2>",
        "<dl>",
        f"<dt>Id проекта</dt><dd>{_code(project.get('id'))}</dd>",
        # Адрес репозитория — текст из базы, не ссылка: схему/адрес нельзя превращать в href.
        f"<dt>Репозиторий</dt><dd>{_code(project.get('repo_url'))}</dd>",
        f"<dt>Создан</dt><dd>{_text_or_dash(project.get('created_at'))}</dd>",
        "</dl>",
        f'<p class="next-action"><strong>Следующее действие:</strong> '
        f'{esc(status.get("next_action") or "—")}</p>',
    ]
    if mission is None:
        parts.append("<p>Миссий у этого проекта ещё не было.</p>")
    else:
        parts += [
            f"<h3>Миссия {_code(mission.get('mission_id'))}</h3>",
            "<dl>",
            f"<dt>Статус миссии</dt><dd>{esc(_label(_MISSION_STATUS_LABELS, mission.get('status'), 'Статус'))} "
            f"({_code(mission.get('status'))})</dd>",
            f"<dt>Текущий этап</dt><dd>{esc(stage_label(mission.get('stage')))} "
            f"({_code(mission.get('stage'))})</dd>",
            f"<dt>Режим выполнения</dt><dd>{esc(_label(_MODE_LABELS, mission.get('execution_mode') or process.SEQUENTIAL, 'Режим'))} "
            f"({_code(mission.get('execution_mode') or process.SEQUENTIAL)})</dd>",
            f"<dt>Приостановлена</dt><dd>{'Да' if mission.get('paused') else 'Нет'}</dd>",
            f"<dt>Роль открытого шага</dt><dd>{esc(role_label(mission.get('role')))}</dd>",
            "</dl>",
            "<h4>Открытый шаг</h4>",
            _open_steps_html(mission, project_id),
        ]
        if mission.get("owner_goal"):
            parts.append(f"<h4>Цель владельца</h4><p>{esc(mission['owner_goal'])}</p>")
        if mission.get("goal"):
            parts.append(f"<h4>Цель после планирования Reviewer</h4><p>{esc(mission['goal'])}</p>")
        parts += [
            "<dl>",
            f"<dt>Базовый SHA</dt><dd>{_code(mission.get('base_sha'))}</dd>",
            f"<dt>SHA результата</dt><dd>{_code(mission.get('result_sha'))}</dd>",
            "</dl>",
        ]
        if mission.get("stop_reason"):
            parts.append(f"<p><strong>Причина остановки:</strong> {esc(mission['stop_reason'])}</p>")
        current_card = mission.get("current_card")
        if isinstance(current_card, dict):
            parts.append(
                "<h4>Текущая карточка</h4><dl>"
                f"<dt>Карточка</dt><dd>{_code(current_card.get('id'))}</dd>"
                f"<dt>Попытка</dt><dd>{_text_or_dash(current_card.get('attempt'))}</dd>"
                f"<dt>Разъяснения</dt><dd>{_text_or_dash(current_card.get('clarifications'))}</dd></dl>")
        cards = mission.get("cards")
        if isinstance(cards, list) and cards:
            rows = []
            for card in cards:
                if not isinstance(card, dict):
                    continue
                card_status = card.get("status")
                status_text = (_label(_CARD_STATUS_LABELS, card_status, "Статус")
                               if card_status else "—")
                rows.append(
                    f"<tr><td>{_code(card.get('id'))}</td><td>{esc(card.get('title') or '—')}</td>"
                    f"<td>{'Да' if card.get('accepted') else 'Нет'}</td>"
                    f"<td>{_code(card.get('accepted_sha') or card.get('base_sha'))}</td>"
                    f"<td>{esc(status_text)}</td></tr>")
            if rows:
                parts.append("<h4>Карточки миссии</h4><table>"
                             "<thead><tr><th>Id</th><th>Название</th><th>Принята</th>"
                             "<th>SHA</th><th>Состояние цепочки</th></tr></thead>"
                             f"<tbody>{''.join(rows)}</tbody></table>")
    issues = status.get("security_issues")
    if isinstance(issues, list) and issues:
        items = []
        for issue in issues:
            if not isinstance(issue, dict):
                continue
            items.append(
                f"<li>{_code(issue.get('id'))}: "
                f"{esc(_label(_ISSUE_STATUS_LABELS, issue.get('status'), 'Статус'))} "
                f"({_code(issue.get('status'))}) — {esc(issue.get('description') or '—')}</li>")
        if items:
            parts.append("<h4>Критичные проблемы проекта</h4><ul>" + "".join(items) + "</ul>")
    query = urlencode({"project": project_id})
    parts.append(f'<p><a href="/history?{esc(query)}">Показать историю этого проекта</a></p>')
    parts.append("</section>")
    return "\n".join(parts)


def _step_candidates(event: dict[str, Any]) -> list[str]:
    found: list[str] = []

    def add(value: Any) -> None:
        if isinstance(value, str) and value and value not in found:
            try:
                found.append(require_id(value, "step_id"))
            except ValidationError:
                pass  # ссылка на шаг — только для настоящего похожего на id значения

    answer = event.get("answer")
    if isinstance(answer, dict):
        add(answer.get("step_id"))
    details = event.get("details")
    if isinstance(details, dict):
        add(details.get("next_step_id"))
        add(details.get("answer_step_id"))
        nxt = details.get("next_step_ids")
        if isinstance(nxt, list):
            for item in nxt:
                add(item)
    return found


def _event_article(event: dict[str, Any], project_id: str) -> str:
    parts = [
        '<article class="event">',
        f"<h3>Событие {_code(event.get('id'))}: {esc(event.get('event_type') or '—')}</h3>",
        "<dl>",
        f"<dt>Когда</dt><dd>{_text_or_dash(event.get('created_at'))}</dd>",
        f"<dt>Миссия</dt><dd>{_code(event.get('mission_id'))}</dd>",
        f"<dt>Этап</dt><dd>{esc(stage_label(event.get('stage_from')))} → "
        f"{esc(stage_label(event.get('stage_to')))} "
        f"({_code(event.get('stage_from'))} → {_code(event.get('stage_to'))})</dd>",
        "</dl>",
    ]
    if event.get("details") is not None:
        parts.append(f"<h4>Детали события</h4><pre>{esc(_json_text(event['details']))}</pre>")
    if event.get("answer") is not None:
        parts.append("<details><summary>Принятый ответ агента</summary>"
                     f"<pre>{esc(_json_text(event['answer']))}</pre></details>")
    extras = {key: value for key, value in event.items() if key not in _KNOWN_EVENT_KEYS}
    if extras:
        parts.append("<details><summary>Остальная запись события</summary>"
                     f"<pre>{esc(_json_text(extras))}</pre></details>")
    candidates = _step_candidates(event)
    if candidates:
        links = "; ".join(_step_link(project_id, step_id) for step_id in candidates)
        parts.append(f"<p>Подробности шага: {links}</p>")
    parts.append("</article>")
    return "\n".join(parts)


def _events_html(events: Any, project_id: str) -> str:
    if not isinstance(events, list) or not events:
        return "<p>Событий пока нет.</p>"
    return "\n".join(_event_article(event, project_id) for event in events if isinstance(event, dict))


def _step_section(record: dict[str, Any], project_id: str) -> str:
    parts = [
        "<section>",
        f"<h2>Шаг {_code(record.get('step_id'))}</h2>",
        "<dl>",
        f"<dt>Миссия</dt><dd>{_code(record.get('mission_id'))}</dd>",
        f"<dt>Этап</dt><dd>{esc(stage_label(record.get('stage')))} ({_code(record.get('stage'))})</dd>",
        f"<dt>Роль</dt><dd>{esc(role_label(record.get('role')))}</dd>",
        f"<dt>Статус шага</dt><dd>{esc(_label(_STEP_STATUS_LABELS, record.get('status'), 'Статус'))} "
        f"({_code(record.get('status'))})</dd>",
        f"<dt>Карточка</dt><dd>{_code(record.get('card_id'))}</dd>",
        f"<dt>Попытка</dt><dd>{_text_or_dash(record.get('attempt'))}</dd>",
        f"<dt>Метка сессии</dt><dd>{_session_label_text(record.get('session_label'))}</dd>",
        f"<dt>Создан</dt><dd>{_text_or_dash(record.get('created_at'))}</dd>",
        f"<dt>Закрыт</dt><dd>{_text_or_dash(record.get('closed_at'))}</dd>",
        "</dl>",
    ]
    if record.get("owner_goal"):
        parts.append(f"<h4>Цель владельца</h4><p>{esc(record['owner_goal'])}</p>")
    if record.get("goal"):
        parts.append(f"<h4>Цель после планирования Reviewer</h4><p>{esc(record['goal'])}</p>")
    if record.get("card") is not None:
        parts.append(f"<h4>Карточка шага</h4><pre>{esc(_json_text(record['card']))}</pre>")
    parts.append("<h4>События этого шага</h4>")
    parts.append(_events_html(record.get("events"), project_id))
    query = urlencode({"project": project_id})
    parts.append(f'<p><a href="/history?{esc(query)}">Вся история проекта</a></p>')
    parts.append("</section>")
    return "\n".join(parts)


class _UIServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, server_address: tuple[str, int], store: Store) -> None:
        self.ui_store = store
        super().__init__(server_address, _UIHandler)


class _UIHandler(BaseHTTPRequestHandler):
    server_version = f"ArenaOrchestratorUI/{__version__}"
    sys_version = ""

    # --- ответы ---------------------------------------------------------------

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - имя параметра задано базовым классом
        pass  # тихий журнал доступа: в терминале владельца и так видны старт/остановка

    def _send(self, status: int, page: str, *, head_only: bool = False,
              extra_headers: dict[str, str] | None = None) -> None:
        data = page.encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'self'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for name, value in (extra_headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            if not head_only:
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass  # браузер закрыл вкладку раньше ответа; базу это не затрагивает

    def _refuse_write(self) -> None:
        page = _error_page(
            "Только просмотр",
            "Этот интерфейс только читает базу и не принимает команды. "
            "Промпт, ответ агента, паузу, возобновление и остановку выполняйте "
            "существующей командной строкой (prompt, apply, pause, resume, stop).")
        self._send(405, page, extra_headers={"Allow": "GET, HEAD"})

    do_POST = _refuse_write
    do_PUT = _refuse_write
    do_PATCH = _refuse_write
    do_DELETE = _refuse_write
    do_OPTIONS = _refuse_write

    # --- чтение ---------------------------------------------------------------

    def do_GET(self) -> None:
        self._handle(head_only=False)

    def do_HEAD(self) -> None:
        self._handle(head_only=True)

    def _handle(self, *, head_only: bool) -> None:
        try:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            query = parse_qs(parsed.query, keep_blank_values=True)
            store: Store = self.server.ui_store  # type: ignore[attr-defined]
            if path == "/":
                page = self._home_page(store, query)
            elif path == "/history":
                page = self._history_page(store, query)
            else:
                page = _error_page("Страница не найдена",
                                   "Такой страницы у этого интерфейса нет. Доступны главная страница "
                                   "проектов (/) и история проекта (/history).")
                self._send(404, page, head_only=head_only)
                return
            self._send(200, page, head_only=head_only)
        except ConcurrencyError as exc:
            self._send(503, _error_page("База сейчас занята", f"{exc} Обновите страницу чуть позже."),
                       head_only=head_only)
        except DatabaseFileError as exc:
            # Сообщение базы уже по-русски и подсказывает init/migrate; стектрейс в браузер не нужен.
            self._send(500, _error_page("Не удалось открыть базу", str(exc)), head_only=head_only)
        except StateError as exc:
            self._send(409, _error_page("Операция сейчас недоступна", str(exc)), head_only=head_only)
        except ValidationError as exc:
            self._send(400, _error_page("Проверьте запрос", str(exc)), head_only=head_only)
        except OrchestratorError as exc:
            self._send(400, _error_page("Не удалось выполнить запрос", str(exc)), head_only=head_only)
        except Exception:  # браузеру — понятный отказ без деталей; подробности остаются в журнале процесса
            import traceback
            traceback.print_exc()
            self._send(500, _error_page(
                "Не показать страницу",
                "Произошла непредвиденная ошибка при чтении базы. База этим интерфейсом не изменяется. "
                "Обновите страницу; если ошибка повторяется, проверьте состояние существующими командами "
                "status и project-list."), head_only=head_only)

    def _home_page(self, store: Store, query: dict[str, list[str]]) -> str:
        projects = store.list_projects()
        wanted = _first(query, "project")
        selected_id: str | None = None
        if wanted:
            selected_id = require_id(wanted, "id проекта")
        elif projects:
            chosen = store.get_selected_project_id()
            if chosen is not None and any(project.get("id") == chosen for project in projects):
                selected_id = chosen
        body = [_project_picker(projects, selected_id, action="/")]
        if selected_id is not None:
            body.append(_status_section(store.status(selected_id)))
        elif projects:
            body.append("<section><p>Выберите проект выше, чтобы увидеть его миссию, "
                        "текущий этап, открытый шаг и следующее действие.</p></section>")
        return _page("Проекты и миссия — Оркестратор", "\n".join(body))

    def _history_page(self, store: Store, query: dict[str, list[str]]) -> str:
        projects = store.list_projects()
        wanted = _first(query, "project")
        if not wanted:
            raise ValidationError("Укажите проект: выберите его на главной странице или в форме ниже.")
        project_id = require_id(wanted, "id проекта")
        limit = _parse_limit(_first(query, "limit"))
        step_id_raw = _first(query, "step")
        body = [_project_picker(projects, project_id, action="/history", show_limit=True, limit=limit)]
        status_query = urlencode({"project": project_id})
        body.append(f'<p><a href="/?{esc(status_query)}">Текущая миссия проекта</a></p>')
        if step_id_raw:
            step_id = require_id(step_id_raw, "id шага")
            body.append(_step_section(store.step_history(project_id, step_id), project_id))
        else:
            body.append("<section><h2>История проекта</h2>"
                        "<p>Новые события сверху. Тексты ответов и целей показаны как есть "
                        "(экранированы в HTML) и не меняют роль и правила программы.</p>"
                        + _events_html(store.history(project_id, limit), project_id)
                        + "</section>")
        return _page("История проекта — Оркестратор", "\n".join(body))


def _first(query: dict[str, list[str]], name: str) -> str | None:
    values = query.get(name)
    return values[0] if values else None


def _parse_limit(raw: str | None) -> int:
    if raw is None or raw == "":
        return DEFAULT_HISTORY_LIMIT
    try:
        return int(raw.strip(), 10)
    except ValueError:
        raise ValidationError(
            f"limit: ожидается целое число от 1 до {MAX_HISTORY_LIMIT}, например 50") from None


def build_server(db_path: str | Path, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    """Сервер только для чтения. ``Store`` базу сам не создаёт — нужны существующие ``init``/``migrate``."""
    return _UIServer((host, port), Store(db_path))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m arena_orchestrator.ui",
        description="Локальный просмотр проектов, миссий и истории из существующей базы. "
                    "Только чтение: команды prompt/apply/pause/resume/stop остаются в CLI. "
                    "Docker и сторонние пакеты не нужны.",
    )
    parser.add_argument("--db", metavar="ФАЙЛ",
                        help="файл базы; по умолчанию переменная ORCHESTRATOR_DB, иначе "
                             f"{default_db_path()}".replace("%", "%%"))
    parser.add_argument("--host", default=DEFAULT_HOST, metavar="АДРЕС",
                        help=f"адрес прослушивания; по умолчанию {DEFAULT_HOST} (только этот компьютер). "
                             "0.0.0.0 стоит задавать, только если нужен доступ по сети осознанно")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, metavar="НОМЕР",
                        help=f"порт; по умолчанию {DEFAULT_PORT}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.db is not None and not args.db.strip():
        build_parser().error("--db: укажите файл базы или опустите параметр, чтобы использовать базу по умолчанию.")
    if not str(args.host).strip():
        build_parser().error("--host: укажите адрес, например 127.0.0.1.")
    if not 0 <= args.port <= 65535:
        build_parser().error("--port: ожидается целое число от 0 до 65535.")
    db_path = default_db_path() if args.db is None else Path(os.path.expanduser(args.db))
    server = build_server(db_path, host=args.host, port=args.port)
    shown_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    actual_port = server.server_address[1]
    print(f"Интерфейс открыт: http://{shown_host}:{actual_port}/ "
          f"(база: {db_path}; только просмотр, остановить — Ctrl+C)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено владельцем. Состояние базы не изменено.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
