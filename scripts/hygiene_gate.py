#!/usr/bin/env python3
"""Скрипт-гейт гигиены репозитория с baseline-храповиком (Этап 4, card-3).

Запуск из корня репозитория:

    python scripts/hygiene_gate.py [--root PATH] [--update-baseline] [--json]

Детекторы (все работают по списку отслеживаемых файлов, `.git` не трогается):
  duplicate     — идентичное содержимое (>= 64 байт) у двух и более файлов;
  scratch       — черновые/временные имена файлов, каталоги и расширения;
  oversize      — файлы крупнее 128 КиБ;
  secret        — похожие на токены, ключи и пароли строки;
  invalid_json  — файлы `.json`, не разбирающиеся как JSON;
  orphan_doc    — файлы `.md`, нигде не упомянутые по пути или имени.

Baseline-храповик:
  `scripts/hygiene_baseline.json` держит отсортированный список идентификаторов
  уже известных находок. Новая находка (её нет в baseline) ломает гейт.
  `INITIAL_BASELINE_IDS` — зафиксированный в коде потолок храповика: baseline
  не имеет права расширяться сверх этого набора, только сжиматься по мере
  устранения находок. `--update-baseline` вычищает исчезнувшие записи, но
  отказывается добавлять новые.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

KINDS = ("duplicate", "scratch", "oversize", "secret", "invalid_json", "orphan_doc")
MAX_FILE_BYTES = 128 * 1024
MIN_DUP_BYTES = 64
BASELINE_REL = "scripts/hygiene_baseline.json"

# Потолок храповика: исходный набор известных находок. Менять его в сторону
# расширения запрещено — новые находки обязаны исправляться, а не вноситься
# в baseline. Список может только сжиматься (см. --update-baseline).
INITIAL_BASELINE_IDS = frozenset({
    "oversize:arena_orchestrator/answers.py",
    "oversize:arena_orchestrator/store.py",
})

SCRATCH_NAME = re.compile(
    r"(?i)(?:^scratch(?:\b|_)|^tmp(?:\b|_)|^temp(?:\b|_)|^debug(?:\b|_)|^junk(?:\b|_)"
    r"|^untitled(?:\b|_)|^copy[-_ ]of\b|\.(?:tmp|bak|orig|part|partial|swp|swo|log|pyc|pyo|class)$"
    r"|~$|^~\$|^\.DS_Store$)"
)
SCRATCH_DIRS = frozenset({"scratch", "tmp", "temp", "__pycache__", ".pytest_cache", ".mypy_cache"})

# Паттерны собраны так, чтобы их исходные тексты сами не совпадали с детектором.
SECRET_PATTERNS = (
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    re.compile(r"(?i)\b(?:api[_-]?key|secret|token|password)\b\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{16,}"),
)


def tracked_files(root: Path) -> list[str]:
    """Отслеживаемые git-ом файлы; вне git-репозитория — обход каталога."""
    try:
        raw = subprocess.check_output(
            ["git", "ls-files", "-z"], cwd=root, stderr=subprocess.DEVNULL
        )
    except (OSError, subprocess.CalledProcessError):
        files = []
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(root).as_posix()
            if any(part == ".git" or part in SCRATCH_DIRS for part in rel.split("/")):
                continue
            files.append(rel)
        return sorted(files)
    return sorted(name for name in raw.decode("utf-8").split("\0") if name)


def _text(raw: bytes) -> str:
    return raw.decode("utf-8-sig", errors="ignore")


def _issue(kind: str, issue_id: str, path: str, detail: str) -> dict[str, str]:
    return {"id": issue_id, "kind": kind, "path": path, "detail": detail}


def collect_issues(root: Path, files: list[str] | None = None) -> list[dict[str, str]]:
    """Найти все нарушения гигиены; идентификаторы стабильны между прогонами."""
    files = tracked_files(root) if files is None else sorted(files)
    contents: dict[str, bytes] = {}
    for rel in files:
        try:
            contents[rel] = (root / rel).read_bytes()
        except OSError:
            continue
    present = sorted(contents)
    issues: list[dict[str, str]] = []

    # 1. Дубли по содержимому (идентификатор — хеш содержимого, не путь).
    by_hash: dict[str, list[str]] = defaultdict(list)
    for rel in present:
        raw = contents[rel]
        if len(raw) >= MIN_DUP_BYTES:
            by_hash[hashlib.sha256(raw).hexdigest()].append(rel)
    for digest, paths in sorted(by_hash.items()):
        if len(paths) > 1:
            issues.append(_issue(
                "duplicate", f"duplicate:{digest[:16]}", paths[0],
                "одинаковое содержимое: " + ", ".join(paths),
            ))

    # 2-5. Именные, размерные, секретные и JSON-проверки.
    for rel in present:
        parts = rel.split("/")
        if any(part in SCRATCH_DIRS for part in parts[:-1]) or SCRATCH_NAME.search(parts[-1]):
            issues.append(_issue("scratch", f"scratch:{rel}", rel, "черновой/временный файл"))

        raw = contents[rel]
        size = len(raw)
        if size > MAX_FILE_BYTES:
            issues.append(_issue(
                "oversize", f"oversize:{rel}", rel,
                f"{size} байт > {MAX_FILE_BYTES}",
            ))

        if rel.endswith(".json"):
            try:
                json.loads(_text(raw))
            except (ValueError, UnicodeDecodeError) as exc:
                issues.append(_issue("invalid_json", f"invalid_json:{rel}", rel, str(exc)))

        for pattern in SECRET_PATTERNS:
            match = pattern.search(_text(raw))
            if match:
                line = _text(raw)[:match.start()].count("\n") + 1
                issues.append(_issue(
                    "secret", f"secret:{rel}", rel,
                    f"строка {line}: похоже на секрет ({pattern.pattern})",
                ))
                break

    # 6. Осиротевшие документы: .md, не упомянутый ни в одном другом файле.
    # Корневой README.md — индекс репозитория, ссылаться на него не на чем.
    docs = [rel for rel in present if rel.endswith(".md") and rel != "README.md"]
    corpus = {rel: _text(contents[rel]) for rel in present}
    for rel in docs:
        name = Path(rel).name
        referenced = any(
            rel in text or name in text
            for other, text in corpus.items() if other != rel
        )
        if not referenced:
            issues.append(_issue(
                "orphan_doc", f"orphan_doc:{rel}", rel,
                "документ не упомянут ни в одном другом файле",
            ))

    return sorted(issues, key=lambda item: (item["kind"], item["id"]))


def load_baseline(root: Path) -> list[str]:
    """Прочитать baseline; повреждение или расширение храповика — ошибка гейта."""
    path = root / BASELINE_REL
    if not path.is_file():
        raise ValueError(f"нет baseline-файла {BASELINE_REL}")
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(doc, dict) or doc.get("version") != 1 or not isinstance(doc.get("ids"), list):
        raise ValueError(f"{BASELINE_REL}: ожидается объект {{version: 1, ids: [...]}}")
    ids = doc["ids"]
    if not all(isinstance(item, str) and item for item in ids):
        raise ValueError(f"{BASELINE_REL}: ids должны быть непустыми строками")
    if len(ids) != len(set(ids)):
        raise ValueError(f"{BASELINE_REL}: дубликаты в ids")
    forbidden = sorted(set(ids) - INITIAL_BASELINE_IDS)
    if forbidden:
        raise ValueError(
            f"{BASELINE_REL}: baseline расширен сверх потолка храповика: {', '.join(forbidden)}"
        )
    return ids


def check(root: Path, *, files: list[str] | None = None) -> tuple[list[dict[str, str]], list[str]]:
    """Вернуть (находки, ошибки гейта). Пустой список ошибок = гейт зелёный."""
    issues = collect_issues(root, files)
    errors: list[str] = []
    try:
        baseline = set(load_baseline(root))
    except (OSError, ValueError) as exc:
        return issues, [str(exc)]
    new = sorted((item for item in issues if item["id"] not in baseline),
                 key=lambda item: item["id"])
    if new:
        lines = [f"  [{item['kind']}] {item['id']}: {item['detail']}" for item in new]
        errors.append("новые находки гигиены (нет в baseline):\n" + "\n".join(lines))
    return issues, errors


def main(argv: list[str] | None = None) -> int:
    # В Windows потоки часто используют ANSI (cp1252); русские диагностические
    # сообщения должны проходить в консоль и CI без UnicodeEncodeError.
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Гейт гигиены репозитория с baseline-храповиком")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--update-baseline", action="store_true",
                        help="только убрать из baseline исчезнувшие находки (добавление запрещено)")
    parser.add_argument("--json", action="store_true", help="выводить результат в JSON")
    args = parser.parse_args(argv)
    root = args.root.resolve()

    issues, errors = check(root)
    stale = sorted(set(load_baseline(root)) - {item["id"] for item in issues}) if not errors else []

    if args.update_baseline:
        if errors:
            print("обновление baseline отклонено: есть новые находки или повреждён baseline:",
                  file=sys.stderr)
            for error in errors:
                print(error, file=sys.stderr)
            return 1
        path = root / BASELINE_REL
        doc = {"version": 1, "ids": sorted({item["id"] for item in issues})}
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if args.json:
            print(json.dumps({"updated": True, "issues": issues}, ensure_ascii=False, indent=2))
        else:
            print(f"baseline обновлён: {len(doc['ids'])} находок (храповик: только удаление)")
        return 0

    counts = dict(Counter(item["kind"] for item in issues))
    report = {
        "ok": not errors,
        "counts": {kind: counts.get(kind, 0) for kind in KINDS},
        "issues": issues,
        "stale_baseline": stale,
        "errors": errors,
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("Гигиена: " + ", ".join(f"{kind}={report['counts'][kind]}" for kind in KINDS))
        if errors:
            for error in errors:
                print("STOP: " + error, file=sys.stderr)
        elif stale:
            print("Записи baseline устранены, можно сжать: python scripts/hygiene_gate.py --update-baseline")
        else:
            print("OK: новых находок нет, baseline не хуже предыдущего")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
