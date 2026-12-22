"""Командная строка оркестратора.

Владелец вручную копирует промпт в сессию Arena и передаёт JSON-ответ обратно
программе. Результат команды печатается в stdout, отказ — в stderr.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from contextlib import suppress
from pathlib import Path
from typing import Any, TextIO

from .database import default_db_path, initialize, migrate
from .errors import ConcurrencyError, OrchestratorError, UnconfirmedWriteError, ValidationError
from .store import Store
from .validation import MAX_INPUT_BYTES, decode_text, parse_json

EXIT_REFUSED = 2      # отказ: состояние не изменено
EXIT_BUSY = 3         # база занята: состояние не изменено, можно повторить
EXIT_NO_OUTPUT = 4    # команда выполнена, но вывести её результат не удалось
EXIT_UNCONFIRMED = 5  # сбой при завершении записи: результат неизвестен
EXIT_INTERRUPTED = 130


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
    commands.add_parser("migrate", help="обновить базу версии 0.1.0, сохранив резервную копию")

    command = commands.add_parser("project-create", help="создать проект")
    command.add_argument("--name", required=True, help="название в одну строку")
    command.add_argument("--repo", required=True, help="адрес единственного репозитория проекта")
    command.add_argument("--id", help="id проекта; без него создаётся случайный")

    commands.add_parser("project-list", help="список проектов")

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
    command.add_argument("--id", help="id миссии; без него создаётся случайный")

    command = commands.add_parser("prompt", help="показать промпт текущего шага")
    _allow_project(command)
    command.add_argument("--out", metavar="ФАЙЛ", help="сохранить промпт в новый файл UTF-8")

    command = commands.add_parser("apply", help="применить JSON-ответ агента; проект и шаг указаны в самом ответе")
    source = command.add_mutually_exclusive_group()
    source.add_argument("--file", metavar="ФАЙЛ", help="файл с ответом; без --file и --json — stdin")
    source.add_argument("--json", help="ответ одной строкой")

    _require_project(commands.add_parser("pause", help="приостановить миссию"))
    _require_project(commands.add_parser("resume", help="продолжить приостановленную миссию"))

    command = commands.add_parser("stop", help="остановить миссию; история сохранится")
    _require_project(command)
    command.add_argument("--reason", required=True, help="причина остановки")

    _allow_project(commands.add_parser("status", help="состояние проекта и миссии"))

    command = commands.add_parser("history", help="события и принятые ответы, новые сверху")
    _allow_project(command)
    command.add_argument("--limit", type=int, default=50, help="сколько событий показать (по умолчанию 50)")
    return parser


def _require_project(command: argparse.ArgumentParser) -> None:
    command.add_argument("--project", required=True, help="id проекта; выбранный проект здесь не используется")


def _allow_project(command: argparse.ArgumentParser) -> None:
    command.add_argument("--project", help="id проекта; без него — выбранный командой project-select")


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
    except KeyboardInterrupt:
        _write(sys.stderr, "Прервано. Прежде чем повторять команду, проверьте состояние: status и history.")
        return EXIT_INTERRUPTED
    text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, indent=2)
    if _write(sys.stdout, text):
        return 0
    _write(sys.stderr, "Команда выполнена, и её изменения записаны, но вывести результат не удалось. "
                       "Не повторяйте её вслепую: проверьте status и history.")
    return EXIT_NO_OUTPUT


def _run(args: argparse.Namespace) -> Any:
    # Пустой --db или --project — ошибка вызова (например, незаданная переменная), а не «по умолчанию».
    path = default_db_path() if args.db is None else Path(os.path.expanduser(args.db))
    if args.command == "init":
        return {"created": initialize(path), "database": str(path)}
    if args.command == "migrate":
        return migrate(path)

    store = Store(path)
    if args.command == "project-create":
        return store.create_project(args.name, args.repo, args.id)
    if args.command == "project-list":
        return store.list_projects()
    if args.command == "project-select":
        return store.select_project(args.project_id)
    if args.command == "new-mission":
        goal = args.goal if args.goal_file is None else _read_file(args.goal_file)
        return store.new_mission(args.project, goal, args.base_sha, args.id)
    if args.command == "apply":
        return store.apply_result(parse_json(_read_answer(args)))
    if args.command == "pause":
        return store.pause(args.project)
    if args.command == "resume":
        return store.resume(args.project)
    if args.command == "stop":
        return store.stop_mission(args.project, args.reason)

    project_id = store.get_selected_project_id() if args.project is None else args.project
    if project_id is None:
        raise ValidationError("Проект не выбран. Укажите --project <id> или выполните project-select <id>.")
    if args.command == "project-show":
        return store.get_project(project_id)
    if args.command == "status":
        return store.status(project_id)
    if args.command == "history":
        return store.history(project_id, args.limit)
    prompt = store.next_prompt(project_id)
    return prompt if args.out is None else _save_prompt(prompt, args.out)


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


def _save_prompt(prompt: str, name: str) -> dict[str, str]:
    # С BOM кириллицу в файле правильно узнаёт и Windows PowerShell 5.1.
    encoding = "utf-8-sig" if os.name == "nt" else "utf-8"
    try:
        _create_file(name, prompt, encoding)
    except FileExistsError as exc:
        raise ValidationError(f"Файл {name} уже существует и не будет перезаписан. Укажите другое имя.") from exc
    except OSError as exc:
        raise ValidationError(f"Не удалось сохранить промпт в {name}: {exc.strerror or exc}.") from exc
    return {"saved": name}


def _create_file(name: str, text: str, encoding: str) -> None:
    """Создать новый файл целиком: прерванная запись не оставит под этим именем обрывок.

    Текст пишется в черновик рядом. Если процесс убьют, останется только черновик.
    """
    draft = os.path.join(os.path.dirname(name), f"prompt-{uuid.uuid4().hex}.partial")
    file = open(draft, "x", encoding=encoding)
    try:
        with file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        _publish(draft, name)
    finally:
        with suppress(OSError):
            os.remove(draft)


def _publish(draft: str, name: str) -> None:
    """Дать черновику имя, если оно свободно. ``os.replace`` не подходит: он затёр бы чужой файл."""
    if os.name == "nt":
        os.rename(draft, name)  # в Windows rename отказывает, если файл уже есть
        return
    try:
        os.link(draft, name)
    except OSError:  # имя занято или нет жёстких ссылок, например на exFAT: занять имя самим
        open(name, "x").close()
        os.replace(draft, name)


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
