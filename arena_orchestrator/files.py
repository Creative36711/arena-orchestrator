"""Файлы, которые получают готовое имя только целиком и никогда не заменяют чужие."""

from __future__ import annotations

import errno
import hashlib
import os
from collections.abc import Sequence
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

# Запасной путь удалённого чтения (D-022): файл читается окнами с offset/len
# в символах, окно не длиннее 3000 символов (кириллица в JSON-потоке после
# экранирования даёт до 18000 символов и помещается в один ответ моста).
# Репетиция такого чтения укладывается в REMOTE_READ_MAX_REQUESTS запросов,
# считая проверку файла первым запросом.
REMOTE_WINDOW_CHARS = 3_000
REMOTE_READ_MAX_REQUESTS = 10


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


def _valid_window_chars(window_chars: int) -> int:
    if (isinstance(window_chars, bool) or not isinstance(window_chars, int)
            or not 1 <= window_chars <= REMOTE_WINDOW_CHARS):
        raise ValueError(f"размер окна должен быть от 1 до {REMOTE_WINDOW_CHARS} символов")
    return window_chars


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def split_remote_windows(text: str, window_chars: int = REMOTE_WINDOW_CHARS) -> list[tuple[int, str]]:
    """Разрезать текст на окна удалённого чтения: пары (offset в символах, chunk).

    Окно не длиннее ``REMOTE_WINDOW_CHARS`` символов (D-022); склейка окон в
    порядке offset — ровно ``text``. Размер окна больше предела не режет
    текст иначе, а отклоняется: молча укрупнённое окно не поместится в один
    ответ коннектора.
    """
    if not isinstance(text, str):
        raise ValueError("текст окон должен быть строкой")
    window_chars = _valid_window_chars(window_chars)
    return [(start, text[start:start + window_chars]) for start in range(0, len(text), window_chars)]


def assemble_remote_windows(
    windows: Sequence[tuple[int, str]],
    *,
    total_chars: int,
    size: int,
    sha256: str,
    window_chars: int = REMOTE_WINDOW_CHARS,
    max_requests: int = REMOTE_READ_MAX_REQUESTS,
    probe_requests: int = 1,
    window_sha256: Sequence[str] | None = None,
) -> str:
    """Собрать текст из окон удалённого чтения и сверить файл целиком.

    ``windows`` — пары (offset в символах, текст) в порядке чтения;
    ``probe_requests`` — запросы до окон (проверка файла: SIZE/SHA256),
    суммарно с окнами их должно быть не больше ``max_requests``.
    Необязательные ``window_sha256`` — SHA-256 каждого окна в UTF-8 со
    стороны файла, по одному на полученное окно.

    Отказ (``ValueError`` с именем окна и offset/len) в случаях: лишний
    запрос сверх бюджета, пропущенное окно (разрыв offset или недочитанный
    хвост), обрезанное или растянутое окно, несовпавшая сумма окна, а в
    конце — несовпавшие SIZE или SHA-256 целого файла. Собранное иначе не
    принимается: возврат означает, что все проверки пройдены.
    """
    window_chars = _valid_window_chars(window_chars)
    if not _is_int(total_chars) or total_chars < 0:
        raise ValueError("total_chars должен быть неотрицательным целым числом")
    if not _is_int(size) or size < 0:
        raise ValueError("size должен быть неотрицательным целым числом байт")
    if not _is_int(max_requests) or max_requests < 1:
        raise ValueError("max_requests должен быть положительным целым числом")
    if not _is_int(probe_requests) or probe_requests < 0:
        raise ValueError("probe_requests должен быть неотрицательным целым числом")
    if not isinstance(sha256, str):
        raise ValueError("sha256 целого файла должен быть строкой из 64 шестнадцатеричных символов")
    expected_sha = sha256.strip().lower()
    if len(expected_sha) != 64 or any(char not in "0123456789abcdef" for char in expected_sha):
        raise ValueError("sha256 целого файла должен быть строкой из 64 шестнадцатеричных символов")
    if isinstance(windows, (str, bytes)):
        raise ValueError("windows должен быть последовательностью пар (offset, текст), а не строкой")
    try:
        received = list(windows)
    except TypeError:
        raise ValueError("windows должен быть последовательностью пар (offset, текст)") from None
    requests = probe_requests + len(received)
    if requests > max_requests:
        raise ValueError(
            f"превышен лимит запросов: проверка файла и окна дают {requests} запросов "
            f"при лимите {max_requests}; запрос №{max_requests + 1} не выполняется")
    expected_windows_sha: list[str] = []
    if window_sha256 is not None:
        try:
            expected_windows_sha = [str(item).strip().lower() for item in window_sha256]
        except TypeError:
            raise ValueError("window_sha256 должен быть последовательностью сумм окон") from None
        if len(expected_windows_sha) != len(received):
            raise ValueError(
                f"window_sha256: ожидалось {len(received)} сумм окон, получено {len(expected_windows_sha)}")
        for number, digest in enumerate(expected_windows_sha, 1):
            if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
                raise ValueError(f"окно {number}: сумма окна должна быть 64 шестнадцатеричными символами")
    if total_chars == 0 and received:
        raise ValueError("лишнее окно: файл пустой, окон быть не должно")
    texts: list[str] = []
    expected_offset = 0
    for number, item in enumerate(received, 1):
        try:
            offset, text = item
        except (TypeError, ValueError):
            raise ValueError(f"окно {number}: ожидалась пара (offset, текст)") from None
        if not _is_int(offset) or not isinstance(text, str):
            raise ValueError(f"окно {number}: offset должен быть целым числом, текст — строкой")
        if offset != expected_offset:
            raise ValueError(
                f"окно {number}: пропущено окно — ожидался offset {expected_offset}, получен offset {offset}")
        expected_len = min(window_chars, total_chars - expected_offset)
        if len(text) != expected_len:
            raise ValueError(
                f"окно {number} (offset {offset}, len {expected_len}): длина окна не совпала "
                f"(обрезано или растянуто) — ожидалось {expected_len} символов, получено {len(text)}")
        if expected_windows_sha:
            actual_sha = sha256_hex(text.encode("utf-8"))
            if actual_sha != expected_windows_sha[number - 1]:
                raise ValueError(
                    f"окно {number} (offset {offset}, len {expected_len}): SHA256 окна не совпал — "
                    f"ожидается {expected_windows_sha[number - 1]}, фактически {actual_sha}")
        texts.append(text)
        expected_offset += len(text)
    if expected_offset != total_chars:
        raise ValueError(
            f"пропущено окно: собрано {expected_offset} из {total_chars} символов, "
            f"следующее окно с offset {expected_offset} не получено")
    joined = "".join(texts)
    payload = joined.encode("utf-8")
    if len(payload) != size:
        raise ValueError(
            f"целый файл: SIZE не совпал — ожидается {size} байт, фактически {len(payload)}")
    actual_whole_sha = sha256_hex(payload)
    if actual_whole_sha != expected_sha:
        raise ValueError(
            f"целый файл: SHA256 не совпал — ожидается {expected_sha}, фактически {actual_whole_sha}")
    return joined
