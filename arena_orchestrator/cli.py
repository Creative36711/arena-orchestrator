"""Простой CLI на стандартной библиотеке Python.

Локальный прототип: без GUI, автокопирования, сети, GitHub API, CI и моста.
Владелец вручную копирует промпт в сессию Arena и вставляет JSON-ответ
обратно в программу.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .store import ConcurrencyError, OrchestratorError, Store, default_db_path


def _print_json(obj: object) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _resolve_project(args: argparse.Namespace, store: Store) -> str:
    if getattr(args, "project", None):
        return args.project
    selected = store.get_selected_project_id()
    if selected:
        return selected
    raise OrchestratorError(
        "Проект не выбран. Укажите --project <id> или выберите проект командой project-select."
    )


def _add_project_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--project", help="id проекта (иначе используется выбранный проект)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="arena-orchestrator",
        description="Локальный прототип многопроектного оркестратора (SQLite, stdlib Python).",
    )
    parser.add_argument(
        "--db", default=None,
        help=f"Путь к SQLite-базе. По умолчанию: {default_db_path()} "
             "(или переменная окружения ORCHESTRATOR_DB).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("project-create", help="Создать проект")
    p.add_argument("--name", required=True)
    p.add_argument("--repo", required=True, help="Адрес репозитория (единственный для записи)")
    p.add_argument("--id", default=None, help="Явный id (иначе генерируется)")

    sub.add_parser("project-list", help="Список проектов")

    p = sub.add_parser("project-select", help="Выбрать проект по умолчанию")
    p.add_argument("project_id")

    p = sub.add_parser("project-show", help="Показать проект")
    p.add_argument("project_id", nargs="?", default=None)

    p = sub.add_parser("new-mission", help="Начать новую миссию (стадия: предложение Reviewer)")
    p.add_argument("--id", default=None, help="Явный id миссии (иначе генерируется)")
    _add_project_arg(p)

    p = sub.add_parser("prompt", help="Показать следующий промпт для текущей стадии")
    _add_project_arg(p)

    p = sub.add_parser("apply", help="Применить JSON-ответ агента (файл, --json или stdin)")
    p.add_argument("--file", default=None, help="Файл с JSON-ответом")
    p.add_argument("--json", default=None, help="JSON-ответ одной строкой")

    p = sub.add_parser("pause", help="Приостановить процесс проекта")
    _add_project_arg(p)

    p = sub.add_parser("resume", help="Возобновить приостановленный процесс")
    _add_project_arg(p)

    p = sub.add_parser("status", help="Состояние проекта и активной миссии")
    _add_project_arg(p)

    p = sub.add_parser("history", help="История событий проекта (новые сверху)")
    p.add_argument("--limit", type=int, default=50)
    _add_project_arg(p)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    store = Store(args.db or default_db_path())
    try:
        if args.command == "project-create":
            _print_json(store.create_project(args.name, args.repo, args.id))
        elif args.command == "project-list":
            _print_json(store.list_projects())
        elif args.command == "project-select":
            _print_json(store.select_project(args.project_id))
        elif args.command == "project-show":
            pid = args.project_id or store.get_selected_project_id()
            if not pid:
                raise OrchestratorError("Укажите id проекта или выберите его командой project-select.")
            _print_json(store.get_project(pid))
        elif args.command == "new-mission":
            _print_json(store.new_mission(_resolve_project(args, store), args.id))
        elif args.command == "prompt":
            print(store.next_prompt(_resolve_project(args, store)))
        elif args.command == "apply":
            if args.json is not None:
                raw = args.json
            elif args.file:
                raw = Path(args.file).read_text(encoding="utf-8")
            elif not sys.stdin.isatty():
                raw = sys.stdin.read()
            else:
                raise OrchestratorError("Укажите --file <path>, --json '<...>' или передайте JSON через stdin.")
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise OrchestratorError(f"Некорректный JSON: {exc}") from exc
            _print_json(store.apply_result(payload))
        elif args.command == "pause":
            _print_json(store.pause(_resolve_project(args, store)))
        elif args.command == "resume":
            _print_json(store.resume(_resolve_project(args, store)))
        elif args.command == "status":
            _print_json(store.status(_resolve_project(args, store)))
        elif args.command == "history":
            _print_json(store.history(_resolve_project(args, store), args.limit))
        else:  # pragma: no cover - argparse required=True
            raise OrchestratorError(f"Неизвестная команда: {args.command}")
        return 0
    except ConcurrencyError as exc:
        print(f"Ошибка (конфликт): {exc}", file=sys.stderr)
        return 3
    except OrchestratorError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
