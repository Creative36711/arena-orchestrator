"""Командная строка оркестратора.

Владелец вручную копирует промпт в сессию Arena и передаёт JSON-ответ обратно
программе. Результат команды печатается в stdout, отказ — в stderr.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import signal
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, BinaryIO, TextIO

from . import process, report
from .answers import (ANSWER_TYPES, BOTH, CODE, TEXT, answer_allowed_fields, answer_file_name,
                      read_rehearsal_result)
from .database import default_db_path, initialize, migrate
from .errors import ConcurrencyError, OrchestratorError, UnconfirmedWriteError, ValidationError
from .feedback import FEEDBACK_STATUSES, SEVERITIES, TRIAGE_DECISIONS
from .files import PROMPT_PART_CHARS, PROMPT_SPLIT_CHARS, publish, sha256_hex, split_prompt
from .prompts import build_correction_prompt
from .store import Store, _add_event
from .validation import MAX_INPUT_BYTES, add_error_context, decode_text, parse_agent_answer, parse_json

EXIT_REFUSED = 2      # отказ: состояние не изменено
EXIT_BUSY = 3         # база занята: состояние не изменено, можно повторить
EXIT_NO_OUTPUT = 4    # команда выполнена, но вывести её результат не удалось
EXIT_UNCONFIRMED = 5  # сбой при завершении записи: результат неизвестен
EXIT_INTERRUPTED = 130

_WHO_READS = ("это прочитают агенты, в том числе независимый аудитор, поэтому не пишите сюда доводы исполнителя и сами "
              "секреты")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="arena-orchestrator",
        description="Локальный прототип многопроектного оркестратора: Python и SQLite, без сети.",
        epilog="Коды выхода: 0 — выполнено (в том числе распознанный повтор ответа), 2 — отказ, 3 — база "
               "занята, 4 — выполнено, но вывод не удался, 5 — запись не подтверждена. При 2 и 3 состояние "
               "не изменено.",
    )
    parser.add_argument(
        "--db", metavar="ФАЙЛ",
        help="файл базы; по умолчанию переменная ORCHESTRATOR_DB, иначе "
             f"{default_db_path()}".replace("%", "%%"),
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="команда")

    commands.add_parser("init", help="создать новую базу")
    commands.add_parser("migrate", help="обновить базу прежней версии, сохранив резервную копию")

    command = commands.add_parser("project-create", help="создать проект")
    command.add_argument("--name", required=True, help="название в одну строку")
    command.add_argument("--repo", required=True, help="адрес единственного репозитория проекта")
    command.add_argument("--id", help="id проекта; без него создаётся случайный")
    _add_pc_context_arguments(command)

    command = commands.add_parser(
        "project-set",
        help="задать или снять контекст ПК проекта (папка репозитория, имя ПК, способ доступа)")
    _require_project(command)
    _add_pc_context_arguments(command, clearing=True)

    commands.add_parser("project-list", help="список проектов")

    command = commands.add_parser("role-add", help="добавить роль проекту (executor/audit/curator)")
    _require_project(command)
    command.add_argument("--id", required=True, help="id роли в одну строку")
    command.add_argument("--type", required=True, choices=("executor", "audit", "curator"),
                         help="вид роли: executor, audit или curator")
    command.add_argument("--paths", required=True,
                         help="JSON-список glob-шаблонов разрешённых путей (например '[\"arena_orchestrator/**\"]')")
    command.add_argument("--min-commands",
                         help="JSON-список минимальных команд роли; по умолчанию пустой")

    command = commands.add_parser("role-list", help="список ролей проекта")
    _require_project(command)

    command = commands.add_parser("skills-inbox", help="список кандидатов в скиллы с флагом DUE")
    _require_project(command)

    command = commands.add_parser("skill-promote", help="продвинуть кандидата в активные скиллы")
    _require_project(command)
    command.add_argument("--slug", required=True, help="идентификатор скилла")
    command.add_argument("--file", required=True, metavar="PATH",
                         help="путь к файлу SKILL.md с front-matter и verify-командой")
    command.add_argument("--verify", required=True, help="verify-команда для проверки скилла")

    command = commands.add_parser("skills-list", help="список активных скиллов проекта")
    _require_project(command)

    command = commands.add_parser(
        "phase-create", help="создать фазу проекта из JSON-гейтов; гейты версии нельзя перезаписать")
    _require_project(command)
    command.add_argument(
        "--file", required=True, metavar="JSON",
        help="JSON-объект с gates, gates_version и необязательными id/name; можно передать список гейтов")

    command = commands.add_parser("phase-status", help="показать фазу проекта и число её миссий")
    _allow_project(command)

    command = commands.add_parser(
        "phase-gate-status", help="записать результаты гейтов фазы без изменения их спецификации")
    _require_project(command)
    command.add_argument("--phase-id", "--phase", dest="phase_id", required=True, metavar="ID",
                         help="id открытой фазы")
    command.add_argument("--file", required=True, metavar="JSON",
                         help="список результатов: id, status (green/blocked/red) и basis")

    command = commands.add_parser("phase-close", help="закрыть фазу после подтверждения владельца")
    _require_project(command)
    command.add_argument("--phase-id", "--phase", dest="phase_id", required=True, metavar="ID",
                         help="id открытой фазы; все её миссии должны быть completed")
    command.add_argument("--confirm", action="store_true",
                         help="явно подтвердить закрытие фазы владельцем")
    command.add_argument("--reason", help="необязательное основание закрытия для history")

    command = commands.add_parser(
        "report", help="написать markdown-отчёт владельцу рядом с базой")
    _allow_project(command)
    command.add_argument("--out", metavar="PATH",
                         help="сохранить отчёт в новый файл; существующий файл не "
                              "перезаписывается — отказ с кодом 2. Без --out отчёт лежит "
                              "рядом с базой (<имя базы>.report.md) и обновляется при повторе")

    command = commands.add_parser("project-select", help="выбрать проект по умолчанию для команд чтения")
    command.add_argument("project_id")

    command = commands.add_parser("project-show", help="показать проект")
    command.add_argument("project", nargs="?", help="id проекта; без него — выбранный")

    command = commands.add_parser("new-mission", help="начать миссию")
    _require_project(command)
    goal = command.add_mutually_exclusive_group(required=True)
    goal.add_argument("--goal", help="цель миссии — запрос владельца")
    goal.add_argument("--goal-file", metavar="ФАЙЛ", help="файл с целью миссии")
    command.add_argument("--base-sha", required=True, help="полный SHA коммита, от которого начинается работа")
    command.add_argument("--parallel", action="store_true",
                         help="явно включить параллельный режим: независимые карточки выполняются "
                              "одновременно, зависимые открываются после pass своих зависимостей")
    command.add_argument("--bootstrap", action="store_true",
                         help="планировочная первая миссия нового проекта: Reviewer читает черновые "
                              "документы по путям из цели и возвращает план проекта (инварианты, "
                              "варианты, фазы с гейтами, первую миссию); кодовые карточки запрещены")
    command.add_argument("--id", help="id миссии; без него создаётся случайный")
    command.add_argument("--phase-id", "--phase", dest="phase_id", metavar="ID",
                         help="необязательный id открытой фазы этого проекта; миссия будет к ней привязана")

    command = commands.add_parser(
        "next-mission",
        help="начать следующую миссию без цели владельца: база — принятый результат "
             "последней completed-миссии, цель выбирает Reviewer в proposal")
    _require_project(command)
    command.add_argument("--parallel", action="store_true",
                         help="явно включить параллельный режим, как у new-mission")
    command.add_argument("--id", help="id миссии; без него создаётся случайный")
    command.add_argument("--phase-id", "--phase", dest="phase_id", metavar="ID",
                         help="необязательный id открытой фазы этого проекта; миссия будет к ней привязана")

    command = commands.add_parser("prompt", help="показать промпт текущего или выбранного шага")
    _allow_project(command)
    _add_step_selector(command)
    command.add_argument("--out", metavar="ФАЙЛ", help="сохранить промпт в новый файл UTF-8")
    command.add_argument(
        "--check-file", metavar="ФАЙЛ",
        help="вместо показа: проверить файл промпта по SIZE и SHA256 из карточки handoff (D-013); "
             "расхождение — ненулевой код, промпт не принимается")
    command.add_argument("--size", type=int, help="ожидаемый размер файла в байтах (SIZE из карточки)")
    command.add_argument("--sha256", metavar="HEX", help="ожидаемый SHA256 файла (SHA256 из карточки)")
    command.add_argument("--manifest", metavar="ФАЙЛ",
                         help="вместо показа: проверить части промпта по манифесту (D-013); "
                              "расхождение — ненулевой код, промпт не принимается")
    command.add_argument("--dir", metavar="ПАПКА", help="папка частей (по умолчанию — папка манифеста)")

    command = commands.add_parser(
        "handoff",
        help="короткая карточка владельцу; полный промпт агента кладётся в outbox рядом с базой (база не изменяется)")
    _allow_project(command)
    _add_step_selector(command)

    command = commands.add_parser(
        "watch",
        help="следить за inbox рядом с базой и применять ответы на текущий открытый шаг (Ctrl+C — остановка)")
    command.add_argument("--interval", type=float, default=1.0, metavar="СЕК",
                         help="пауза между проверками папки inbox, секунд (по умолчанию 1)")

    command = commands.add_parser("apply", help="применить JSON-ответ агента; проект и шаг указаны в самом ответе")
    _add_answer_source(command)

    command = commands.add_parser(
        "validate",
        help="проверить JSON-ответ агента без применения (база не изменяется); проект и шаг указаны в самом ответе")
    _add_answer_source(command)

    _require_project(commands.add_parser("pause", help="приостановить миссию"))
    _require_project(commands.add_parser("resume", help="продолжить приостановленную миссию"))

    command = commands.add_parser("stop", help="остановить миссию; история сохранится")
    _require_project(command)
    command.add_argument("--reason", required=True, help="причина остановки")

    _allow_project(commands.add_parser("status", help="состояние проекта и миссии"))

    _require_project(commands.add_parser(
        "inventory", help="сводка открытых критичных проблем и наблюдений проекта (только чтение)"))

    command = commands.add_parser("history", help="события и принятые ответы, новые сверху; один шаг или проблема")
    _allow_project(command)
    what = command.add_mutually_exclusive_group()
    what.add_argument("--limit", type=int, default=50, help="сколько событий показать (по умолчанию 50)")
    what.add_argument("--step", metavar="ID", help="один шаг целиком, как бы давно он ни был")
    what.add_argument("--issue", metavar="sec-N",
                      help="критичная проблема, слова владельца о ней и шаги, где её нашли и закрывали, с их задачами")
    command.add_argument("--for-auditor", action="store_true",
                         help="скрыть объяснения исполнителя (summary и files_changed)")
    command.add_argument("--out", metavar="ФАЙЛ", help="сохранить вывод в новый файл UTF-8")

    command = commands.add_parser("issue-type", help="решить, чего касается критичная проблема")
    _require_issue(command)
    command.add_argument("--concerns", required=True, choices=(CODE, TEXT, BOTH),
                         help="code — файлов или истории репозитория, text — только текста из ответа исполнителя, "
                              "both — и того и другого: появится вторая запись, каждую закроет своя проверка")
    command.add_argument("--confirm", action="store_true",
                         help="подтвердить тип, который назвал агент: нужен, только если --concerns его повторяет; "
                              "это ручное решение, а не аутентификация личности")
    command.add_argument("--reason", required=True, help=f"почему вы так решили; {_WHO_READS}")

    command = commands.add_parser("issue-explain", help="пояснить критичную проблему агентам; тип это не подтверждает")
    _require_issue(command)
    command.add_argument("--reason", required=True, help=f"пояснение, например «токен отозван»; {_WHO_READS}")

    command = commands.add_parser("feedback-list", help="посмотреть, отфильтровать и сгруппировать feedback об инструментах")
    _require_project(command)
    _feedback_filters(command)
    command.add_argument("--group-by", choices=("tool", "version", "severity", "status", "mission"),
                         help="сгруппировать записи без изменения базы")

    command = commands.add_parser("feedback-show", help="показать один отзыв и историю его разбора")
    _require_project(command)
    _feedback_id(command)

    command = commands.add_parser("feedback-triage", help="вручную разобрать feedback владельцем или Reviewer")
    _require_project(command)
    _feedback_id(command)
    command.add_argument("--decision", required=True, choices=TRIAGE_DECISIONS)
    command.add_argument("--basis", required=True, help="основание решения; не копируйте секреты")
    command.add_argument("--impact-check", help="проверка влияния на затронутую миссию; обязательна для critical")

    command = commands.add_parser("feedback-export", help="локальный JSON для публичного issue; ничего не публикует")
    _require_project(command)
    _feedback_filters(command)
    command.add_argument("--out", metavar="ФАЙЛ", help="сохранить локальный файл в новый файл UTF-8")
    command.add_argument("--confirm-reviewed", "--manual-review", dest="confirm_reviewed", action="store_true",
                         help="подтвердить ручную проверку всего содержимого перед возможной публикацией")
    command = commands.add_parser("label-set", help="назначить, изменить или снять справочную метку агентской сессии")
    _require_project(command)
    command.add_argument("--role", required=True, choices=process.ROLES,
                         help="роль шага: reviewer, executor или auditor")
    action = command.add_mutually_exclusive_group(required=True)
    action.add_argument("--label", metavar="МЕТКА",
                        help="короткая справочная метка (латинские буквы, цифры, «_» и «-», до 32 символов), "
                             "например ORC-EXE-02")
    action.add_argument("--clear", action="store_true", help="снять назначенную метку с шага")
    command.add_argument("--step", metavar="ID",
                         help="id шага; без него — текущий открытый шаг активной миссии проекта")
    command.add_argument("--attempt", type=int, metavar="N",
                         help="проверить номер попытки шага (только для шагов карточки)")

    command = commands.add_parser("label-show", help="показать справочные метки агентских сессий проекта, шага или по метке")
    _allow_project(command)
    target = command.add_mutually_exclusive_group()
    target.add_argument("--step", metavar="ID", help="показать метку одного шага")
    target.add_argument("--label", metavar="МЕТКА", help="найти шаг по назначенной метке")
    return parser


def _add_answer_source(command: argparse.ArgumentParser) -> None:
    """Источник ответа: файл, строка или stdin (одинаково для apply и validate)."""
    source = command.add_mutually_exclusive_group()
    source.add_argument("--file", metavar="ФАЙЛ",
                        help="файл с ответом; для bridge-проекта — только каноническое имя "
                             "answer-<step_id>.json (D-010); без --file и --json — stdin")
    source.add_argument("--json", help="ответ одной строкой")


def _add_step_selector(command: argparse.ArgumentParser) -> None:
    """Выбор открытого шага для prompt/handoff: сам шаг или его карточка."""
    which = command.add_mutually_exclusive_group()
    which.add_argument("--step", metavar="ID",
                       help="id открытого шага; в параллельной миссии выбирает, чей промпт показать")
    which.add_argument("--card", metavar="ID",
                       help="id карточки; в параллельной миссии выбирает её открытый шаг")


def _add_pc_context_arguments(command: argparse.ArgumentParser, *, clearing: bool = False) -> None:
    """Необязательные поля контекста ПК проекта (UI-PILOT-04) для project-create/project-set."""
    suffix = "; пустая строка — снять значение" if clearing else ""
    warning = " Не указывайте пароли, токены, ключи и другие секреты: значение попадёт в промпт агента."
    command.add_argument("--repo-folder", metavar="ПУТЬ",
                         help=f"папка репозитория на ПК владельца{suffix}.{warning}")
    command.add_argument("--host-name", metavar="ИМЯ",
                         help=f"имя ПК владельца, например DESKTOP-XXXX{suffix}.{warning}")
    command.add_argument("--access-mode", metavar="СПОСОБ",
                         help=f"способ доступа к ПК: direct или through the bridge{suffix}.{warning}")
    command.add_argument("--operator-note", metavar="ТЕКСТ",
                         help=f"необязательное примечание оператора, в том числе многострочное{suffix}.{warning}")


def _require_issue(command: argparse.ArgumentParser) -> None:
    _require_project(command)
    command.add_argument("--issue", required=True, metavar="sec-N", help="id проблемы из вывода status")


def _require_project(command: argparse.ArgumentParser) -> None:
    command.add_argument("--project", required=True, help="id проекта; выбранный проект здесь не используется")


def _allow_project(command: argparse.ArgumentParser) -> None:
    command.add_argument("--project", help="id проекта; без него — выбранный командой project-select")


def _feedback_id(command: argparse.ArgumentParser) -> None:
    command.add_argument("--feedback", "--feedback-id", "--id", dest="feedback", required=True, metavar="ID",
                         help="id отзыва из feedback-list, например fb-step-2-abcd-1")


def _feedback_filters(command: argparse.ArgumentParser) -> None:
    command.add_argument("--tool", help="точное имя инструмента")
    command.add_argument("--version", help="точная версия инструмента")
    command.add_argument("--severity", choices=SEVERITIES, help="wish — пожелание; critical — критичное замечание")
    command.add_argument("--status", choices=FEEDBACK_STATUSES, help="состояние ручного разбора")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # Кодировка перенаправленного вывода не должна зависеть от языка системы.
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    args = build_parser().parse_args(argv)
    try:
        result = _run(args)
    except ConcurrencyError as exc:
        _write(sys.stderr, f"Конфликт: {exc}")
        return EXIT_BUSY
    except UnconfirmedWriteError as exc:
        _write(sys.stderr, f"Результат неизвестен: {exc}")
        return EXIT_UNCONFIRMED
    except OrchestratorError as exc:
        _write(sys.stderr, f"Отказ: {exc}")
        return EXIT_REFUSED
    except KeyboardInterrupt as exc:
        said = str(exc) or "Прежде чем повторять команду, проверьте состояние: status и history."
        _write(sys.stderr, f"Прервано. {said}")
        return EXIT_INTERRUPTED
    if _write(sys.stdout, _as_text(result)):
        return 0
    _write(sys.stderr, "Команда выполнена, и её изменения записаны, но вывести результат не удалось. "
                       "Не повторяйте её вслепую: проверьте status и history.")
    return EXIT_NO_OUTPUT


def _as_text(result: Any) -> str:
    return result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, indent=2)


def _run(args: argparse.Namespace) -> Any:
    # Пустой --db или --project — ошибка вызова (например, незаданная переменная), а не «по умолчанию».
    path = default_db_path() if args.db is None else Path(os.path.expanduser(args.db))
    if args.command == "init":
        return {"created": initialize(path), "database": str(path)}
    if args.command == "migrate":
        return migrate(path)
    # Режим проверки целостности (D-013): никаких обращений к базе и записи журнала.
    if args.command == "prompt" and (args.check_file or args.manifest):
        return _prompt_check(args)
    store = Store(path)
    if args.command == "project-create":
        return store.create_project(args.name, args.repo, args.id, repo_folder=args.repo_folder,
                                    host_name=args.host_name, access_mode=args.access_mode,
                                    operator_note=args.operator_note)
    if args.command == "project-set":
        updates = {field: value for field in ("repo_folder", "host_name", "access_mode", "operator_note")
                   if (value := getattr(args, field)) is not None}
        if not updates:
            raise ValidationError(
                "Укажите хотя бы одно поле контекста ПК: --repo-folder, --host-name, --access-mode или --operator-note.")
        return store.set_project_pc_context(args.project, updates)
    if args.command == "project-list":
        return store.list_projects()
    if args.command == "role-add":
        paths = parse_json(args.paths)
        min_commands = parse_json(args.min_commands) if args.min_commands else []
        return store.add_project_role(args.project, args.id, args.type, paths,
                                      min_commands=min_commands)
    if args.command == "role-list":
        return {"roles": store.list_project_roles(args.project)}
    if args.command == "skills-inbox":
        return {"skills": store.skills_inbox(args.project)}
    if args.command == "skill-promote":
        skill_md = _read_file(args.file)
        return store.promote_skill(args.project, args.slug, skill_md, args.verify)
    if args.command == "skills-list":
        return {"skills": store.list_skills(args.project)}
    if args.command == "phase-create":
        return store.create_phase(args.project, parse_json(_read_file(args.file)))
    if args.command == "phase-status":
        project_id = store.get_selected_project_id() if args.project is None else args.project
        if project_id is None:
            raise ValidationError("Проект не выбран. Укажите --project <id> или выполните project-select <id>.")
        return store.phase_status(project_id)
    if args.command == "phase-gate-status":
        return store.record_phase_gate_status(
            args.project, args.phase_id, parse_json(_read_file(args.file)))
    if args.command == "phase-close":
        closed = store.close_phase(args.project, args.phase_id, confirm=args.confirm, reason=args.reason)
        # Закрытая фаза уже не изменится: отчёт рядом с базой обновляется сразу,
        # а если не записан — в ответе причина (report или report_note), не тишина.
        outcome = _report_after_finish(store, closed.get("project_id"), phase_id=args.phase_id)
        return {**closed, **outcome}
    if args.command == "report":
        return _report(store, args, path)
    if args.command == "project-select":
        return store.select_project(args.project_id)
    if args.command == "new-mission":
        goal = args.goal if args.goal_file is None else _read_file(args.goal_file)
        return store.new_mission(args.project, goal, args.base_sha, args.id, parallel=args.parallel,
                                 phase_id=args.phase_id, bootstrap=args.bootstrap)
    if args.command == "next-mission":
        return store.next_mission(args.project, args.id, parallel=args.parallel,
                                  phase_id=args.phase_id)
    if args.command == "apply":
        return _with_report(store, _apply_answer(store, args))
    if args.command == "validate":
        raw = _read_answer(args)
        try:
            store.validate_result(parse_agent_answer(raw),
                                  answer_filename=Path(args.file).name if args.file else None)
        except ValidationError as exc:
            raise add_error_context(raw, exc) from exc
        return "OK"
    if args.command == "handoff":
        return _handoff(store, args, path)
    if args.command == "watch":
        return watch_loop(store, path, args.interval)
    if args.command == "pause":
        return store.pause(args.project)
    if args.command == "resume":
        return store.resume(args.project)
    if args.command == "stop":
        # Остановка заканчивает миссию так же, как отклонённая приёмка: отчёт
        # рядом с базой пишется сразу, чтобы владельцу не собирать её историю.
        return _with_report(store, store.stop_mission(args.project, args.reason), force=True)
    if args.command == "issue-type":
        return store.set_issue_type(args.project, args.issue, args.concerns, args.reason, confirm=args.confirm)
    if args.command == "issue-explain":
        return store.explain_issue(args.project, args.issue, args.reason)
    if args.command == "feedback-list":
        return store.list_feedback(args.project, tool=args.tool, version=args.version, severity=args.severity,
                                   status=args.status, group_by=args.group_by)
    if args.command == "feedback-show":
        return store.feedback_record(args.project, args.feedback)
    if args.command == "feedback-triage":
        return store.triage_feedback(args.project, args.feedback, args.decision, args.basis, args.impact_check)
    if args.command == "feedback-export":
        result = store.export_feedback(args.project, tool=args.tool, version=args.version, severity=args.severity,
                                       status=args.status, confirm_reviewed=args.confirm_reviewed)
        if args.out is None:
            return result
        saved = _save(_as_text(result), args.out, prefix="feedback")
        warning = result["warning"] + (f" {saved['warning']}" if saved.get("warning") else "")
        return {**result, **saved, "warning": warning}
    if args.command == "label-set":
        return store.set_session_label(args.project, args.role, label=args.label, clear=args.clear,
                                       step_id=args.step, attempt=args.attempt)

    project_id = store.get_selected_project_id() if args.project is None else args.project
    if project_id is None:
        raise ValidationError("Проект не выбран. Укажите --project <id> или выполните project-select <id>.")
    if args.command == "project-show":
        return store.get_project(project_id)
    if args.command == "status":
        return store.status(project_id)
    if args.command == "inventory":
        return _inventory(store.inventory(project_id))
    if args.command == "label-show":
        return store.session_labels(project_id, step_id=args.step, label=args.label)
    if args.command == "history":
        result = _history(store, project_id, args)
    else:
        # Команда prompt — выдача, а не показ: страница интерфейса только
        # показывает промпт (next_prompt, без записи в базу), а здесь пишется
        # журнал prompt_issued — граница переиздания плана. До первого промпта
        # Executor миссию v2 дополнительно гейтит репетиция B0 (слой 2).
        _require_rehearsal_before_start(store, project_id)
        result = store.issue_prompt(project_id, step_id=args.step, card_id=args.card)
    return result if args.out is None else _save(_as_text(result), args.out)


BRIDGE_MODE = "through the bridge"
BRIDGE_URL = "https://github.com/Creative36711/supabase-local-bridge"
ENGINE_DIR = Path(__file__).resolve().parents[1]
CHAT_RULE = ("У каждого шага — новый чистый чат у Executor, Auditor и Reviewer; старый чат годится, "
             "только если в нём уже начат этот же шаг.")


def _handoff(store: Store, args: argparse.Namespace, db_path: Path) -> str:
    """Карточка владельцу и файл полного промпта в outbox рядом с базой.

    Файл не перезаписывается молча: совпадение по содержимому переиспользуется
    (повторный показ карточки), любое другое содержимое — явный отказ. Стартовая
    фраза bridge-режима сохраняется рядом файлом ``starter-<step_id>.txt`` и
    обновляется при каждом handoff. Если по шагу выдана коррекция, карточка
    указывает на её файл (D-019, A2).
    """
    project_id = store.get_selected_project_id() if args.project is None else args.project
    if project_id is None:
        raise ValidationError("Проект не выбран. Укажите --project <id> или выполните project-select <id>.")
    # Handoff тоже выдаёт промпт (журнал prompt_issued): тот же B0-гейт старта.
    _require_rehearsal_before_start(store, project_id)
    data = store.handoff_prompt(project_id, step_id=args.step, card_id=args.card)
    outbox = db_path.absolute().parent / "outbox"
    target = outbox / f"prompt-{data['step_id']}.txt"
    try:
        outbox.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValidationError(f"Не удалось создать папку {outbox}: {exc.strerror or exc}.") from exc
    # SIZE и SHA256 промпта считаются один раз по байтам сохраняемого файла и
    # печатаются в карточке и стартовой фразе (D-013): контроль приёмки довезённого.
    saved = _saved_bytes(data["prompt"])
    size = len(saved)
    digest = sha256_hex(saved)
    reused = False
    warning = ""
    if target.exists():
        try:
            existing = target.read_bytes()
        except OSError as exc:
            raise ValidationError(f"Не удалось прочитать файл {target}: {exc.strerror or exc}.") from exc
        if existing != saved:
            raise ValidationError(
                f"Файл {target} уже существует и не совпадает с промптом этого шага: он не будет "
                "перезаписан. Переименуйте или удалите его вручную и повторите handoff.")
        reused = True
    else:
        warning = _save(data["prompt"], str(target), prefix="prompt").get("warning", "")
    split = _split_prompt_file(data, outbox, target, saved, digest)
    db = db_path.absolute()
    correction = _last_correction(store, data["step_id"])
    if correction is not None:
        return _correction_card(data, outbox, correction, db=db)
    starter = _starter_phrase(data, target, size=size, sha256=digest, db=db)
    if _access(data) == BRIDGE_MODE:
        _write_starter(_starter_path(target, data), starter)
    return _handoff_card(data, target, reused=reused, warning=warning, size=size, sha256=digest,
                         split=split, starter=starter, db=db)


def _split_prompt_file(data: dict[str, Any], outbox: Path, target: Path, whole: bytes, whole_sha: str) -> dict[str, Any] | None:
    """Разрезать длинный промпт на части и положить рядом manifest.json (D-013).

    Части — куски текста не длиннее ``PROMPT_PART_CHARS`` символов, в UTF-8 как есть:
    склейка частей в порядке номеров — ровно текст промпта. Целый файл при этом
    остаётся основным маршрутом; манифест — запасной (части).
    """
    text = data["prompt"]
    if len(text) <= PROMPT_SPLIT_CHARS:
        return None
    stem = target.stem
    parts = []
    for number, chunk in enumerate(split_prompt(text), 1):
        name = f"{stem}.part{number:02d}.txt"
        payload = chunk.encode("utf-8")
        _write_exact(outbox / name, payload, prefix="part")
        parts.append({"name": name, "size": len(payload), "sha256": sha256_hex(payload)})
    manifest = {
        "version": 1,
        "step_id": data["step_id"],
        "file": target.name,
        "size": len(whole),
        "sha256": whole_sha,
        "chars": len(text),
        "part_chars": PROMPT_PART_CHARS,
        "parts": parts,
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    manifest_name = f"{stem}.manifest.json"
    _write_exact(outbox / manifest_name, manifest_bytes, prefix="manifest")
    return {"count": len(parts), "manifest": manifest_name}


def _last_correction(store: Store, step_id: str) -> dict[str, Any] | None:
    """Последнее событие correction_issued открытого шага или ``None``."""
    with store._read() as conn:
        ids = _correction_ids(conn, step_id)
        if not ids:
            return None
        row = conn.execute("SELECT details_json FROM events WHERE id = ?", (ids[-1],)).fetchone()
    try:
        details = json.loads(row["details_json"])
    except (TypeError, ValueError):
        return None
    return details if isinstance(details, dict) else None


def _write_starter(path: Path, text: str) -> None:
    """Копия стартовой фразы для перечитывания агентом; файл обновляется при каждом handoff."""
    try:
        path.write_bytes(_saved_bytes(text))
    except OSError as exc:
        raise ValidationError(f"Не удалось записать стартовую фразу {path}: {exc.strerror or exc}.") from exc


def _access(data: dict[str, Any]) -> str:
    return str(data.get("access_mode") or "").strip().casefold()


def _starter_path(target: Path, data: dict[str, Any]) -> Path:
    return target.with_name(f"starter-{data['step_id']}.txt")


def _literal(text: str) -> str:
    """Литерал в одинарных кавычках: апостроф удваивается (PowerShell и SQL одинаково)."""
    return "'" + text.replace("'", "''") + "'"


def _delivery_sentence(data: dict[str, Any], *, db: Path, answer: Path) -> str:
    """Доставка ответа через мост: готовый запрос execute_query в одну строку и правила приёмки."""
    step = data["step_id"]
    host = data.get("host_name") or "<имя ПК из relay_computers>"
    code = ("$env:PYTHONUTF8=1; $env:PYTHONPATH=" + _literal(ENGINE_DIR.as_posix()) + "; "
            "python -m arena_orchestrator --db " + _literal(db.as_posix())
            + " validate --file " + _literal(answer.as_posix()) + "; $LASTEXITCODE")
    sql = ("with a(s, h) as (values ($ans$<весь текст файла>$ans$::text, '<SHA-256 файла>')), "
           "b(t) as (select v from a, lateral (values (s), (s || chr(10))) as x(v) "
           "where encode(sha256(convert_to(v, 'UTF8')), 'hex') = h limit 1) "
           "select coalesce((select d.id::text from b, lateral relay_dispatch(p_steps := "
           "jsonb_build_array(jsonb_build_object('action', 'file', 'path', " + _literal(answer.as_posix())
           + ", 'content', b.t), jsonb_build_object('action', 'ps', 'code', " + _literal(code)
           + ")), p_host := " + _literal(host) + ", p_title := " + _literal(f"{step}: ответ")
           + ", p_created_by := 'arena-agent') as d), (select 'SHA не совпал, дошло байт: ' "
           "|| octet_length(convert_to(s, 'UTF8')) from a)) as result;")
    text = ("Доставь ответ одним вызовом execute_query коннектора Supabase, в одну строку: в запросе "
            "меняются только текст ответа и его SHA-256, сам ответ собирай из шаблона JSON в конце промпта, "
            "не по памяти: " + sql + " "
            "Работа закончена только когда validate на ПК ответил OK и 0; запись в relay_blobs доставкой "
            "не считается. Если не прошло со второго раза или путь отказал — сразу запасной путь: ответ через "
            "Google Drive (D-028), копию удалить через delete_file; не жди владельца. В последнем сообщении в чат "
            "дай владельцу 3–5 строк для человека, который не читает код: без имён функций, полей и файлов, без JSON.")
    if data["role"] == "executor":
        text += (" Ответ отправь сразу после push, CI жди уже после отправки: новое падение исправь и отправь "
                 "ответ заново той же командой. После долгой паузы песочница собирается заново (HEAD на main, "
                 "правки незакоммичены): продолжай через git fetch origin, затем git reset <твой последний коммит "
                 "в origin, а если его нет — база карточки>, без --hard.")
    return text


def _check_line(answer: Path, db: Path) -> str:
    return (f"Проверка ответа: python -m arena_orchestrator --db \"{db}\" validate --file \"{answer}\" — "
            "OK и код 0 значит, что ответ принят по форме.")


def _starter_phrase(data: dict[str, Any], target: Path, *, size: int, sha256: str, db: Path) -> str:
    """Стартовая фраза одной строкой: для direct — прежняя короткая, для остальных — с маршрутами."""
    role = data["role"].capitalize()
    access = _access(data)
    bridge = access == BRIDGE_MODE
    answer = _inbox_of(target) / answer_file_name(data["step_id"])
    starter = (f"Ты — {role} у оркестратора, шаг {data['step_id']}. "
               f"Открой файл «{target}» — там полный технический промпт для тебя.")
    if bridge:
        pc = f"ПК «{data['host_name']}»" if data.get("host_name") else "ПК владельца"
        starter += (
            f" Доступ к {pc} — через мост {BRIDGE_URL}. "
            "Перед первым использованием прочитай README.md и AGENTS.md моста, затем через мост "
            "открой указанный файл промпта из outbox на ПК. Если мост недоступен, скажи об этом прямо."
            " Правила вызовов моста: задание ставь одним запросом (relay_dispatch), результат жди отдельным "
            "запросом (relay_wait) не дольше 20 секунд — дольше 25 коннектор Supabase запрос не держит и "
            "отвечает ошибкой, хотя задание выполняется; вывод задания лежит в relay_steps.output по task_id, "
            "а не в ответе relay_wait; длинный вывод читай частями по 2400 символов (substr(output, 1, 2400), "
            "затем с 2401 и так далее): коннектор вырезает середину длинного ответа."
            f" Эту фразу и промпт перечитай перед сборкой ответа: фраза сохранена в файле "
            f"«{_starter_path(target, data)}». Скачанный промпт храни вне папки репозитория.")
    if access != "direct":
        routes = ["0) файл прикреплён владельцем к чату — читай вложение и сверяй;",
                  "1) файл напрямую на этой машине — читай его и проверяй --check-file здесь;"]
        if bridge:
            routes.append(
                "2) через мост: сначала Google Drive .txt (если коннектор Drive подключён): "
                "google_drive.initiate_resumable_upload с parent_id null; мост-шаг ps: "
                f"& (Join-Path $RelayRoot 'tools/drive-put.ps1') -Path {_literal(target.as_posix())} "
                "-Url '<URL загрузки>' -Mime 'text/plain' -Keep; google_drive.download_file по drive=<id> "
                "из вывода, сверка SIZE и SHA256, затем delete_file; «загрузка не завершилась» — сначала "
                "найди файл по имени в Drive, он мог дойти целиком; без Drive — probe: --check-file для целого "
                "файла на ПК, затем substring-окна offset/len не длиннее 3000 с проверкой суммы каждого окна, "
                "hash-0 — SHA256 первого окна сверить до чтения остальных;")
        routes.append("3) мост pull (до 6 МБ), части по manifest.json — только если канал кладёт файл "
                      "на диск без участия модели.")
        starter += (
            f" Контроль файла промпта: SIZE={size}, SHA256={sha256}. "
            "Не собирай промпт из вывода команд (ps/relay_tasks обрезаются). "
            "Маршруты чтения по приоритету, каждый с проверкой SIZE/SHA256: " + " ".join(routes) + " "
            "Проверка: python -m arena_orchestrator prompt --check-file <файл> --size <N> --sha256 <hex> "
            "(или --manifest <файл>) — до выполнения промпта. "
            "Окна не перепечатывай в файлы и не собирай base64 вручную. "
            "STOP только при фактическом несовпадении: назови номер окна (или «целый файл») и ожидаемый "
            "и фактический SHA256; усечённый промпт не выполняй.")
        if bridge:
            starter += " " + _delivery_sentence(data, db=db, answer=answer)
        starter += " " + CHAT_RULE
    return starter


def _inbox_of(target: Path) -> Path:
    return target.parent.with_name("inbox")


def _chat_line(data: dict[str, Any], *, is_direct: bool) -> str:
    label = data["session_label"]
    suggested = f"AO-{data['role'].upper()}-{data['step_number']:02d}"
    if is_direct:  # прежний текст для direct сохраняется дословно
        if label:
            return f"Чат: «{label}» — переиспользуйте чат с этой меткой или создайте новый чат с этим названием."
        return (f"Чат: назовите новый чат «{suggested}» "
                "(или переиспользуйте чат с таким названием, если он уже есть).")
    if label:
        return (f"Чат: «{label}» — переиспользуйте чат с этой меткой, только если в нём уже начат этот же шаг; "
                "иначе создайте новый чат с этим названием.")
    return (f"Чат: назовите новый чат «{suggested}» "
            "(или переиспользуйте чат с таким названием, только если в нём уже начат этот же шаг).")


def _handoff_card(data: dict[str, Any], target: Path, *, reused: bool, warning: str,
                  size: int, sha256: str, split: dict[str, Any] | None = None,
                  starter: str, db: Path) -> str:
    """Короткая карточка для владельца — не технический промпт."""
    is_direct = _access(data) == "direct"
    role = data["role"].capitalize()
    lines = [
        f"Агент: {role} (этап {data['stage']})",
        f"Проект: {data['project_name']} ({data['project_id']}); миссия: {data['mission_id']}",
        f"Шаг: {data['step_id']}",
    ]
    if data["card_id"]:
        work = f"Карточка: {data['card_id']}"
        if data["card_title"]:
            work += f" — {data['card_title']}"
        if data["attempt"] is not None:
            work += f"; попытка {data['attempt']}"
        lines.append(work)
    if not is_direct:
        lines.append(f"Контроль файла промпта: SIZE={size} байт; SHA256={sha256}")
        if split:
            lines.append(
                f"Промпт длиннее {PROMPT_SPLIT_CHARS} символов: разрезан на {split['count']} частей; "
                f"манифест: {split['manifest']}")
    lines += [
        _chat_line(data, is_direct=is_direct),
        "Стартовая фраза для чата:",
        starter,
    ]
    if data.get("operator_note"):
        lines.append(f"Примечание оператора: {data['operator_note']}")
    lines += [
        "Выполни его точно и верни один JSON-объект ответа.",
        f"Полный технический промпт: {target}",
    ]
    # Direct сохраняет прежнюю карточку дословно; остальным режимам нужен путь
    # для ответа, вычисленный от уже созданного файла промпта. Ожидаемый файл
    # ответа (D-010) печатается сразу за путём техпромпта в outbox.
    if not is_direct:
        inbox = _inbox_of(target)
        answer = inbox / answer_file_name(data["step_id"])
        lines.append(f"Ожидаемый файл ответа: {answer}")
        lines.append(f"Inbox для JSON-ответов: {inbox}")
        if _access(data) != BRIDGE_MODE:  # в bridge-режиме проверка уже внутри команды доставки
            lines.append(_check_line(answer, db))
    lines.append("Больше ничего делать не нужно: агент сам заберёт промпт из этого файла.")
    if reused:
        lines.append("Файл техпромпта уже создан раньше с этим же содержимым и не перезаписывался.")
    if warning:
        lines.append(warning)
    return "\n".join(lines)


def _correction_card(data: dict[str, Any], outbox: Path, details: dict[str, Any], *, db: Path) -> str:
    """Карточка вместо обычной, если по открытому шагу выдана коррекция (D-019, A2).

    Исправленный ответ ещё не принят: тот же чат, новый не создавать; номер
    коррекции; фраза с путём к файлу коррекции и его SIZE и SHA256.
    """
    name = str(details.get("correction_file") or "")
    number = details.get("correction_number")
    maximum = details.get("max_corrections")
    path = outbox / name
    try:
        payload = path.read_bytes()
    except OSError as exc:
        raise ValidationError(
            f"Файл коррекции {path} не читается: {exc.strerror or exc}. Восстановите его и повторите handoff.") from exc
    size, digest = len(payload), sha256_hex(payload)
    role = data["role"].capitalize()
    access = _access(data)
    bridge = access == BRIDGE_MODE
    answer = _inbox_of(path) / answer_file_name(data["step_id"])
    starter = (f"Ты — {role} у оркестратора, шаг {data['step_id']}. Твой ответ не принят по форме: открой файл "
               f"«{path}» — там коррекция {number} из {maximum} и первая ошибка. Контроль файла коррекции: "
               f"SIZE={size} байт, SHA256={digest}. Исправь ответ только по ней и верни один JSON-объект.")
    if bridge:
        pc = f"ПК «{data['host_name']}»" if data.get("host_name") else "ПК владельца"
        starter += (f" Файл на {pc}: доступ через мост {BRIDGE_URL} (перед первым использованием прочитай "
                    "README.md и AGENTS.md моста). " + _delivery_sentence(data, db=db, answer=answer))
    lines = [
        f"Агент: {role} (этап {data['stage']})",
        f"Проект: {data['project_name']} ({data['project_id']}); миссия: {data['mission_id']}",
        f"Шаг: {data['step_id']}",
        "Чат: тот же чат, в котором уже работает этот шаг, — новый не создавать.",
        f"Коррекция ответа: {number} из {maximum}; исправленный ответ ещё не принят.",
        "Стартовая фраза для чата:",
        starter,
        "Выполни исправление точно и верни один JSON-объект ответа.",
        f"Файл коррекции: {path}",
        f"Контроль файла коррекции: SIZE={size} байт; SHA256={digest}",
    ]
    if access != "direct":
        lines.append(f"Ожидаемый файл ответа: {answer}")
        lines.append(f"Inbox для JSON-ответов: {_inbox_of(path)}")
        if not bridge:
            lines.append(_check_line(answer, db))
    return "\n".join(lines)


_PROMPT_CHECK_MAX = 64 * 1024 * 1024


def _read_prompt_bytes(name: str) -> bytes:
    try:
        with open(name, "rb") as file:
            raw = file.read(_PROMPT_CHECK_MAX + 1)
    except OSError as exc:
        raise ValidationError(f"Не удалось прочитать файл {name}: {exc.strerror or exc}.") from exc
    if len(raw) > _PROMPT_CHECK_MAX:
        raise ValidationError(f"Файл {name} больше допустимых {_PROMPT_CHECK_MAX} байт.")
    return raw


def _check_named_file(path: Path, size: Any, sha256: Any) -> str | None:
    """Проверить файл по SIZE и SHA256; ``None`` — сходится, иначе текст расхождения."""
    try:
        payload = path.read_bytes()
    except OSError as exc:
        return f"{path.name}: файл не читается ({exc.strerror or exc})"
    problems = []
    if isinstance(size, int) and len(payload) != size:
        problems.append(f"SIZE ожидается {size}, фактически {len(payload)}")
    actual = sha256_hex(payload)
    if isinstance(sha256, str) and actual.lower() != sha256.strip().lower():
        problems.append(f"SHA256 ожидается {sha256}, фактически {actual}")
    return f"{path.name}: " + "; ".join(problems) if problems else None


def _prompt_check(args: argparse.Namespace) -> str:
    """Проверка целостности промпта (D-013): SIZE и SHA256 по байтам файла.

    Расхождение — отказ (код 2): промпт не принимается, его нельзя выполнять, нужна перепосылка.
    """
    if args.out:
        raise ValidationError("--out нельзя вместе с --check-file/--manifest: проверка ничего не сохраняет.")
    if bool(args.check_file) == bool(args.manifest):
        raise ValidationError("Укажите либо --check-file (с --size и --sha256), либо --manifest.")
    if args.check_file:
        if args.size is None or args.sha256 is None:
            raise ValidationError("Для --check-file нужны --size и --sha256 из карточки handoff.")
        if args.size < 0:
            raise ValidationError("--size не может быть отрицательным.")
        data = _read_prompt_bytes(args.check_file)
        actual_sha = sha256_hex(data)
        problems = []
        if len(data) != args.size:
            problems.append(f"SIZE: ожидается {args.size} байт, фактически {len(data)}")
        expected_sha = args.sha256.strip().lower()
        if actual_sha != expected_sha:
            problems.append(f"SHA256: ожидается {expected_sha}, фактически {actual_sha}")
        if problems:
            raise ValidationError(
                "Промпт не принят: " + "; ".join(problems) + ". Запросите перепосылку, промпт не выполняйте.")
        return f"OK: {args.check_file}: {len(data)} байт, SHA256 {actual_sha}"
    try:
        text = Path(args.manifest).expanduser().read_text(encoding="utf-8")
    except OSError as exc:
        raise ValidationError(f"Не удалось прочитать манифест {args.manifest}: {exc.strerror or exc}.") from exc
    manifest = parse_json(text)
    if not isinstance(manifest, dict):
        raise ValidationError("манифест: ожидается JSON-объект.")
    parts = manifest.get("parts")
    if not isinstance(parts, list) or not parts:
        raise ValidationError("манифест: нет списка parts.")
    directory = Path(args.dir).expanduser() if args.dir else Path(args.manifest).expanduser().parent
    problems = []
    for number, part in enumerate(parts, 1):
        if not isinstance(part, dict):
            problems.append(f"часть {number}: некорректная запись (нужен объект с name, size, sha256)")
            continue
        name, size, sha256 = part.get("name"), part.get("size"), part.get("sha256")
        if not isinstance(name, str) or not isinstance(size, int) or not isinstance(sha256, str):
            problems.append(f"часть {number}: некорректная запись (нужны name, size, sha256)")
            continue
        if Path(name).name != name:
            problems.append(f"часть {number}: имя {name!r} не должно содержать путь")
            continue
        problem = _check_named_file(directory / name, size, sha256)
        if problem:
            problems.append(problem)
    whole_name, whole_size, whole_sha = manifest.get("file"), manifest.get("size"), manifest.get("sha256")
    whole_note = "целый файл не проверялся (отсутствует)"
    if isinstance(whole_name, str) and Path(whole_name).name == whole_name:
        whole = directory / whole_name
        if whole.exists():
            problem = _check_named_file(whole, whole_size, whole_sha)
            if problem:
                problems.append(problem)
            else:
                whole_note = "целый файл сходится"
    if problems:
        raise ValidationError(
            "Промпт не принят: " + "; ".join(problems) + ". Запросите перепосылку, промпт не выполняйте.")
    return f"OK: {args.manifest}: частей {len(parts)} проверено, {whole_note}"


INVALID_ANSWER_MAX_CORRECTIONS = 3  # коррекций на шаг — и дальше пауза+эскалация (D-015)


class _StartGateRefused(ValidationError):
    """Отказ гейта старта B0 (репетиция/лимит перевыдач).

    Это не дефект формата ответа агента, поэтому apply/watch такой отказ не
    карантинят и коррекцию не выдают: файл остаётся у подателя/в inbox, а
    решает оператор (репетиция заново, правка плана или stop).
    """


def _mission_rehearsal_context(store: Store, project_id: str) -> dict[str, Any] | None:
    """Активная миссия проекта и её репетиционный контекст B0 из базы и журнала.

    None — активной миссии нет: тогда работают обычные отказы store. Критерии
    берутся из последнего применённого proposal (тот же источник, что
    ``store._mission_criteria``), bootstrap — из деталей ``mission_started``;
    репетиция требуется только обычной миссии v2 с критериями.
    """
    with store._read() as conn:
        mission = conn.execute(
            "SELECT id, base_sha, stage, cards_json, paused FROM missions"
            " WHERE project_id = ? AND status = 'active' ORDER BY rowid DESC LIMIT 1",
            (project_id,)).fetchone()
        if mission is None:
            return None
        mission_id = mission["id"]
        criteria = None
        plan_event_id = None
        row = conn.execute(
            "SELECT id, details_json FROM events WHERE mission_id = ?"
            " AND event_type = 'mission_proposal_applied' ORDER BY id DESC LIMIT 1",
            (mission_id,)).fetchone()
        if row is not None:
            plan_event_id = row["id"]
            criteria = json.loads(row["details_json"]).get("criteria") or None
        bootstrap = False
        row = conn.execute(
            "SELECT details_json FROM events WHERE mission_id = ? AND event_type = 'mission_started'"
            " ORDER BY id LIMIT 1", (mission_id,)).fetchone()
        if row is not None:
            bootstrap = bool(json.loads(row["details_json"]).get("bootstrap"))
        latest = None
        rehearsal_event_id = None
        row = conn.execute(
            "SELECT id, details_json FROM events WHERE mission_id = ? AND event_type = 'rehearsal_result'"
            " ORDER BY id DESC LIMIT 1", (mission_id,)).fetchone()
        if row is not None:
            rehearsal_event_id = row["id"]
            latest = json.loads(row["details_json"])
        # Замечание 3: запись репетиции старше последнего принятого плана
        # недействительна (перевыдача обнуляет прежнюю запись).
        rehearsal_stale = (rehearsal_event_id is not None and plan_event_id is not None
                           and rehearsal_event_id <= plan_event_id)
        prompts_issued = conn.execute(
            "SELECT COUNT(*) FROM events WHERE mission_id = ? AND event_type = 'prompt_issued'",
            (mission_id,)).fetchone()[0]
        executor_results = conn.execute(
            "SELECT COUNT(*) FROM events WHERE mission_id = ?"
            " AND event_type = 'executor_result_applied'", (mission_id,)).fetchone()[0]
        executor_feedbacks = conn.execute(
            "SELECT COUNT(*) FROM events WHERE mission_id = ?"
            " AND event_type = 'executor_feedback_applied'", (mission_id,)).fetchone()[0]
        try:
            cards = json.loads(mission["cards_json"] or "[]")
        except (TypeError, ValueError):
            cards = []
    return {
        "mission_id": mission_id,
        "base_sha": mission["base_sha"],
        "stage": mission["stage"],
        "cards": cards if isinstance(cards, list) else [],
        "required": bool(criteria) and not bootstrap,
        "bootstrap": bootstrap,
        "latest_rehearsal": latest,
        "rehearsal_stale": rehearsal_stale,
        "paused": bool(mission["paused"]),
        "prompts_issued": prompts_issued,
        "executor_results": executor_results,
        "executor_feedbacks": executor_feedbacks,
    }


def _rehearsal_state_from_context(context: dict[str, Any]) -> dict[str, Any]:
    """Нормализованное состояние репетиции B0 из контекста миссии.

    Журнал и база — источник фактов (последняя запись, её актуальность после
    последнего принятого плана, blocked-карточки); вывод «старт разрешён или
    запрещён» делает единственное правило в
    ``process.require_rehearsal_state``, а не эта оболочка.
    """
    latest = context.get("latest_rehearsal")
    results = latest.get("results") if isinstance(latest, dict) else None
    blocked = process.blocked_cards(results if isinstance(results, list) else [])
    stale = bool(context.get("rehearsal_stale"))
    return {
        "required": bool(context.get("required")),
        "bootstrap": bool(context.get("bootstrap")),
        "clear": latest is not None and not stale and not blocked,
        "stale": stale,
        "blocked": blocked,
    }


def _require_latest_rehearsal_clear(context: dict[str, Any], card_id: str | None = None) -> None:
    """Гейт B0 командной оболочки: вызывает единое правило ядра.

    Актуальная запись репетиции обязана существовать, быть после последнего
    принятого плана и не содержать blocked — то же правило и тот же текст,
    что у гейта ядра (``process.require_rehearsal_for_start``); здесь оно лишь
    получает состояние из журнала и переводит отказ в ``_StartGateRefused``
    (без карантина). Работа уже начата по журналу (выдан промпт, принят
    результат или применён feedback), если есть любое из этих следов.
    """
    state = _rehearsal_state_from_context(context)
    started = bool(context.get("prompts_issued") or context.get("executor_results")
                   or context.get("executor_feedbacks"))
    try:
        process.require_rehearsal_state(state, started=started, card_id=card_id)
    except process.StartRefused as exc:
        text = str(exc)
        if context.get("latest_rehearsal") is None:
            text += (" Запишите результат ответом rehearsal_result через apply "
                     "(конверт: type, project_id, mission_id, base_sha; записи — по карточкам плана).")
        raise _StartGateRefused(text) from exc


def _require_rehearsal_before_start(store: Store, project_id: str) -> None:
    """B0 слой 2 у выдачи первого промпта Executor (команды prompt и handoff).

    Гейт действует только до старта: обычная миссия v2 с применённым планом и
    ни разу не выданным промптом Executor — в обоих режимах исполнения
    (последовательном и параллельном: этап миссии там разный, а старт один).
    После первого промпта репетиция старт уже не гейтит (миссия с выданным
    промптом не застревает); отсутствующая/устаревшая запись и любой blocked
    запрещают выдачу.
    """
    context = _mission_rehearsal_context(store, project_id)
    if context is None or not context["cards"]:
        return
    # Дальше решает единое правило ядра: репетиция не требуется bootstrap-
    # миссии и уже стартовавшей миссии, иначе нужна актуальная чистая запись.
    _require_latest_rehearsal_clear(context)


def _require_plan_revision_budget(store: Store, payload: Any) -> None:
    """B0 критерий 4: перевыдач плана до старта — не более трёх.

    Считаются уже применённые версии плана (события ``mission_proposal_applied``):
    первая версия и до ``MAX_PLAN_REVISIONS`` перевыдач проходят, следующая
    отклоняется до любой записи и без карантина. Попытки карточек петля не
    тратит — карточки ещё не открывались (см. ``process._require_reproposal_allowed``).

    Замечание 11 (попытка 3): повтор уже принятого ответа распознаётся раньше
    бюджета — шаг такого payload уже закрыт принятым ответом, поэтому проверку
    выполняет Store (duplicate), а не бюджетный отказ.
    """
    if not isinstance(payload, dict) or payload.get("type") != "mission_proposal":
        return
    mission_id = payload.get("mission_id") if isinstance(payload.get("mission_id"), str) else None
    step_id = payload.get("step_id") if isinstance(payload.get("step_id"), str) else None
    with store._read() as conn:
        if mission_id is None and step_id:
            row = conn.execute("SELECT mission_id FROM steps WHERE id = ?", (step_id,)).fetchone()
            mission_id = row["mission_id"] if row is not None else None
        if mission_id is None:
            return
        if step_id is not None:
            answered = conn.execute(
                "SELECT 1 FROM answers WHERE step_id = ? LIMIT 1", (step_id,)).fetchone()
            if answered is not None:
                # Повтор уже принятого ответа: duplicate распознаёт Store раньше бюджета.
                return
        applied = conn.execute(
            "SELECT COUNT(*) FROM events WHERE mission_id = ?"
            " AND event_type = 'mission_proposal_applied'", (mission_id,)).fetchone()[0]
    if applied > process.MAX_PLAN_REVISIONS:
        raise _StartGateRefused(
            f"Перевыдача плана (B0): лимит {process.MAX_PLAN_REVISIONS} перевыдач до первого "
            f"промпта Executor исчерпан (уже применено версий плана: {applied}). Дальше — "
            "только stop этой миссии и новая миссия; попытки карточек не потрачены.")


def _require_rehearsal_before_first_result(store: Store, payload: Any) -> None:
    """B0 слой 2 у приёмки первого результата Executor (apply и watch).

    Даже если промпт получен в обход prompt/handoff, старт миссии без чистой
    репетиции не принимается: отсутствие записи или blocked — отказ до записи
    и без карантина. После первого принятого результата гейт не действует.

    Замечание 10 (попытка 3): старт считается одинаково везде — выданный
    промпт (``prompt_issued`` в журнале, как у ядра ``execution_started``)
    означает, что миссия уже стартовала, и гейт её больше не держит. Иначе
    миссия с промптом, выданным прежней версией базы, застревает: Store
    результат принимает, cli отклоняет, записать репетицию уже нельзя.

    Само правило запрета живёт в одном месте — ``process.require_rehearsal_state``
    (его же зовёт гейт ядра ``process.require_rehearsal_for_start``); эта
    функция только находит миссию ответа и передаёт ей состояние из журнала.
    """
    if not isinstance(payload, dict) or payload.get("type") != "executor_result":
        return
    project_id = payload.get("project_id") if isinstance(payload.get("project_id"), str) else None
    mission_id = payload.get("mission_id") if isinstance(payload.get("mission_id"), str) else None
    step_id = payload.get("step_id") if isinstance(payload.get("step_id"), str) else None
    if step_id:
        with store._read() as conn:
            row = conn.execute(
                "SELECT project_id, mission_id FROM steps WHERE id = ?", (step_id,)).fetchone()
        if row is not None:
            project_id, mission_id = row["project_id"], row["mission_id"]
    if project_id is None or mission_id is None:
        return
    context = _mission_rehearsal_context(store, project_id)
    if context is None or context["mission_id"] != mission_id:
        return
    card_id = payload.get("card_id") if isinstance(payload.get("card_id"), str) else None
    _require_latest_rehearsal_clear(context, card_id=card_id)


def _record_rehearsal_result(store: Store, payload: Any) -> dict[str, Any]:
    """Записать результат репетиции B0 (слой 2) в журнал активной миссии.

    Отдельной команды у репетиции нет: запись идёт обычным каналом ответов —
    ``apply`` с типом ``rehearsal_result`` (watch принимает такой же файл из
    inbox). Оракулы во временной копии base_sha запускает оператор/агент;
    программа команды из результата не исполняет — ответ есть только данные.
    Запись осмысленна только до первого промпта Executor и только для обычной
    миссии v2: принятый план уже известен, старт ещё не начался. Состоятельные
    отказы (нет миссии, старт уже был, пауза) — _StartGateRefused без карантина;
    ошибка формата — ValidationError как у остальных ответов: caller её карантинит.
    """
    project_id = payload.get("project_id") if isinstance(payload, dict) else None
    if not isinstance(project_id, str) or not project_id:
        raise _StartGateRefused("rehearsal_result.project_id: ожидается строка с id проекта")
    context = _mission_rehearsal_context(store, project_id)
    if context is None:
        raise _StartGateRefused("rehearsal_result: у проекта нет активной миссии.")
    if not context["cards"]:
        raise _StartGateRefused(
            "rehearsal_result: план миссии ещё не применён — сначала примите proposal, "
            "репетиция идёт по его карточкам.")
    if not context["required"]:
        raise _StartGateRefused(
            "rehearsal_result: репетиция B0 требуется только обычной миссии proposal v2 "
            "(с критериями миссии); у этой миссии критериев нет или она планировочная (bootstrap).")
    if context["prompts_issued"] or context["executor_results"]:
        raise _StartGateRefused(
            "rehearsal_result: репетиция выполняется до первого промпта Executor, а миссия уже "
            "стартовала — поздняя запись репетиции не пишется.")
    if context.get("paused"):
        # Замечание 8: пауза действует и на запись репетиции, как на ответы шагов.
        raise _StartGateRefused(
            "rehearsal_result: процесс приостановлен, запись не выполнена. "
            "После resume эту же запись можно применить повторно.")
    # Ошибка формата ответа — ValidationError как у остальных ответов (D-015):
    # caller карантинит файл с причиной. Состоятельные отказы выше — без карантина.
    result = read_rehearsal_result(payload, context["cards"], base_sha=context["base_sha"])
    if result["mission_id"] != context["mission_id"]:
        raise _StartGateRefused(
            f"rehearsal_result: миссия {result['mission_id']} не соответствует "
            f"активной миссии {context['mission_id']}.")
    blocked = process.blocked_cards(result["results"])
    with store._write() as conn:
        _add_event(conn, project_id, context["mission_id"], "rehearsal_result",
                   context["stage"], context["stage"],
                   {"base_sha": result["base_sha"], "results": result["results"], "blocked": blocked})
    returned: dict[str, Any] = {"mission_id": context["mission_id"], "base_sha": result["base_sha"],
                                "results": result["results"], "blocked": blocked}
    if blocked:
        returned["next"] = (f"Старт запрещён: заблокированы карточки {', '.join(blocked)}. "
                            "Исправьте план перевыдачей proposal и запишите репетицию заново.")
    return returned


def _apply_answer(store: Store, args: argparse.Namespace) -> Any:
    """Ручной apply: отказ валидации карантинит ответ и выдаёт коррекцию (D-015).

    Прямой ``--file`` bridge-проекта обязан называться канонически (D-010);
    stdin и ``--json`` имени файла не имеют. Ошибка чтения входа — отказ как
    раньше: карантинить нечего. Занятая база и неподтверждённая запись — тоже
    не карантин: исход неизвестен, файл остаётся для повторной попытки.
    """
    raw = _read_answer(args)
    source = Path(args.file) if args.file else None
    payload = None
    try:
        payload = parse_agent_answer(raw)
        # Гейты старта B0 — до записи и без карантина (см. _StartGateRefused):
        # бюджет перевыдач плана и чистая репетиция у первого результата.
        _require_plan_revision_budget(store, payload)
        _require_rehearsal_before_first_result(store, payload)
        if isinstance(payload, dict) and payload.get("type") == "rehearsal_result":
            # Репетиция B0 — не шаг-ответ: записывается в журнал напрямую.
            result = _record_rehearsal_result(store, payload)
        else:
            result = store.apply_result(payload, answer_filename=source.name if source else None)
    except (_StartGateRefused, process.StartRefused):
        raise
    except (ConcurrencyError, UnconfirmedWriteError):
        raise
    except OrchestratorError as exc:
        error = add_error_context(raw, exc) if isinstance(exc, ValidationError) else exc
        try:
            info = _quarantine_invalid_answer(store, raw=raw, payload=payload,
                                              error=str(error), source=source)
        except (OSError, ValidationError) as quarantine_error:
            raise ValidationError(
                f"{error}\nКарантин не выполнен ({quarantine_error}); исходный файл оставлен на месте."
            ) from exc
        if info is None:  # пауза/blocked: отказ не о содержимом ответа — файл не трогаем
            raise
        raise ValidationError(f"{error}\n{_invalid_answer_note(info)}") from exc
    if result.get("applied"):
        _record_invalid_answer_corrected(store, payload)
    inbox = store.path.absolute().parent / "inbox"
    from_inbox = source is not None and source.resolve().parent == inbox.resolve()
    _publish_applied_receipt(store, source, result, move_source=from_inbox)
    # Отказ уже обработан в _quarantine_invalid_answer: карантин + .error.txt/.error.json
    # + коррекция, поэтому ответ не остаётся молча в inbox и при ручном apply (D-019).
    return result


_STEP_CONTEXT_SQL = (
    "SELECT steps.id AS step_id, steps.project_id AS project_id, steps.mission_id AS mission_id,"
    " steps.stage AS stage, steps.status AS step_status, steps.card_index AS card_index,"
    " steps.attempt AS attempt, missions.status AS mission_status, missions.paused AS paused,"
    " missions.execution_mode AS execution_mode, missions.cards_json AS cards_json"
    " FROM steps JOIN missions ON missions.id = steps.mission_id"
)


def _context_from_row(row: Any) -> dict[str, Any]:
    card_id = None
    code_change = None
    if row["card_index"] is not None:
        try:
            cards = json.loads(row["cards_json"] or "[]")
        except (TypeError, ValueError):
            cards = []
        if isinstance(cards, list) and 0 <= row["card_index"] < len(cards) \
                and isinstance(cards[row["card_index"]], dict):
            card = cards[row["card_index"]]
            card_id = card.get("id")
            code_change = bool(card["code_change"]) if "code_change" in card else None
    return {
        "step_id": row["step_id"],
        "project_id": row["project_id"],
        "mission_id": row["mission_id"],
        "stage": row["stage"],
        "step_status": row["step_status"],
        "attempt": row["attempt"],
        "card_id": card_id,
        "code_change": code_change,
        "parallel": row["execution_mode"] == process.PARALLEL_MODE,
        "paused": bool(row["paused"]) and row["mission_status"] == "active",
        "blocked": row["mission_status"] == "blocked",
    }


def _invalid_answer_context(store: Store, payload: Any) -> dict[str, Any] | None:
    """Шаг, на который претендовал ответ, либо единственный открытый шаг (D-015).

    Битый JSON и чужой ``step_id`` шага не называют — тогда коррекция выдаётся
    на единственный открытый шаг (миссия последовательная), а в параллельной
    без точного шага коррекцию некому адресовать: ответ всё равно уходит в
    карантин с причиной.
    """
    payload_step = payload.get("step_id") if isinstance(payload, dict) else None
    payload_project = payload.get("project_id") if isinstance(payload, dict) else None
    payload_mission = payload.get("mission_id") if isinstance(payload, dict) else None
    with store._read() as conn:
        row = None
        if isinstance(payload_step, str) and payload_step:
            row = conn.execute(f"{_STEP_CONTEXT_SQL} WHERE steps.id = ?", (payload_step,)).fetchone()
        if row is None:
            candidates = conn.execute(
                f"{_STEP_CONTEXT_SQL} WHERE steps.status = 'open'"
                " AND missions.status IN ('active', 'blocked') ORDER BY steps.number").fetchall()
            if isinstance(payload_mission, str) and \
                    any(item["mission_id"] == payload_mission for item in candidates):
                candidates = [item for item in candidates if item["mission_id"] == payload_mission]
            elif isinstance(payload_project, str) and \
                    any(item["project_id"] == payload_project for item in candidates):
                candidates = [item for item in candidates if item["project_id"] == payload_project]
            if len(candidates) == 1:
                row = candidates[0]
        if row is not None:
            return _context_from_row(row)
        # Шаг не определён: события привяжем к миссии/проекту из ответа, если они есть в базе.
        if isinstance(payload_mission, str):
            mission = conn.execute(
                "SELECT id, project_id, execution_mode, status, paused FROM missions WHERE id = ?",
                (payload_mission,)).fetchone()
            if mission is not None:
                return {
                    "step_id": None, "project_id": mission["project_id"], "mission_id": mission["id"],
                    "stage": None, "step_status": None, "attempt": None, "card_id": None,
                    "code_change": None,
                    "parallel": mission["execution_mode"] == process.PARALLEL_MODE,
                    "paused": bool(mission["paused"]) and mission["status"] == "active",
                    "blocked": mission["status"] == "blocked",
                }
        if isinstance(payload_project, str) and conn.execute(
                "SELECT 1 FROM projects WHERE id = ?", (payload_project,)).fetchone():
            return {
                "step_id": None, "project_id": payload_project, "mission_id": None, "stage": None,
                "step_status": None, "attempt": None, "card_id": None, "code_change": None,
                "parallel": False, "paused": False, "blocked": False,
            }
    return None


def _invalid_answer_note(info: dict[str, Any]) -> str:
    """Одна строка для подателя и владельца: куда ушёл ответ и где коррекция."""
    parts = [f"ответ в карантине rejected/: {info['quarantined_file']}; "
             f"машинная причина: {info['error_json']}"]
    if info["correction_file"]:
        parts.append(f"исправляющий промпт: {info['correction_file']} "
                     f"(коррекция {info['correction_number']} из {INVALID_ANSWER_MAX_CORRECTIONS}, "
                     "попытка не потрачена)")
    if info["paused"]:
        parts.append("шаг поставлен на паузу с эскалацией владельцу")
    return " ".join(parts) + "."


def _quarantine_invalid_answer(store: Store, *, raw: str, payload: Any, error: str,
                               source: Path | None, rejected_dir: Path | None = None) -> dict[str, Any] | None:
    """Невалидный ответ: rejected/ с машинной причиной и коррекция подателю (D-015).

    Возвращает сведения для сообщения либо ``None``, когда отказ вызван паузой
    или блокировкой миссии: такой ответ не бракуется — после resume он
    применим как есть, шаг и попытка сохранены.
    """
    context = _invalid_answer_context(store, payload)
    if context is not None and (context["paused"] or context["blocked"]):
        return None
    rejected_dir = rejected_dir or store.path.absolute().parent / "rejected"
    rejected_dir.mkdir(parents=True, exist_ok=True)
    step_id = context["step_id"] if context else None
    payload_step = payload.get("step_id") if isinstance(payload, dict) else None
    known_step = step_id or (payload_step if isinstance(payload_step, str) and payload_step else None)
    expected_type = None
    if context is not None and context["stage"]:
        expected_type = process.EXPECTED_ANSWER.get(context["stage"])
    if expected_type is None and isinstance(payload, dict) and payload.get("type") in ANSWER_TYPES:
        expected_type = payload["type"]
    allowed_fields = answer_allowed_fields(
        expected_type, code_change=context["code_change"] if context else None,
        parallel=bool(context and context["parallel"])) if expected_type else []
    expected_filename = answer_file_name(known_step) if known_step else None
    first_error = error.splitlines()[0] if error.splitlines() else error

    correction_number = None
    correction_path = None
    paused_after = False
    if context is not None and step_id and context["step_status"] == "open":
        with store._read() as conn:
            issued = len(_correction_ids(conn, step_id))
        if issued + 1 > INVALID_ANSWER_MAX_CORRECTIONS:
            paused_after = True  # лимит исчерпан: коррекции больше нет, сразу пауза+эскалация
        else:
            correction_number = issued + 1
            paused_after = correction_number == INVALID_ANSWER_MAX_CORRECTIONS
            outbox = store.path.absolute().parent / "outbox"
            outbox.mkdir(parents=True, exist_ok=True)
            correction_path = _unique_path(outbox, f"correction-{step_id}-{correction_number}.txt")
            _save(build_correction_prompt(
                step_id=step_id, project_id=context["project_id"], mission_id=context["mission_id"],
                card_id=context["card_id"], attempt=context["attempt"], expected_type=expected_type,
                expected_filename=expected_filename, allowed_fields=allowed_fields, error_text=error,
                correction_number=correction_number,
                max_corrections=INVALID_ANSWER_MAX_CORRECTIONS, paused_after=paused_after),
                str(correction_path), prefix="correction")

    source_name = source.name if source else (expected_filename or "answer-unknown.json")
    destination = _unique_path(rejected_dir, source_name)
    reason = {
        "reason": first_error,
        "error": error,
        "expected_filename": expected_filename,
        "expected_type": expected_type,
        "allowed_fields": allowed_fields,
        "step_id": known_step,
        "source_file": source_name,
        "quarantined_file": destination.name,
        "correction_number": correction_number,
        "max_corrections": INVALID_ANSWER_MAX_CORRECTIONS,
        "correction_file": correction_path.name if correction_path else None,
        "attempt_consumed": False,
        "paused_after_correction": paused_after,
        "escalation": "owner" if paused_after else None,
    }
    suffix = [
        f"Машинно-читаемая причина: {destination.stem}.error.json",
        f"Ожидаемое имя файла: {expected_filename or '—'}",
        f"Ожидаемый тип ответа: {expected_type or '—'}",
        f"Допустимые поля: {', '.join(allowed_fields) or '—'}",
        f"Шаг: {known_step or '—'}",
        "Коррекция: " + (f"{correction_number} из {INVALID_ANSWER_MAX_CORRECTIONS}"
                         f" ({correction_path.name})" if correction_path else "не выдавалась"),
    ]
    if correction_path:
        suffix.append("Попытка не потрачена: шаг остаётся открытым.")
    _save(error.rstrip() + "\n\n" + "\n".join(suffix),
          str(rejected_dir / f"{destination.stem}.error.txt"), prefix="error")
    _save(json.dumps(reason, ensure_ascii=False, indent=2),
          str(rejected_dir / f"{destination.stem}.error.json"), prefix="error")
    if source is not None:
        _move_without_overwrite(source, destination)
    else:
        _save(raw, str(destination), prefix="answer")

    if context is not None and context["project_id"] and context["mission_id"]:
        # answer_step_id ссылается на answers(step_id): у открытого (или уже
        # закрытого чужим ответом) шага сослаться на него нельзя, поэтому шаг
        # назван в details; событие видно в истории проекта.
        with store._write() as conn:
            _add_event(conn, context["project_id"], context["mission_id"], "invalid_answer_detected",
                       context["stage"], context["stage"],
                       {"reason": first_error, "source_file": source_name,
                        "expected_filename": expected_filename, "expected_type": expected_type,
                        "allowed_fields": allowed_fields, "step_id": known_step,
                        "correction_number": correction_number,
                        "max_corrections": INVALID_ANSWER_MAX_CORRECTIONS,
                        "attempt_consumed": False})
            if correction_path:
                _add_event(conn, context["project_id"], context["mission_id"], "correction_issued",
                           context["stage"], context["stage"],
                           {"correction_number": correction_number,
                            "max_corrections": INVALID_ANSWER_MAX_CORRECTIONS,
                            "correction_file": correction_path.name, "step_id": step_id,
                            "expected_filename": expected_filename, "allowed_fields": allowed_fields,
                            "attempt_consumed": False, "paused_after_correction": paused_after,
                            "escalation": "owner" if paused_after else None})
    if paused_after and context is not None:
        try:
            store.pause(context["project_id"])
        except OrchestratorError:
            pass  # уже на паузе (гонка): эскалация уже записана событиями выше
    return {
        "quarantined_file": str(destination),
        "error_json": str(rejected_dir / f"{destination.stem}.error.json"),
        "correction_file": str(correction_path) if correction_path else None,
        "correction_number": correction_number,
        "paused": paused_after,
        "step_id": known_step,
    }


def _correction_ids(conn: Any, step_id: str) -> list[int]:
    """События correction_issued шага в порядке журнала.

    ``answer_step_id`` у них пуст (FK на answers, а ответа ещё нет), поэтому
    шаг берётся из ``details``.
    """
    ids = []
    for row in conn.execute(
            "SELECT id, details_json FROM events WHERE event_type = 'correction_issued' ORDER BY id"):
        try:
            details = json.loads(row["details_json"])
        except (TypeError, ValueError):
            continue
        if isinstance(details, dict) and details.get("step_id") == step_id:
            ids.append(row["id"])
    return ids


def _record_invalid_answer_corrected(store: Store, payload: Any) -> None:
    """После применённого исправления — событие ``invalid_answer_corrected`` (D-015).

    Применённый ответ уже в базе: сбой записи этого события не должен
    превращать успех в отказ, поэтому исключение здесь только глушится.
    """
    step_id = payload.get("step_id") if isinstance(payload, dict) else None
    if not isinstance(step_id, str) or not step_id:
        return
    try:
        with store._write() as conn:
            row = conn.execute(
                "SELECT project_id, mission_id, stage FROM steps WHERE id = ?", (step_id,)).fetchone()
            if row is None:
                return
            correction_ids = _correction_ids(conn, step_id)
            if not correction_ids:
                return
            last_corrected = conn.execute(
                "SELECT MAX(id) FROM events WHERE event_type = 'invalid_answer_corrected'"
                " AND answer_step_id = ?", (step_id,)).fetchone()[0]
            if last_corrected is not None and last_corrected > correction_ids[-1]:
                return
            corrections = len(correction_ids)
            _add_event(conn, row["project_id"], row["mission_id"], "invalid_answer_corrected",
                       row["stage"], row["stage"],
                       {"corrections": corrections, "step_id": step_id}, answer_step_id=step_id)
    except Exception:
        return


def _report(store: Store, args: argparse.Namespace, path: Path) -> dict[str, Any]:
    """Отчёт владельцу рядом с базой — по запросу (card-4).

    Отчёт только читает: он не открывает шагов и не меняет базу, поэтому
    повтор команды безопасен и обновляет тот же файл.
    """
    project_id = store.get_selected_project_id() if args.project is None else args.project
    if project_id is None:
        raise ValidationError("Проект не выбран. Укажите --project <id> или выполните project-select <id>.")
    return report.write(store, project_id, path, out=args.out)


def _with_report(store: Store, result: Any, *, force: bool = False) -> Any:
    """Добавить к результату путь отчёта (или причину, почему он не записан).

    ``force`` — для переходов, чей ответ не помечен ``applied`` (stop:
    миссия остановлена, отчёт пишется как после приёмки), но которые тоже
    заканчивают миссию.
    """
    if not isinstance(result, dict) or not (force or result.get("applied")):
        return result
    return {**result, **_report_after_finish(store, result.get("project_id"))}


def _report_after_finish(store: Store, project_id: str | None, *,
                         mission_id: str | None = None, phase_id: str | None = None) -> dict[str, str]:
    """Отчёт рядом с базой после завершения миссии или фазы — либо причина, почему нет.

    Результат: ``{"report": путь}`` при записи, ``{"report_note": текст}`` при
    отказе записи или когда отчёт не записан по понятной причине (в фазе не было
    миссий; ответ относится к миссии, которой уже сменила следующая). Идущая
    миссия без этих причин молча не отчитывается: владелец смотрит её командой
    status, а отчёт пишется по завершении (D-1). Сбой записи не отменяет
    применённый ответ, поэтому здесь он не становится отказом перехода.
    """
    if not project_id:
        return {}
    try:
        if phase_id is not None:
            with store._read() as conn:
                count = conn.execute("SELECT COUNT(*) FROM missions WHERE project_id = ? AND phase_id = ?",
                                     (project_id, phase_id)).fetchone()[0]
            if count == 0:
                return {"report_note": f"отчёт не записан: в фазе {phase_id} не было миссий."}
        mission = store.status(project_id).get("mission")
        if mission_id and mission and mission.get("mission_id") != mission_id:
            return {"report_note": (f"отчёт по миссии {mission_id} не записан: уже идёт следующая миссия "
                                    f"{mission.get('mission_id')}; отчёт по ней пишется после её завершения "
                                    "или командой report.")}
        if not report.due(mission):
            return {}
        return {"report": report.write(store, project_id, store.path)["saved"]}
    except (OrchestratorError, OSError) as exc:
        return {"report_note": f"отчёт не записан: {exc}"}


def watch_loop(store: Store, db_path: Path, interval: float) -> str:
    """Дежурная приёмка: опрос inbox рядом с базой до Ctrl+C, SIGTERM или паузы миссии.

    Применённый ответ уходит в соседнюю applied/ с файлом результата, отклонённый —
    в rejected/ с точной ошибкой (текст и машинный JSON: ожидаемое имя файла,
    допустимые поля), а подателю выдаётся исправляющий промпт на тот же открытый
    шаг без траты попытки (D-015, не более трёх коррекций — дальше пауза);
    повтор уже применённого ответа отмечает duplicate и второй раз не
    применяется (как apply). В паузе приёмка не работает:
    watch останавливается сам, файлы остаются в inbox до resume и нового запуска.
    """
    if not math.isfinite(interval) or interval <= 0:
        raise ValidationError("interval: укажите положительное число секунд между проверками inbox.")
    previous = {}
    if threading.current_thread() is threading.main_thread():
        handled = [signal.SIGTERM]
        if hasattr(signal, "SIGBREAK"):  # Windows: управляемый Ctrl+Break от другого процесса.
            handled.append(signal.SIGBREAK)
        for number in handled:
            handler = signal.getsignal(number)
            if handler is not None:  # Неизвестный Python обработчик нельзя восстановить.
                previous[number] = handler
    try:
        for number in previous:
            signal.signal(number, signal.default_int_handler)
        base = db_path.absolute().parent
        inbox, applied, rejected = base / "inbox", base / "applied", base / "rejected"
        for directory in (inbox, applied, rejected):
            try:
                directory.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise ValidationError(f"Не удалось создать папку {directory}: {exc.strerror or exc}.") from exc
        print(f"Watch: inbox {inbox}; применённые — {applied}, отклонённые — {rejected}. "
              "Остановка — Ctrl+C.", flush=True)
        while True:
            if store.has_paused_mission():
                return "Миссия приостановлена: watch остановлен, приёмка в паузе не работает."
            for message in process_inbox_once(store, inbox):
                print(message, flush=True)
            time.sleep(interval)
    except KeyboardInterrupt:
        return "Watch остановлен (Ctrl+C)."
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def process_inbox_once(store: Store, inbox: Path) -> list[str]:
    """Один проход по inbox: каждый файл — как apply, результат — файлом рядом с обработанным.

    Папки applied/ и rejected/ — соседи inbox. Нет папки или файлов — просто пустой
    список, без ошибок. В паузе ничего не обрабатывается.
    """
    applied, rejected = inbox.parent / "applied", inbox.parent / "rejected"
    for directory in (inbox, applied, rejected):
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ValidationError(f"Не удалось создать папку {directory}: {exc.strerror or exc}.") from exc
    if store.has_paused_mission():
        return []
    messages = []
    for path in sorted(inbox.iterdir()):
        if not path.is_file():
            continue
        try:
            messages.append(_process_answer_file(store, path, applied, rejected))
        except (OSError, ValidationError) as exc:
            # Сбой записи результата/переноса не должен останавливать дежурство или
            # терять ответ: файл остаётся в inbox и будет разобран следующим проходом.
            messages.append(f"{path.name}: ошибка обработки ({exc}); файл оставлен в inbox для повторной попытки.")
    return messages


def _process_answer_file(store: Store, path: Path, applied: Path, rejected: Path) -> str:
    """Применить один файл из inbox ровно как apply; исходник уходит в applied/ или rejected/."""
    raw = ""
    payload = None
    try:
        raw = _read_file(str(path))
        payload = parse_agent_answer(raw)
    except ValidationError as exc:
        return _reject_invalid_answer(store, path, rejected, raw, payload,
                                      str(add_error_context(raw, exc)))
    if isinstance(payload, dict) and payload.get("type") == "rehearsal_result":
        try:
            recorded = _record_rehearsal_result(store, payload)
        except _StartGateRefused as exc:
            return (f"{path.name}: репетиция не записана ({exc}); "
                    "файл оставлен в inbox для повторной попытки.")
        except (ConcurrencyError, UnconfirmedWriteError) as exc:
            # Замечание 8: занятая база не останавливает watch — файл остаётся в inbox.
            return f"{path.name}: репетиция не записана ({exc}); файл оставлен в inbox для повторной попытки."
        except ValidationError as exc:
            # Ошибка формата записи — карантин с причиной (D-015), файл уходит из inbox.
            return _reject_invalid_answer(store, path, rejected, raw, payload,
                                          str(add_error_context(raw, exc)))
        _publish_applied_receipt(store, path, recorded, applied=applied, move_source=True)
        return f"{path.name}: репетиция B0 записана для миссии {recorded['mission_id']}."
    try:
        # Те же гейты старта B0, что у apply: отказ — не карантин, файл остаётся
        # в inbox до записи репетиции/новой миссии оператором.
        _require_plan_revision_budget(store, payload)
        _require_rehearsal_before_first_result(store, payload)
        result = store.apply_result(payload)
    except (_StartGateRefused, process.StartRefused) as exc:
        return f"{path.name}: не применён ({exc}); файл оставлен в inbox для повторной попытки."
    except (ConcurrencyError, UnconfirmedWriteError) as exc:
        # Исход перехода неизвестен или база временно занята: файл не отклоняем
        # окончательно, следующий проход повторит попытку.
        return f"{path.name}: не применён ({exc}); файл оставлен в inbox для повторной попытки."
    except OrchestratorError as exc:
        error = add_error_context(raw, exc) if isinstance(exc, ValidationError) else exc
        return _reject_invalid_answer(store, path, rejected, raw, payload, str(error))
    if result.get("applied"):
        _record_invalid_answer_corrected(store, payload)
    _publish_applied_receipt(store, path, result, applied=applied, move_source=True)
    if result.get("duplicate"):
        return f"{path.name}: повтор уже применённого ответа (duplicate), повторно не применён."
    outcome = _report_after_finish(store, result.get("project_id"), mission_id=payload.get("mission_id"))
    if "report" in outcome:
        note = f" Отчёт рядом с базой обновлён: {outcome['report']}."
    else:
        note = f" {outcome['report_note']}" if "report_note" in outcome else ""
    return f"{path.name}: применён к шагу {result.get('step_id', payload.get('step_id'))}.{note}"


def _publish_applied_receipt(store: Store, source: Path | None, result: Any,
                             *, applied: Path | None = None,
                             move_source: bool = False) -> Path:
    """Квитанция успешной приёмки: applied/<имя>.result.json рядом с ответом.

    Единый путь для ручного ``apply`` и ``watch`` (D-019): принятому ответу
    всегда соответствует файл результата, существующие имена не затираются.
    Файл из ``inbox`` переносится в ``applied/`` (вручную или watch), чтобы
    ответ не оставался молча в inbox; файл вне inbox у подателя не трогается.
    """
    base = store.path.absolute().parent
    applied = applied or base / "applied"
    applied.mkdir(parents=True, exist_ok=True)
    name = source.name if source is not None else "answer.json"
    if move_source and source is not None and source.is_file():
        destination = _unique_path(applied, source.name)
        stem = destination.stem
    else:
        destination = None
        stem = Path(name).stem
    # Подбор свободного имени обязан пережить гонку параллельных apply:
    # проверка exists() и публикация _save не атомарны, и проигравший гонку
    # процесс (дубль того же ответа) иначе получал отказ rc=2 уже после
    # успешной приёмки — это и падало на Windows в competing-процессах.
    data = json.dumps(result, ensure_ascii=False, indent=2)
    candidate = applied / f"{stem}.result.json"
    counter = 2
    for _attempt in range(100):
        while candidate.exists():
            candidate = applied / f"{stem}-{counter}.result.json"
            counter += 1
        try:
            _save(data, str(candidate), prefix="result")
            break
        except ValidationError:
            if not candidate.exists():
                raise
            candidate = applied / f"{stem}-{counter}.result.json"
            counter += 1
    else:
        raise ValidationError(
            f"Не удалось подобрать свободное имя квитанции для {name}: "
            "параллельные процессы заняли все кандидаты.")
    if destination is not None:
        _move_without_overwrite(source, destination)
    return candidate


def _reject_invalid_answer(store: Store, path: Path, rejected: Path, raw: str, payload: Any,
                           error_text: str) -> str:
    """Отклонённый ответ: карантин rejected/ с машинной причиной и коррекция подателю (D-015)."""
    info = _quarantine_invalid_answer(store, raw=raw, payload=payload, error=error_text,
                                     source=path, rejected_dir=rejected)
    first = error_text.splitlines()[0] if error_text.splitlines() else error_text
    if info is None:  # пауза/blocked посреди прохода: файл остаётся в inbox до resume
        return f"{path.name}: не применён ({first}); файл оставлен в inbox для повторной попытки."
    return f"{path.name}: отклонён — {first} {_invalid_answer_note(info)}"


def _unique_path(directory: Path, name: str) -> Path:
    """Свободный путь в папке: существующий файл никогда не заменяется."""
    candidate = directory / name
    counter = 2
    while candidate.exists():
        candidate = directory / f"{Path(name).stem}-{counter}{Path(name).suffix}"
        counter += 1
    return candidate


def _move_without_overwrite(source: Path, destination: Path) -> None:
    """Перенести файл, не затирая чужой: publish отказывает занятому имени сам."""
    if publish(source, destination):
        if os.name != "nt":  # На Windows rename уже убрал исходное имя; на POSIX осталась ссылка.
            os.remove(source)
        return
    # Проверка свободного имени не защищает от гонки: replace мог бы затереть чужой файл.
    raise OSError("Перенос без перезаписи невозможен: на этом диске нет жёстких ссылок.")


def _inventory(data: dict[str, Any]) -> str:
    """Компактная сводка inventory: запись — одна строка, без вложенного JSON."""
    project, issues, feedback = data["project"], data["security_issues"], data["tool_feedback"]
    if not issues and not feedback:
        return f"Открытых критичных проблем и наблюдений нет: проект {project['id']}."
    lines = [f"Открытые критичные проблемы и наблюдения: проект {project['id']}"]
    if issues:
        lines.append(f"Проблемы ({len(issues)}):")
        for issue in issues:
            opened = f"открыто шагом {issue['opened_step_id']}, миссия {issue['mission_id']}"
            if issue["card_id"]:
                opened += f", карточка {issue['card_id']}"
            line = (f"- {issue['id']} [{issue['status']}] concerns={issue['concerns']}; {opened}: "
                    f"{issue['description']}")
            if issue["basis"]:
                line += f"; основание: {issue['basis']}"
            lines.append(line + f"; закроет: {issue['closes']}")
    else:
        lines.append("Проблемы: открытых нет.")
    if feedback:
        lines.append(f"Наблюдения ({len(feedback)}):")
        for record in feedback:
            line = (f"- {record['id']} [{record['status']}] {record['severity']}; "
                    f"инструмент: {record['tool']}; ожидание: {record['expected']}; факт: {record['actual']}")
            if record["basis"]:
                line += f"; основание: {record['basis']}"
            lines.append(line + f"; закроет: {record['closes']}; следующий шаг: {record['next_action']}")
    else:
        lines.append("Наблюдения: открытых критичных нет.")
    return "\n".join(lines)


def _history(store: Store, project_id: str, args: argparse.Namespace) -> Any:
    if args.step is not None:
        return store.step_history(project_id, args.step, for_auditor=args.for_auditor)
    if args.issue is not None:
        return store.issue_history(project_id, args.issue, for_auditor=args.for_auditor)
    return store.history(project_id, args.limit, for_auditor=args.for_auditor)


def _read_answer(args: argparse.Namespace) -> str:
    if args.json is not None:
        return args.json
    if args.file is not None:
        return _read_file(args.file)
    if sys.stdin is None or sys.stdin.isatty():
        raise ValidationError("Нет ответа. Укажите --file <путь> к файлу с JSON.")
    text = decode_text(sys.stdin.buffer.read(MAX_INPUT_BYTES + 1), "stdin")
    if "???" in text and text.isascii():
        # Конвейер Windows PowerShell 5.1 молча заменяет кириллицу вопросительными знаками.
        raise ValidationError("stdin: похоже, оболочка заменила буквы на «?». Передайте файл через --file.")
    return text


def _read_file(name: str) -> str:
    try:
        with open(name, "rb") as file:
            raw = file.read(MAX_INPUT_BYTES + 1)
    except OSError as exc:
        raise ValidationError(f"Не удалось прочитать файл {name}: {exc.strerror or exc}.") from exc
    return decode_text(raw, name)


def _saved_bytes(text: str) -> bytes:
    """Текст файла так, как его пишет _save: с BOM кириллицу в файле правильно
    узнаёт и Windows PowerShell 5.1."""
    encoding = "utf-8-sig" if os.name == "nt" else "utf-8"
    return f"{text.rstrip()}\n".replace("\n", os.linesep).encode(encoding)


def _save(text: str, name: str, *, prefix: str = "prompt") -> dict[str, str]:
    """Создать новый файл целиком: прерванная запись не оставит под этим именем обрывок.

    Данные пишутся в черновик рядом. О черновике, который остался, владелец узнаёт при любом исходе —
    кроме одного: если процесс убьют, сказать об этом будет некому.
    """
    return _save_bytes(_saved_bytes(text), name, prefix=prefix)


def _save_bytes(data: bytes, name: str, *, prefix: str = "prompt") -> dict[str, str]:
    """Как ``_save``, но с готовыми байтами: используется для частей промпта и манифеста."""
    draft = os.path.join(os.path.dirname(name), f"{prefix}-{uuid.uuid4().hex}.partial")
    try:
        file = open(draft, "xb")
    except OSError as exc:
        raise ValidationError(f"Не удалось сохранить {name}: {exc.strerror or exc}.") from exc
    stopped: ValidationError | KeyboardInterrupt | None = None
    try:
        _write_and_publish(file, draft, name, data)
    except (ValidationError, KeyboardInterrupt) as exc:
        stopped = exc
    try:
        left = _discard(draft, name, data)
    except KeyboardInterrupt:  # второй раз черновик только называем: удаление могло и прервать команду
        stopped = stopped or KeyboardInterrupt(f"Файл {name} сохранён.")
        left = _discard(draft, name, data, delete=False)
    if stopped is not None:
        raise type(stopped)(f"{stopped} {left}".strip()) from stopped
    return {"saved": name, **({"warning": left} if left else {})}


def _write_exact(path: Path, data: bytes, *, prefix: str) -> bool:
    """Записать готовые байты в ``path``, не перезаписывая чужой файл.

    ``True`` — файл уже был и совпадал байт-в-байт (повторный handoff), записывать нечего.
    Любое расхождение — явный отказ, а не молчаливая замена.
    """
    if path.exists():
        try:
            existing = path.read_bytes()
        except OSError as exc:
            raise ValidationError(f"Не удалось прочитать файл {path}: {exc.strerror or exc}.") from exc
        if existing != data:
            raise ValidationError(
                f"Файл {path} уже существует и не совпадает с готовым содержимым: он не будет "
                "перезаписан. Переименуйте или удалите его вручную и повторите handoff."
            )
        return True
    _save_bytes(data, str(path), prefix=prefix)
    return False


def _write_and_publish(file: BinaryIO, draft: str, name: str, data: bytes) -> None:
    try:
        with file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        published = publish(draft, name)
    except FileExistsError as exc:
        raise ValidationError(f"Файл {name} уже существует и не будет перезаписан. Укажите другое имя.") from exc
    except OSError as exc:
        raise ValidationError(f"Не удалось сохранить {name}: {exc.strerror or exc}.") from exc
    if not published:
        # Обходной путь — занять имя и потом заменить файл — в промежутке затёр бы чужую запись.
        raise ValidationError(
            f"Файл {name} не создан: на этом диске нет жёстких ссылок, а без них сохранение могло бы затереть "
            "чужой файл. Укажите папку на другом диске или повторите команду без --out."
        )


def _discard(draft: str, name: str, data: bytes, *, delete: bool = True) -> str:
    """Удалить черновик, если в нём только то, что записали мы. Если он остался — что сказать владельцу."""
    changed = False
    try:
        with open(draft, "rb") as file:
            changed = not data.startswith(file.read(len(data) + 1))
        if delete and not changed:
            os.remove(draft)
            return ""
        reason = "его изменила другая программа" if changed else "удаление прервали"
    except FileNotFoundError:  # в Windows черновик сам получил готовое имя
        return ""
    except OSError as exc:
        reason = f"удалить его не удалось ({exc.strerror or exc})"
    try:
        same = os.path.samefile(draft, name)
    except OSError:
        same = False
    if not same:
        risk = "Текст в нём может быть неполным или чужим: не передавайте его агенту, проверьте и удалите сами."
    elif changed:
        risk = "Это второе имя сохранённого файла, поэтому изменился и он: проверьте его, прежде чем передать агенту."
    else:
        risk = ("Это второе имя сохранённого файла: правка одного меняет и другой. Удалите черновик сами, "
                "сохранённый файл останется.")
    return f"Остался черновик {draft}: {reason}. {risk}"


def _write(stream: TextIO, text: str) -> bool:
    """Вывести строку. ``False`` — вывод не удался: закрыт канал, полон диск."""
    try:
        print(text, file=stream, flush=True)
        return True
    except OSError:
        # Иначе Python повторит вывод при завершении и подменит код выхода.
        os.dup2(os.open(os.devnull, os.O_WRONLY), stream.fileno())
        return False


if __name__ == "__main__":
    raise SystemExit(main())
