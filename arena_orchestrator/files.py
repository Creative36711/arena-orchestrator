"""Файлы, которые получают готовое имя только целиком и никогда не заменяют чужие."""

from __future__ import annotations

import errno
import hashlib
import os
from contextlib import suppress
from pathlib import Path

_NO_HARD_LINKS = (errno.EPERM, errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP)


def publish(draft: str | Path, name: str | Path) -> bool:
    """Дать черновику имя, если оно свободно, — одним действием системы, которое не может затереть чужой файл.

    ``False`` — на этом диске нет жёстких ссылок, имя не занято. В Linux и macOS у файла после этого два
    имени; удаляет черновик тот, кто его создал.
    """
    if os.name == "nt":
        os.rename(draft, name)  # в Windows rename отказывает, если файл уже есть
        return True
    try:
        os.link(draft, name)
    except OSError as exc:
        if exc.errno not in _NO_HARD_LINKS:
            raise
        return False
    return True


def can_publish(probe: Path) -> bool:
    """Узнать заранее, сработает ли ``publish`` в этой папке, на пустом файле с именем ``probe``.

    Удаляется только то, что создано здесь же. Если удалить не удалось, пустой файл остаётся.
    """
    if os.name == "nt":
        return True
    second = probe.with_name(f"{probe.name}-2")
    with open(probe, "xb"):
        pass
    try:
        if not publish(probe, second):
            return False
        with suppress(OSError):
            os.remove(second)
        return True
    finally:
        with suppress(OSError):
            os.remove(probe)


# Протокол доставки промптов (D-013): короткий промпт идёт одним файлом, длинный
# режется на упорядоченные части не длиннее PROMPT_PART_CHARS символов, к ним
# кладётся manifest.json с размерами и SHA256 частей и целого файла.
#
# Размер части считается не только в символах исходного текста, но и в
# транспортном размере для удалённого чтения (D-020, recovery v4): коннектор
# отдаёт текст JSON-поток, кириллица в нём превращается в \uXXXX — шесть
# символов на один исходный, плюс экранирование кавычек, обратных слешей и
# переводов строк. Часть в 3500 кириллических символов так раздувается
# примерно до 21000–24500 символов и не помещается в один надёжный ответ
# коннектора (репетиция на живом мосту: часть 3500 пришла с обрезанной
# серединой, часть 1200 — целиком). Поэтому порог части — 1200 символов:
# даже сплошная кириллица после JSON-экранирования даёт 7202 символа с
# кавычками обёртки, что с запасом помещается в один ответ. Требование
# «не более 3500 символов» при этом выполнено с запасом.
PROMPT_SPLIT_CHARS = 12_000
PROMPT_PART_CHARS = 1_200


def sha256_hex(data: bytes) -> str:
    """SHA-256 байтов файла — то же значение, что печатают handoff и starter."""
    return hashlib.sha256(data).hexdigest()


def split_prompt(text: str, limit: int = PROMPT_PART_CHARS) -> list[str]:
    """Разрезать текст на упорядоченные куски не длиннее ``limit`` символов.

    Склейка кусков в порядке списка — ровно ``text``: границы проходят по
    символам, без переносов и перестановок.
    """
    if limit <= 0:
        raise ValueError("limit должен быть положительным")
    return [text[start:start + limit] for start in range(0, len(text), limit)]
