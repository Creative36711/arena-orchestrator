"""Локальный браузерный интерфейс проектов, миссий, истории и действий миссии.

Это модуль отдельной команды ``python -m arena_orchestrator.ui``: существующая
командная строка (``cli.py``), схема базы и форматы промптов здесь не меняются.
Интерфейс не ведёт вторую машину состояний: этап, открытый шаг и следующее
действие берутся из ``Store.status()``, история — из ``Store.history()`` и
``Store.step_history()``, промпт — из ``Store.next_prompt()``, а пауза, ответ и
остановка выполняются теми же ``Store.pause/resume/stop_mission/apply_result``,
что и CLI. Русские подписи ниже лишь переводят уже известные значения
``stage``/``status``/роли для дисплея; переходы интерфейс не вычисляет.

Запускается без Docker и без сторонних пакетов — только стандартная библиотека
Python. По умолчанию сервер слушает ``127.0.0.1`` (только этот компьютер).
Недоверенный текст (цели, названия, ответы агентов, тексты истории) везде
выводится экранированным (``html.escape``), адрес репозитория не становится
ссылкой. Записывающие формы защищены случайным токеном процесса: без него
POST отклоняется, а чужая страница не может выполнить действие от имени
владельца, не прочитав предварительно форму этого интерфейса.

Ответ агента принимается только в двух видах: голый JSON-объект либо ровно
один блок fence-json без другого непустого текста вокруг. Это не ремонт
JSON: синтаксис и дальше проверяет существующий ``parse_json``/``Store``.
До явного нажатия Apply черновик никуда не сохраняется — ни в базу, ни в историю.
"""

from __future__ import annotations

import argparse
import hmac
import ipaddress
import json
import os
import socket
import secrets
import sys
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

from . import __version__, process
from .database import default_db_path
from .errors import (ConcurrencyError, DatabaseFileError, OrchestratorError, StateError,
                     UnconfirmedWriteError, ValidationError)
from .store import MAX_HISTORY_LIMIT, Store
from .validation import MAX_INPUT_BYTES, decode_text, parse_json, require_id

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_HISTORY_LIMIT = 50
# Тело формы в HTTP больше ответа: браузер percent-encode не-ASCII почти втрое.
# Сам ответ дальше всё равно ограничит существующий decode_text (MAX_INPUT_BYTES).
MAX_FORM_BYTES = 16 * 1024 * 1024
_WRITE_ROUTES = frozenset({"/answer/preview", "/answer/apply",
                           "/mission/pause", "/mission/resume", "/mission/stop"})


def is_loopback_host(host: str) -> bool:
    """Адрес принадлежит loopback этого компьютера? Только такое биндирование безопасно."""
    candidate = (host or "").strip()
    if not candidate:
        return False
    # `localhost` — условное имя, которое всегда разрешается в loopback этого компьютера.
    if candidate.lower() == "localhost":
        return True
    # Литеральный адрес: проверяем строго по адресу. Имя хоста, которое может
    # разрешаться и в сеть, здесь не принимается — проверка fail-closed.
    try:
        return ipaddress.ip_address(candidate).is_loopback
    except ValueError:
        return False


def display_host(host: str) -> str:
    """Адрес для ссылки в сообщении старта: IPv6-адрес в квадратных скобках."""
    candidate = (host or "").strip()
    try:
        if ipaddress.ip_address(candidate).version == 6:
            return f"[{candidate}]"
    except ValueError:
        pass
    return candidate


def address_family_for_host(host: str) -> int:
    """Подfamily сокета для адреса бинда: IPv6-литерал — AF_INET6, иначе IPv4.

    ``ThreadingHTTPServer`` по умолчанию прослушивает только IPv4, поэтому
    ``::1`` без этого не поднимется. Loopback-политика уже гарантирует, что
    здесь может прийти только локальный адрес, но именно этот адрес решает family.
    """
    candidate = (host or "").strip()
    try:
        return socket.AF_INET6 if ipaddress.ip_address(candidate).version == 6 else socket.AF_INET
    except ValueError:
        return socket.AF_INET


def require_loopback_host(host: str) -> str:
    """Отклонить не-loopback цель бинда до создания сокета.

    Единое правило для прямого вызова ``build_server`` и для ``--host`` команды:
    сервер по умолчанию слушает только этот компьютер, а сетевой бинд — только
    осознанный, поэтому он отклоняется без исключений и без изменения состояния.
    """
    if not is_loopback_host(host):
        shown = (host or "").strip()
        raise ValidationError(
            f"host: слушать можно только на loopback-адресе этого компьютера "
            f"(127.0.0.1, ::1, localhost); адрес {shown!r} отклонён.")
    return (host or "").strip()


def host_from_header(host_header: str) -> str:
    """Выделить адрес из заголовка Host, если вся строка — корректный authority.

    ``Host`` может быть ``127.0.0.1:8765``, ``[::1]:8765``, ``localhost:8765``
    или без порта. Всё значение должно быть корректным: после закрывающей
    скобки IPv6 допустимы только порт (``:port``), а после IPv4-имени — только
    порт. Иначе — пустая строка, которая не проходит проверку loopback (fail-closed),
    поэтому чужеродный атакуюший контент после адреса не проскакивает проверку.
    """
    value = (host_header or "").strip()
    if not value:
        return ""
    if value.startswith("["):  # IPv6 в скобках: [addr] или [addr]:port
        end_bracket = value.find("]")
        if end_bracket == -1:
            return ""  # нет закрывающей скобки — некорректный authority
        inner = value[1:end_bracket]
        rest = value[end_bracket + 1:]
        if rest == "":
            return inner
        if rest.startswith(":") and rest[1:].isdigit() and rest[1:] != "":
            return inner
        return ""  # после ']' — что угодно, кроме порта: некорректно
    try:
        ipaddress.ip_address(value)  # литерал без порта — IPv4 или IPv6
        return value
    except ValueError:
        pass
    if ":" in value:  # host:port — порт справа от последнего двоеточия
        head, _, tail = value.rpartition(":")
        if head and tail.isdigit():
            return head
    return ""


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
textarea { box-sizing: border-box; display: block; width: 100%; margin: .35rem 0 .75rem; }
form { margin: .75rem 0; }
section { margin-bottom: 1.5rem; }
"""

# Статический скрипт копирования: промпт в него не подставляется, кнопка берёт
# значение textarea из DOM. Ручное выделение остаётся запасным путём без JS.
_COPY_SCRIPT = """<script>
(function () {
  var button = document.getElementById('copy-prompt');
  var area = document.getElementById('prompt-text');
  var status = document.getElementById('copy-status');
  if (!button || !area) { return; }
  function done(ok) {
    if (!status) { return; }
    status.textContent = ok
      ? 'Промпт скопирован. Вставьте его в сессию нужного агента.'
      : 'Автоматически скопировать не удалось. Выделите текст промпта и скопируйте вручную (Ctrl/Cmd+A, Ctrl/Cmd+C).';
  }
  button.addEventListener('click', function () {
    function fallback() {
      area.focus();
      area.select();
      try { done(document.execCommand('copy')); } catch (e) { done(false); }
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(area.value).then(function () { done(true); }, fallback);
    } else {
      fallback();
    }
  });
})();
</script>"""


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


_FENCE_GUIDANCE = ("Ответ должен быть голым JSON-объектом либо ровно одним блоком "
                   "```json ... ``` без другого непустого текста вокруг. "
                   "Текст перед блоком, после него, второй блок и другой язык fence не принимаются; "
                   "JSON при этом не чинится — пришлите ответ агента как есть ещё раз.")


def extract_json_text(raw: str) -> str:
    """Выделить JSON из сырого черновика: голый объект или один fence-блок, ничего больше.

    Граница намеренно узкая (предложение Reviewer для этой карточки): проза вокруг
    блока, два блока, fence не того языка и пустой блок отклоняются. Внутри голого
    JSON-объекта тройные обратные кавычки в строковых значениях допустимы: такой текст
    начинается с ``{`` и здесь не разбирается по строкам.
    """
    try:
        encoded = raw.encode("utf-8")
    except (UnicodeEncodeError, AttributeError) as exc:
        raise ValidationError("ответ: текст содержит символы, которые нельзя записать в UTF-8.") from exc
    text = decode_text(encoded, "ответ").strip()  # тот же предел 1 МиБ, пустота и нули, что у CLI
    if text.startswith("{"):
        return text
    if not text.startswith("```"):
        raise ValidationError(_FENCE_GUIDANCE)
    lines = text.splitlines()
    if len(lines) < 3 or lines[-1].strip() != "```":
        raise ValidationError(_FENCE_GUIDANCE)
    opening = lines[0].strip()
    if opening.lower() not in ("```", "```json"):
        raise ValidationError(_FENCE_GUIDANCE)
    interior = lines[1:-1]
    if any(line.strip().startswith("```") for line in interior):
        raise ValidationError(_FENCE_GUIDANCE)
    candidate = "\n".join(interior).strip()
    if not candidate:
        raise ValidationError("ответ: внутри блока ```json ... ``` пусто. " + _FENCE_GUIDANCE)
    return candidate


def _parse_answer(raw: str) -> tuple[Any, str]:
    """Сырой черновик -> (разобранный JSON существующим parse_json, нормализованный текст)."""
    parsed = parse_json(extract_json_text(raw))  # дубли ключей и синтаксис чинить не пытаемся
    return parsed, _json_text(parsed)


def normalize_answer_text(raw: str) -> str:
    """Нормализованный JSON-черновик для показа до Apply: безумие формата не исправляется."""
    return _parse_answer(raw)[1]


def _check_expected_step(payload: Any, expected_step: str | None) -> None:
    if expected_step is None or not isinstance(payload, dict):
        return
    actual = payload.get("step_id")
    if actual != expected_step:
        shown = str(actual)[:200]
        raise ValidationError(
            f"step_id из ответа ({shown}) не совпадает с ожидаемым шагом {expected_step}. "
            "Ответ не применён: вставьте ответ именно на шаг, чей промпт вы выдавали.")


def _page(title: str, body: str, *, script: str = "") -> str:
    return ("<!doctype html>\n"
            '<html lang="ru">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f"<title>{esc(title)}</title>\n<style>{_CSS}</style>\n</head>\n<body>\n"
            "<header><h1>Оркестратор: проекты и миссии</h1>\n"
            '<nav><a href="/">Проекты и текущая миссия</a></nav>\n'
            "<p>Этот экран работает с той же базой и теми же операциями Store, что и командная строка: "
            "смотрит состояние, выдаёт промпт открытого шага и — только после явного нажатия кнопки — "
            "применяет ответ, ставит паузу или останавливает миссию.</p></header>\n"
            f"<main>\n{body}\n</main>\n"
            "<footer><p>Автоматической доставки агентам нет: промпт вы по-прежнему копируете в сессию Arena "
            "вручную, а ответ агента вставляете сюда. Регистрация чатов и автоматический сбор ответов "
            "остаются ручными шагами владельца — см. README, «Что остаётся вручную».</p></footer>\n"
            f"{script}\n</body>\n</html>\n")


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


def _token_field(token: str) -> str:
    return f'<input type="hidden" name="ui_token" value="{esc(token)}">'


def _project_field(project_id: str) -> str:
    return f'<input type="hidden" name="project" value="{esc(project_id)}">'


def _prompt_link(project_id: str, step_id: Any = None) -> str:
    params: dict[str, Any] = {"project": project_id}
    if step_id:
        params["step"] = step_id
    return f'<a href="/prompt?{esc(urlencode(params))}">Промпт шага</a>'


def _answer_link(project_id: str, step_id: Any = None) -> str:
    params: dict[str, Any] = {"project": project_id}
    if step_id:
        params["step"] = step_id
    return f'<a href="/answer?{esc(urlencode(params))}">Отправить ответ</a>'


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
                f"метка сессии: {_session_label_text(entry.get('session_label'))}; "
                f"{_prompt_link(project_id, step_id)} · {_answer_link(project_id, step_id)}</li>")
        return "<ul>" + "".join(items) + "</ul>"
    step_id = mission.get("step_id")
    if step_id:
        link = _step_link(project_id, step_id)
        return (f"<p>Открыт шаг {link} "
                f"({esc(role_label(mission.get('role')))}; метка сессии: "
                f"{_session_label_text(mission.get('session_label'))}). "
                f"{_prompt_link(project_id, step_id)} · {_answer_link(project_id, step_id)} · "
                "Подробности — в истории шага.</p>")
    return "<p>Открытого шага сейчас нет.</p>"


def _mission_actions_html(mission: dict[str, Any], project_id: str, token: str) -> str:
    """Кнопки pause/resume/stop: только для активной миссии, семантика целиком в Store."""
    if mission.get("status") != "active":
        return ""
    parts = ["<h4>Действия с миссией</h4>"]
    if mission.get("paused"):
        parts.append(
            "<p>Миссия приостановлена: промпт и применение ответа сейчас недоступны. "
            "Шаг при этом не меняется — после продолжения подойдёт тот же открытый шаг и тот же ответ.</p>")
        parts.append(
            f'<form method="post" action="/mission/resume">{_token_field(token)}{_project_field(project_id)}'
            '<button type="submit">Продолжить миссию (resume)</button></form>')
    else:
        parts.append(
            f'<form method="post" action="/mission/pause">{_token_field(token)}{_project_field(project_id)}'
            '<button type="submit">Приостановить миссию (pause)</button></form>')
    parts.append(
        "<p>Остановка отменяет открытые шаги и завершает эту миссию окончательно; история сохраняется, "
        "продолжить остановленную миссию нельзя — новую начинает существующая команда new-mission.</p>"
        f'<form method="post" action="/mission/stop">{_token_field(token)}{_project_field(project_id)}'
        '<label>Причина остановки <input type="text" name="reason" required maxlength="10000"></label>'
        '<label><input type="checkbox" name="confirm" required> Понимаю последствия остановки</label>'
        '<button type="submit">Остановить миссию (stop)</button></form>')
    return "\n".join(parts)


def _status_section(status: dict[str, Any], token: str = "") -> str:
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
            _mission_actions_html(mission, project_id, token),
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


def _answer_form_html(project_id: str, expected_step: str | None, token: str, draft: str = "") -> str:
    expected_field = ""
    expected_note = ""
    if expected_step:
        expected_field = f'<input type="hidden" name="expected_step" value="{esc(expected_step)}">'
        expected_note = f"<p>Ожидается ответ на шаг {_code(expected_step)}. Store всё равно проверит его сам.</p>"
    return ("<section><h2>Ответ агента</h2>"
            "<p>Вставьте ровно один ответ: либо голый JSON-объект, либо блок ```json ... ``` "
            "без другого текста вокруг. Кнопка проверки ничего не применяет и никуда не сохраняет: "
            "сначала страница покажет сырой и нормализованный черновик, применить его можно только "
            "отдельной кнопкой Apply после просмотра.</p>"
            f"{expected_note}"
            '<form method="post" action="/answer/preview">'
            f"{_token_field(token)}{_project_field(project_id)}{expected_field}"
            '<label>Ответ агента (JSON) '
            f'<textarea name="answer" rows="18" required>{esc(draft)}</textarea></label>'
            '<button type="submit">Проверить черновик (не применять)</button></form></section>')


def _envelope_summary(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    rows = []
    for name in ("type", "project_id", "mission_id", "step_id", "card_id", "attempt"):
        if payload.get(name) not in (None, ""):
            rows.append(f"<dt>{esc(name)}</dt><dd>{_code(payload.get(name))}</dd>")
    if not rows:
        return ""
    return ("<h4>Из вставленного JSON (ещё не проверено Store)</h4><dl>"
            + "".join(rows) + "</dl>")


def _answer_preview_page(*, project_id: str, expected_step: str | None, token: str, raw: str,
                         normalized: str | None = None, payload: Any = None,
                         error: str | None = None) -> str:
    parts = ["<section><h2>Черновик ответа: проверка перед Apply</h2>"]
    if error:
        parts.append(f'<p class="error"><strong>Черновик не готов к Apply:</strong> {esc(error)}</p>')
    else:
        parts.append("<p>JSON синтаксически разобран. Остальную проверку (шаг открыт ли, тип ответа, "
                     "карточка, попытка, пауза и все правила перехода) выполнит Store только после Apply.</p>")
    parts.append("<h4>Сырой черновик — как вставлено</h4>"
                 f"<pre>{esc(raw)}</pre>"
                 "<p>Сырой текст хранится только на этой странице и в форме вашего браузера до применения. "
                 "В базу и в историю он не попадает и там не восстанавливается.</p>")
    if normalized is not None:
        parts.append("<h4>Нормализованный черновик — это будет отправлено в Store после Apply</h4>"
                     f"<pre>{esc(normalized)}</pre>")
        parts.append(_envelope_summary(payload))
        if not error:
            expected_field = ""
            if expected_step:
                expected_field = f'<input type="hidden" name="expected_step" value="{esc(expected_step)}">'
            parts.append(
                "<p>Если после Apply программа примет ответ, в историю попадёт именно нормализованный JSON "
                "(объект ответа), а не fence-обёртка сырого текста.</p>"
                '<form method="post" action="/answer/apply">'
                f"{_token_field(token)}{_project_field(project_id)}{expected_field}"
                f'<textarea name="answer" hidden>{esc(normalized)}</textarea>'
                '<button type="submit">Применить ответ (Apply)</button></form>')
    parts.append(_answer_form_html(project_id, expected_step, token, draft=raw))
    parts.append("</section>")
    return _page("Черновик ответа — Оркестратор", "\n".join(parts))


def _result_page(*, title: str, heading: str, message: str, status: dict[str, Any], token: str,
                 extra_html: str = "") -> str:
    body = (f"<section><h2>{esc(heading)}</h2><p>{esc(message)}</p>{extra_html}</section>\n"
            + _status_section(status, token))
    return _page(title, body)


class _UIServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, server_address: tuple[str, int], store: Store) -> None:
        # IPv6-адрес (например ::1) требует family AF_INET6: базовый класс прослушивает
        # только IPv4 и упал бы с gaierror на bind.
        self.address_family = address_family_for_host(server_address[0])
        self.ui_store = store
        # Токен живёт только в памяти этого процесса и в формах, которые он отдаёт.
        # В адрес страницы и в журнал он не попадает; после перезапуска старые формы честно откажут.
        self.ui_token = secrets.token_urlsafe(32)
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
                             "default-src 'none'; style-src 'unsafe-inline'; "
                             "script-src 'unsafe-inline'; base-uri 'none'; form-action 'self'; "
                             "frame-ancestors 'none'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for name, value in (extra_headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            if not head_only:
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass  # браузер закрыл вкладку раньше ответа; базу это не затрагивает

    @staticmethod
    def _error_response(exc: Exception) -> tuple[int, str]:
        """Существующие русские отказы Store — без второй интерпретации и без трейсбека браузеру."""
        if isinstance(exc, ConcurrencyError):
            return 503, _error_page(
                "База сейчас занята",
                f"{exc} Это состояние не изменено. Не повторяйте действие вслепую: откройте статус проекта, "
                "убедитесь, что состояние прежнее, и только потом повторите один раз осознанно.")
        if isinstance(exc, UnconfirmedWriteError):
            return 500, _error_page(
                "Результат неизвестен",
                f"{exc} Не повторяйте действие вслепую: откройте статус проекта и историю, сверьте, "
                "изменилось ли состояние, и только потом решайте, что делать дальше.")
        if isinstance(exc, DatabaseFileError):
            return 500, _error_page("Не удалось открыть базу", str(exc))
        if isinstance(exc, StateError):
            return 409, _error_page("Операция сейчас недоступна", str(exc))
        if isinstance(exc, ValidationError):
            return 400, _error_page("Проверьте запрос", str(exc))
        if isinstance(exc, OrchestratorError):
            return 400, _error_page("Не удалось выполнить запрос", str(exc))
        return 500, _error_page(
            "Не показать страницу",
            "Произошла непредвиденная ошибка. Если действие могло изменить базу, результат неизвестен: "
            "не повторяйте его вслепую, сначала проверьте статус и историю проекта. "
            "Подробности — в терминале запущенного интерфейса.")

    def _send_error(self, exc: Exception, *, head_only: bool = False) -> None:
        status, page = self._error_response(exc)
        self._send(status, page, head_only=head_only,
                   extra_headers={"Allow": "GET, HEAD, POST"} if status == 405 else None)

    def _refuse_write(self) -> None:
        page = _error_page(
            "Такой команды у интерфейса нет",
            "Интерфейс выполняет только свои формы: проверку и применение ответа агента, "
            "паузу, продолжение и остановку миссии. Остальные действия по-прежнему выполняет "
            "существующая командная строка (prompt, apply, pause, resume, stop).")
        self._send(405, page, extra_headers={"Allow": "GET, HEAD, POST"})

    def _refuse_bad_host(self, *, head_only: bool = False) -> bool:
        """Единая проверка заголовка Host для GET, HEAD и POST до маршрута и данных.

        Допускается ровно один заголовок Host, и его значение должно быть loopback
        нием этого компьютера. Иначе страница могла быть встроена чужой страницей
        (rebinding) или подменена — тогда данные проекта ушли не этому серверу.
        Повторяющиеся или отсутствующие Host-заголовки отклоняются без разбора,
        даже если первый из них выглядит локально. Отказ идёт до чтения маршрута,
        формы и базы. Возвращает True, если запрос отклонён.
        """
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1:
            self._send(400, _error_page(
                "Неоднозначный Host-заголовок",
                "Запрос должен содержать ровно один заголовок Host, и он должен быть "
                "loopback-адресом этого компьютера (127.0.0.1, ::1, localhost). "
                "Маршрут не читался и база не менялась."),
                head_only=head_only)
            return True
        host = hosts[0]
        if not is_loopback_host(host_from_header(host)):
            self._send(400, _error_page(
                "Не тот Host-заголовок",
                f"Интерфейс отвечает только на loopback-Host этого компьютера "
                f"(127.0.0.1, ::1, localhost). Заголовок Host {host!r} отклонён: "
                "маршрут не читался и база не менялась."),
                head_only=head_only)
            return True
        return False

    def do_POST(self) -> None:
        if self._refuse_bad_host():
            return
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path not in _WRITE_ROUTES:
            self._refuse_write()
            return
        try:
            form = self._read_form()
            if not self._token_ok(form):
                self._send(403, _error_page(
                    "Форма устарела или запрос не из этого интерфейса",
                    "Записывающее действие отклонено и ничего не изменено: на странице не было верного "
                    "токена этого запуска интерфейса. Не повторяйте действие вслепую — откройте нужную "
                    "страницу проекта заново и нажмите кнопку там."))
                return
            handler = {"/answer/preview": self._answer_preview,
                       "/answer/apply": self._answer_apply,
                       "/mission/pause": self._mission_pause,
                       "/mission/resume": self._mission_resume,
                       "/mission/stop": self._mission_stop}[path]
            status, page = handler(form)
        except Exception as exc:  # noqa: BLE001 - единый русский отказ ниже; трейсбек уходит только в журнал процесса
            if not isinstance(exc, OrchestratorError):
                import traceback
                traceback.print_exc()
            self._send_error(exc)
            return
        self._send(status, page)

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
        if self._refuse_bad_host(head_only=head_only):
            return
        try:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            query = parse_qs(parsed.query, keep_blank_values=True)
            store: Store = self.server.ui_store  # type: ignore[attr-defined]
            if path == "/":
                page = self._home_page(store, query)
            elif path == "/history":
                page = self._history_page(store, query)
            elif path == "/prompt":
                page = self._prompt_page(store, query)
            elif path == "/answer":
                page = self._answer_page(store, query)
            else:
                page = _error_page("Страница не найдена",
                                   "Такой страницы у этого интерфейса нет. Доступны главная страница "
                                   "проектов (/), история проекта (/history), промпт (/prompt) "
                                   "и отправка ответа (/answer).")
                self._send(404, page, head_only=head_only)
                return
            self._send(200, page, head_only=head_only)
        except Exception as exc:  # noqa: BLE001 - русский отказ в _error_response, детали только в журнал процесса
            if not isinstance(exc, OrchestratorError):
                import traceback
                traceback.print_exc()
            self._send_error(exc, head_only=head_only)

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
            body.append(_status_section(store.status(selected_id), self.server.ui_token))  # type: ignore[attr-defined]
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

    # --- промпт и форма ответа (GET) ------------------------------------------

    def _ui_token(self) -> str:
        return str(self.server.ui_token)  # type: ignore[attr-defined]

    def _prompt_page(self, store: Store, query: dict[str, list[str]]) -> str:
        wanted = _first(query, "project")
        if not wanted:
            raise ValidationError("Укажите проект: выберите его на главной странице или в форме ниже.")
        project_id = require_id(wanted, "id проекта")
        step_raw, card_raw = _first(query, "step"), _first(query, "card")
        if step_raw and card_raw:
            raise ValidationError("Укажите только шаг или только карточку, а не оба сразу.")
        step_id = require_id(step_raw, "id шага") if step_raw else None
        card_id = require_id(card_raw, "id карточки") if card_raw else None
        prompt = store.next_prompt(project_id, step_id=step_id, card_id=card_id)
        status_query = urlencode({"project": project_id})
        answer_params: dict[str, Any] = {"project": project_id}
        if step_id:
            answer_params["step"] = step_id
        body = [
            "<section><h2>Промпт открытого шага</h2>",
            "<p>Промпт выдаёт существующий Store.next_prompt: для указанного шага/карточки, "
            "а без них — для единственного открытого шага. Если открытых шагов несколько, "
            "страница проекта даст ссылку на промпт каждого по его step_id.</p>",
            "<dl>",
            f"<dt>Проект</dt><dd>{_code(project_id)}</dd>",
            f"<dt>Шаг</dt><dd>{_code(step_id) if step_id else 'текущий единственный открытый шаг'}</dd>",
            f"<dt>Карточка</dt><dd>{_code(card_id) if card_id else '—'}</dd>",
            "</dl>",
            '<label>Промпт для агента '
            f'<textarea id="prompt-text" readonly rows="22">{esc(prompt)}</textarea></label>',
            '<p><button type="button" id="copy-prompt">Скопировать промпт</button></p>',
            '<p id="copy-status" role="status"></p>',
            "<p>Если кнопка не сработала, выделите текст выше и скопируйте вручную. "
            "Сессию Arena для агента по-прежнему создаёт владелец вручную и вставляет промпт туда сам.</p>",
            f'<p><a href="/answer?{esc(urlencode(answer_params))}">Перейти к отправке ответа на этот шаг</a> · '
            f'<a href="/?{esc(status_query)}">Статус проекта</a></p>',
            "</section>",
        ]
        return _page("Промпт шага — Оркестратор", "\n".join(body), script=_COPY_SCRIPT)

    def _answer_page(self, store: Store, query: dict[str, list[str]]) -> str:
        wanted = _first(query, "project")
        if not wanted:
            projects = store.list_projects()
            body = [_project_picker(projects, None, action="/answer"),
                    "<section><p>Сначала выберите проект. После этого можно будет вставить ответ агента "
                    "и проверить черновик перед Apply.</p></section>"]
            return _page("Ответ агента — Оркестратор", "\n".join(body))
        project_id = require_id(wanted, "id проекта")
        step_raw = _first(query, "step")
        step_id = require_id(step_raw, "id шага") if step_raw else None
        status_query = urlencode({"project": project_id})
        body = [_answer_form_html(project_id, step_id, self._ui_token()),
                f'<p><a href="/?{esc(status_query)}">Вернуться к статусу проекта, ничего не применяя</a></p>']
        return _page("Ответ агента — Оркестратор", "\n".join(body))

    # --- POST: чтение формы, токен, применение --------------------------------

    def _read_form(self) -> dict[str, str]:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise ValidationError("Нет тела формы. Отправьте ответ обычной формой со страницы интерфейса.")
        try:
            length = int(raw_length)
        except ValueError:
            raise ValidationError("Размер формы указан неверно. Обновите страницу и попробуйте ещё раз.") from None
        if length < 0 or length > MAX_FORM_BYTES:
            raise ValidationError(
                f"Форма слишком большая ({length} байт). Ответ агента сам по себе не должен превышать "
                f"{MAX_INPUT_BYTES} байт в UTF-8; сократите или разбейте его по правилам существующих ответов.")
        body = self.rfile.read(length) if length else b""
        if len(body) < length:
            raise ValidationError("Форма оборвалась при передаче. Обновите страницу и вставьте ответ ещё раз.")
        try:
            text = body.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ValidationError("Форма пришла не в UTF-8. Обновите страницу и вставьте ответ ещё раз.") from None
        parsed = parse_qs(text, keep_blank_values=True)
        return {name: values[0] for name, values in parsed.items() if values}

    def _token_ok(self, form: dict[str, str]) -> bool:
        return hmac.compare_digest(form.get("ui_token", ""), self._ui_token())

    def _answer_submission(self, form: dict[str, str]) -> tuple[str, str | None, str, Any, str]:
        project_id = _form_project(form)
        expected_step = _form_expected(form)
        raw = form.get("answer") or ""
        if not raw.strip():
            raise ValidationError("Вставьте ответ агента в поле ответа — сейчас там пусто.")
        payload, normalized = _parse_answer(raw)
        if not isinstance(payload, dict):
            raise ValidationError(
                "Ответ должен быть JSON-объектом с полями type, project_id, mission_id и step_id.")
        _check_expected_step(payload, expected_step)
        return project_id, expected_step, raw, payload, normalized

    def _answer_preview(self, form: dict[str, str]) -> tuple[int, str]:
        project_id = _form_project(form)
        expected_step = _form_expected(form)
        raw = form.get("answer") or ""
        try:
            _pid, _expected, _raw, payload, normalized = self._answer_submission(form)
        except ValidationError as exc:
            return 400, _answer_preview_page(project_id=project_id, expected_step=expected_step,
                                             token=self._ui_token(), raw=raw, error=str(exc))
        return 200, _answer_preview_page(project_id=project_id, expected_step=expected_step,
                                         token=self._ui_token(), raw=raw,
                                         normalized=normalized, payload=payload)

    def _answer_apply(self, form: dict[str, str]) -> tuple[int, str]:
        project_id = _form_project(form)
        expected_step = _form_expected(form)
        raw = form.get("answer") or ""
        try:
            _pid, _expected, _raw, payload, normalized = self._answer_submission(form)
        except ValidationError as exc:
            return 400, _answer_preview_page(project_id=project_id, expected_step=expected_step,
                                             token=self._ui_token(), raw=raw, error=str(exc))
        store: Store = self.server.ui_store  # type: ignore[attr-defined]
        result = store.apply_result(payload)  # все проверки и переход — только существующий Store
        status = store.status(str(payload["project_id"]))
        duplicate = bool(result.get("duplicate"))
        heading = ("Ответ уже был принят: дубликат без нового перехода" if duplicate
                   else "Ответ принят")
        message = str(result.get("message") or
                      ("Этот ответ уже принят на том же шаге. Нового перехода нет и состояние не изменилось."
                       if duplicate else "Store применил ответ и открыл следующий шаг, если он есть."))
        extra = ("<h4>Применённый нормализованный JSON</h4>"
                 f"<pre>{esc(normalized)}</pre>"
                 "<p>Сырой fence-текст, если вы его вставляли, в историю не попал: "
                 "Store хранит принятый объект ответа.</p>")
        return 200, _result_page(title="Результат применения ответа — Оркестратор", heading=heading,
                                 message=message, status=status, token=self._ui_token(), extra_html=extra)

    def _mission_result(self, form: dict[str, str], operation: str) -> tuple[int, str]:
        project_id = _form_project(form)
        store: Store = self.server.ui_store  # type: ignore[attr-defined]
        if operation == "pause":
            result = store.pause(project_id)
            heading, done = "Миссия приостановлена", "Пауза записана существующей операцией Store: шаг остался открытым."
        elif operation == "resume":
            result = store.resume(project_id)
            heading, done = "Миссия продолжена", "Пауза снята существующей операцией Store: работа продолжается с того же шага."
        elif operation == "stop":
            if form.get("confirm") not in ("on", "true", "yes", "1"):
                raise ValidationError(
                    "Остановку нужно подтвердить флажком о понимании последствий. "
                    "Без подтверждения миссия не остановлена и не изменена.")
            result = store.stop_mission(project_id, form.get("reason") or "")
            heading, done = "Миссия остановлена", "Остановка записана существующей операцией Store: история сохранена."
        else:  # pragma: no cover - operation задаёт только диспетчер маршрутов выше
            raise ValidationError("Неизвестное действие с миссией.")
        message = str(result.get("next_action") or done)
        return 200, _result_page(title=f"{heading} — Оркестратор", heading=heading, message=f"{done} {message}",
                                 status=store.status(project_id), token=self._ui_token())

    def _mission_pause(self, form: dict[str, str]) -> tuple[int, str]:
        return self._mission_result(form, "pause")

    def _mission_resume(self, form: dict[str, str]) -> tuple[int, str]:
        return self._mission_result(form, "resume")

    def _mission_stop(self, form: dict[str, str]) -> tuple[int, str]:
        return self._mission_result(form, "stop")


def _first(query: dict[str, list[str]], name: str) -> str | None:
    values = query.get(name)
    return values[0] if values else None


def _form_project(form: dict[str, str]) -> str:
    wanted = (form.get("project") or "").strip()
    if not wanted:
        raise ValidationError("Укажите проект: вернитесь на страницу проекта и нажмите кнопку там.")
    return require_id(wanted, "id проекта")


def _form_expected(form: dict[str, str]) -> str | None:
    wanted = (form.get("expected_step") or "").strip()
    return require_id(wanted, "id шага") if wanted else None


def _parse_limit(raw: str | None) -> int:
    if raw is None or raw == "":
        return DEFAULT_HISTORY_LIMIT
    try:
        return int(raw.strip(), 10)
    except ValueError:
        raise ValidationError(
            f"limit: ожидается целое число от 1 до {MAX_HISTORY_LIMIT}, например 50") from None


def build_server(db_path: str | Path, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    """Сервер интерфейса. ``Store`` базу сам не создаёт — нужны существующие ``init``/``migrate``."""
    # Не-loopback цель бинда отклоняется до создания сокета: сетевой доступ — не по умолчанию.
    host = require_loopback_host(host)
    return _UIServer((host, port), Store(db_path))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m arena_orchestrator.ui",
        description="Локальный интерфейс проектов и миссий из существующей базы: просмотр, промпт шага, "
                    "предпросмотр и применение ответа агента, пауза, продолжение и остановка — "
                    "теми же операциями Store, что и CLI. Docker и сторонние пакеты не нужны.",
    )
    parser.add_argument("--db", metavar="ФАЙЛ",
                        help="файл базы; по умолчанию переменная ORCHESTRATOR_DB, иначе "
                             f"{default_db_path()}".replace("%", "%%"))
    parser.add_argument("--host", default=DEFAULT_HOST, metavar="АДРЕС",
                        help=f"адрес прослушивания; по умолчанию {DEFAULT_HOST} (только этот компьютер). "
                             "допускаются только loopback-адреса (127.0.0.1, ::1, localhost); "
                             "сетевой бинд отклоняется")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, metavar="НОМЕР",
                        help=f"порт; по умолчанию {DEFAULT_PORT}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.db is not None and not args.db.strip():
        build_parser().error("--db: укажите файл базы или опустите параметр, чтобы использовать базу по умолчанию.")
    if not str(args.host).strip():
        build_parser().error("--host: укажите адрес, например 127.0.0.1.")
    # То же правило, что и в build_server: не-loopback адрес отклоняется до старта.
    try:
        args.host = require_loopback_host(args.host)
    except ValidationError as exc:
        build_parser().error(str(exc))
    if not 0 <= args.port <= 65535:
        build_parser().error("--port: ожидается целое число от 0 до 65535.")
    db_path = default_db_path() if args.db is None else Path(os.path.expanduser(args.db))
    server = build_server(db_path, host=args.host, port=args.port)
    shown_host = display_host(args.host)
    actual_port = server.server_address[1]
    print(f"Интерфейс открыт: http://{shown_host}:{actual_port}/ "
          f"(база: {db_path}; остановить сервер — Ctrl+C)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nСервер остановлен владельцем.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
