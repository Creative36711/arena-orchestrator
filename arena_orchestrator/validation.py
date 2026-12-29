"""Чтение внешнего ввода и строгая проверка отдельных значений.

Сюда попадает всё, что пришло извне: ответы агентов, файлы и аргументы
командной строки. Модуль только разбирает и отвергает: значения никогда не
выполняются как команды, SQL или URL.
"""

from __future__ import annotations

import codecs
import difflib
import json
import re
from typing import Any, Iterator

from .errors import ValidationError

MAX_INPUT_BYTES = 1024 * 1024
MAX_DEPTH = 16
MAX_INT_DIGITS = 18
# Непрерывный отрезок base64-алфавита такой длины программа не принимает: обычно так
# выглядит файл, вставленный в текст ответа (~6 КиБ байт). Порог намеренно высокий,
# чтобы обычный текст, SHA и короткие base64 под него не попадали, но проверка
# остаётся грубой: допустимый непрерывный текст такого вида она тоже отклонит, а
# другие способы кодирования не увидит.
MAX_INLINE_BASE64 = 8192
MAX_LABEL_CHARS = 32
PLACEHOLDER_PREFIX = "<<ЗАПОЛНИ"

# fullmatch, а не «$»: иначе шаблон пропускает завершающий перевод строки.
_SHA_RE = re.compile(r"[0-9a-fA-F]{40}")
_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}")
_SESSION_LABEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,%d}" % (MAX_LABEL_CHARS - 1))
_BRANCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/+-]{0,199}")
# Управляющие символы, кроме \t, \n и \r, и одиночные суррогаты: первые могут
# подменить вывод в терминале, вторые нельзя записать в UTF-8.
_BAD_CHARS_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff]")
# Файл, вложенный в ответ: непрерывный хвост base64 без пробелов и переносов.
_BASE64_RUN_RE = re.compile(r"[A-Za-z0-9+/]{%d,}={0,2}" % MAX_INLINE_BASE64)
# Контекст ПК проекта попадает в промпт агента открытым текстом: явные секреты
# (пароль в URL, «token=…», служебные слова) туда записывать нельзя.
_URL_CREDENTIAL_RE = re.compile(r"://[^/\s:@]+:[^/\s@]+@")
_SECRET_WORDS = (
    "password", "passwd", "пароль",
    "token", "токен",
    "secret", "секрет",
    "api_key", "api-key", "apikey",
    "private_key", "private key", "приватный ключ",
    "credential", "-----begin",
)


def placeholder(hint: str) -> str:
    """Заглушка шаблона. Ответ, в котором она осталась, не проходит проверку."""
    return f"{PLACEHOLDER_PREFIX}: {hint}>>"


# --- разбор ввода --------------------------------------------------------------

def decode_text(raw: bytes, source: str) -> str:
    """Прочитать UTF-8 (с BOM или без) либо UTF-16 с BOM; остальное — отказ."""
    if len(raw) > MAX_INPUT_BYTES:
        raise ValidationError(f"{source}: ввод больше допустимых {MAX_INPUT_BYTES} байт.")
    is_utf16 = raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
    try:
        text = raw.decode("utf-16" if is_utf16 else "utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValidationError(
            f"{source}: не удалось прочитать текст. Нужен UTF-8 (с BOM или без) "
            "либо UTF-16 с BOM; пересохраните файл в UTF-8."
        ) from exc
    if "\x00" in text:
        raise ValidationError(f"{source}: в тексте есть нулевые байты; пересохраните файл в UTF-8.")
    if not text.strip():
        raise ValidationError(f"{source}: ввод пуст.")
    return text


def parse_json(text: str) -> Any:
    """Разобрать ровно один JSON без повторяющихся полей и нестандартных чисел."""
    if len(text) > MAX_INPUT_BYTES:
        raise ValidationError(f"JSON больше допустимых {MAX_INPUT_BYTES} символов.")
    try:
        return json.loads(text, object_pairs_hook=_unique_keys, parse_int=_short_int,
                          parse_constant=_no_constant)
    except json.JSONDecodeError as exc:
        raise ValidationError(
            f"Некорректный JSON (строка {exc.lineno}, столбец {exc.colno}): {exc.msg}. "
            "Нужен ровно один JSON-объект, без текста и ограждения ``` вокруг него."
        ) from exc
    except RecursionError as exc:
        raise ValidationError(f"JSON вложен глубже допустимых {MAX_DEPTH} уровней.") from exc


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValidationError(f"Поле {ascii(key)} повторяется в одном JSON-объекте.")
        result[key] = value
    return result


# --- терпимый разбор ответа агента -----------------------------------------------
# parse_json выше — строгий: ровно один JSON без текста и обёртки. Чтобы агенты
# не заставляли владельца вмешиваться из-за блока ```json или короткой фразы
# перед объектом, ответ читается терпимее, но проверки содержания не ослабляются:
# несколько объектов отклоняются (не угадываем нужный), а дубли ключей, схема и
# заглушки всё так же проверяются в parse_json / check_payload.
def _scan_int(literal: str) -> int:
    # Сканирующий разбор только ищет границы объекта — значение не используется:
    # длинное число в int не превращаем (Python ограничивает длину числа),
    # строгий parse_json ниже потом отклонит его с нужным сообщением.
    return 0 if len(literal) > MAX_INT_DIGITS else int(literal)


def _scan_constant(name: str) -> None:
    # Аналогично: NaN/Infinity в сканировании пропускаем, строгий разбор отклонит.
    return None


_DECODER = json.JSONDecoder(object_pairs_hook=dict, parse_int=_scan_int, parse_constant=_scan_constant)
# Обёртка ```json (или ``` без языка) на весь ответ. Язык отличный от json —
# не тот блок, отклоняем, чтобы не читать не тот ответ.
_FENCE_RE = re.compile(
    r"\A\s*```[ \t]*([0-9A-Za-z_+#.\-]*)?[ \t]*(?:\r\n|\r|\n)(.*?)(?:\r\n|\r|\n)?[ \t]*```[ \t]*\Z",
    re.DOTALL,
)


def parse_agent_answer(text: str) -> Any:
    """Разобрать ответ агента, терпимо к обёртке ```json и короткому тексту вокруг.

    Принимается ровно один JSON-объект. Обёртка ```json снимается; перед и после
    объекта допускается короткая поясняющая фраза — она игнорируется. Если в
    ответе несколько JSON-объектов (или объект и массив), нужный не угадывается,
    ответ отклоняется. Строгие проверки — дубли ключей, нестандартные числа,
    схема и заглушки — остаются за parse_json и check_payload, поэтому не
    ослабляются.
    """
    if not isinstance(text, str):
        raise ValidationError("Ответ должен быть текстом.")
    if len(text) > MAX_INPUT_BYTES:
        raise ValidationError(f"JSON больше допустимых {MAX_INPUT_BYTES} символов.")
    body = _strip_fence(text)
    # Все верхнеуровневые JSON-значения в теле: парсим каждое, начиная со скобки.
    # Поясняющий текст между ними пропускаем; невалидный кусок запоминаем, чтобы
    # сообщить строку и столбец, но не считаем его объектом.
    spans: list[tuple[int, int, bool]] = []
    first_error: json.JSONDecodeError | None = None
    pos = 0
    length = len(body)
    while pos < length:
        while pos < length and body[pos] in " \t\r\n":
            pos += 1
        if pos >= length:
            break
        char = body[pos]
        if char not in "{[":
            # Текст вне JSON: перескакиваем к следующей возможной скобке.
            after = pos + 1
            candidates = [p for p in (body.find("{", after), body.find("[", after)) if p != -1]
            if not candidates:
                break
            pos = min(candidates)
            continue
        try:
            _, end = _DECODER.raw_decode(body, pos)
        except RecursionError as exc:
            # Слишком глубоко вложенный JSON: дальше посимвольно не перебираем
            # (это было бы долго и бессмысленно) — тот же отказ, что в parse_json.
            raise ValidationError(f"JSON вложен глубже допустимых {MAX_DEPTH} уровней.") from exc
        except json.JSONDecodeError as exc:
            if first_error is None:
                first_error = exc
            pos += 1
            continue
        except ValueError as exc:
            raise ValidationError(f"Некорректный JSON: {exc}.") from exc
        spans.append((pos, end, char == "{"))
        pos = end
    if not spans:
        if first_error is not None:
            exc = first_error
            raise ValidationError(
                f"Некорректный JSON (строка {exc.lineno}, столбец {exc.colno}): {exc.msg}."
            ) from exc
        raise ValidationError(
            "В ответе не найден JSON-объект: ожидается ровно один объект в фигурных скобках {...}."
        )
    if len(spans) > 1:
        raise ValidationError(
            "В ответе несколько JSON-объектов; ожидается ровно один. Не удалось выбрать нужный — "
            "пришлите один объект без лишнего JSON вокруг него."
        )
    start, end, is_object = spans[0]
    if not is_object:
        raise ValidationError("Ответ должен быть одним JSON-объектом, а не массивом.")
    return parse_json(body[start:end])


def _strip_fence(text: str) -> str:
    """Снять обёртку ```json с ответа целиком. Без обёртки текст возвращается как есть."""
    match = _FENCE_RE.match(text)
    if not match:
        return text
    language = match.group(1) or ""
    if language and language.lower() != "json":
        raise ValidationError(
            f"Ответ обёрнут в блок ```{language}, а ожидался блок ```json с одним JSON-объектом."
        )
    return match.group(2)


def _closest_field(name: str, allowed: list[str]) -> str | None:
    """Ближайшее похожее допустимое поле — для подсказки при опечатке, не для тихой замены."""
    matches = difflib.get_close_matches(name, allowed, n=1, cutoff=0.5)
    return matches[0] if matches else None


# --- контекст вокруг места ошибки (показывает только validate) --------------------
_LINE_COLUMN_RE = re.compile(r"строка (\d+), столбец (\d+)")
_CONTEXT_WIDTH = 100


def add_error_context(text: str, error: ValidationError) -> ValidationError:
    """Дополнить отказ коротким фрагментом текста вокруг места ошибки.

    Для синтаксических ошибок строка и столбец уже названы в сообщении разбора —
    добавляется сам фрагмент. Для ошибок схемы место ошибки — поле, названное в
    сообщении: его имя ищется в тексте ответа. Если место определить не удалось,
    ошибка возвращается без изменений. Контекст только поясняет отказ и никогда
    не должен его маскировать, поэтому любая сбойная попытка его построить
    возвращает исходную ошибку.
    """
    message = str(error)
    try:
        match = _LINE_COLUMN_RE.search(message)
        if match:
            # Строка/столбец разбора относятся к телу после снятия обёртки ```json.
            context = _error_snippet(_strip_fence(text), int(match.group(1)), int(match.group(2)))
        else:
            context = _field_error_snippet(text, message)
    except Exception:
        return error
    return ValidationError(f"{message}\n{context}") if context else error


def _error_snippet(text: str, lineno: int, colno: int) -> str:
    """Строка с ошибкой и предыдущая перед ней, с указателем столбца ошибки."""
    lines = text.splitlines()
    if not 1 <= lineno <= len(lines):
        return ""
    parts = [f"Место ошибки (строка {lineno}, столбец {colno}):"]
    for number in range(max(1, lineno - 1), lineno + 1):
        line = lines[number - 1]
        if number == lineno:
            window, caret = _context_window(line, colno - 1)
            parts.append(f"    {window}")
            parts.append(f"    {' ' * caret}^")
        else:
            parts.append(f"    {_context_window(line, 0)[0]}")
    return "\n".join(parts)


def _context_window(line: str, index: int) -> tuple[str, int]:
    """Окно шириной до _CONTEXT_WIDTH вокруг позиции index и смещение указателя в нём."""
    index = min(max(index, 0), len(line))
    if len(line) <= _CONTEXT_WIDTH:
        return line, index
    start = min(max(0, index - _CONTEXT_WIDTH // 2), len(line) - _CONTEXT_WIDTH)
    prefix = "…" if start else ""
    suffix = "…" if start + _CONTEXT_WIDTH < len(line) else ""
    return prefix + line[start:start + _CONTEXT_WIDTH] + suffix, len(prefix) + index - start


def _field_error_snippet(text: str, message: str) -> str:
    """Фрагмент вокруг поля, названного в сообщении об ошибке схемы, если оно нашлось в тексте."""
    name = _error_field_name(message)
    if not name:
        return ""
    for needle in (json.dumps(name, ensure_ascii=False), json.dumps(name)):
        index = text.find(needle)
        if index == -1:
            continue
        lineno = text.count("\n", 0, index) + 1
        colno = index - text.rfind("\n", 0, index)
        return _error_snippet(text, lineno, colno)
    return ""


def _error_field_name(message: str) -> str:
    """Имя поля из сообщения об ошибке: сначала явные формы, затем путь в начале сообщения."""
    patterns = (
        r"неизвестные поля: ([^.\n]+)",
        r"отсутствуют обязательные поля: ([^.\n]+)",
        r"Поле [«']([^»']+)[»']",
        r"в полях: ([^\n.]+)",
    )
    candidate = ""
    for pattern in patterns:
        match = re.search(pattern, message)
        if match:
            candidate = match.group(1).split(",")[0].strip()
            break
    if not candidate:
        match = re.match(r"([A-Za-z_][\w]*(?:\[\d+\])?(?:\.[A-Za-z_][\w]*(?:\[\d+\])?)*):", message)
        if not match:
            return ""
        candidate = match.group(1)
    name = re.sub(r"\[\d+\]$", "", candidate.rsplit(".", 1)[-1])
    return name if name and " " not in name else ""


def _short_int(literal: str) -> int:
    if len(literal) > MAX_INT_DIGITS:
        raise ValidationError("В JSON слишком длинное целое число.")
    return int(literal)


def _no_constant(name: str) -> Any:
    raise ValidationError(f"Значение {name} недопустимо в JSON.")


def check_payload(payload: Any) -> None:
    """Проверить весь ответ: вложенность, символы, вложенные файлы и незаполненные заглушки."""
    unfilled = []
    for path, text in _strings(payload, "", 1):
        check_characters(text, path)
        check_no_inline_file(text, path)
        if text.lstrip().startswith(PLACEHOLDER_PREFIX):
            unfilled.append(path)
    if unfilled:
        raise ValidationError(
            f"Остались незаполненные заглушки «{PLACEHOLDER_PREFIX}…» в полях: {', '.join(unfilled)}."
        )


def _strings(value: Any, path: str, depth: int) -> Iterator[tuple[str, str]]:
    if depth > MAX_DEPTH:
        raise ValidationError(f"JSON вложен глубже допустимых {MAX_DEPTH} уровней.")
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValidationError("Имена полей должны быть строками.")
            yield "имя поля", key
            yield from _strings(item, f"{path}.{key}" if path else key, depth + 1)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _strings(item, f"{path}[{index}]", depth + 1)


# --- отдельные значения ----------------------------------------------------------

def check_characters(text: str, field: str) -> None:
    bad = _BAD_CHARS_RE.search(text)
    if bad:
        raise ValidationError(f"{field}: недопустимый символ U+{ord(bad.group()):04X}")


def check_no_inline_file(text: str, field: str) -> None:
    """Ответ — это текст, а не канал передачи файлов. Отказ видит только сам ответ.

    Граница именно такая и не шире: непрерывный отрезок от ``MAX_INLINE_BASE64``
    символов алфавита base64 (``A-Z a-z 0-9 + /`` и ``=`` в конце). Поэтому она
    может отклонить и допустимый текст такого вида и длины, но не гарантирует
    обнаружения всех кодировок и способов разбиения: разбиение на куски, сжатие
    или данные в нескольких полях могут пройти незамеченными, а непрерывный hex
    сам лежит в том же алфавите и тоже отклоняется. Это не проверка отсутствия
    вложенных файлов и не защита канала.
    """
    found = _BASE64_RUN_RE.search(text)
    if found:
        raise ValidationError(
            f"{field}: непрерывная base64-подобная строка длиной {len(found.group(0))} символов — "
            "возможно, в ответ вложен файл. Оркестратор файлы не передаёт и ответы больше "
            f"{MAX_INPUT_BYTES // (1024 * 1024)} МиБ не принимает: передайте файл файловым каналом, "
            "прочитав его инструкции до передачи, и сверьте размер и SHA-256 на отправляющей и "
            "принимающей сторонах. Если это обычный текст, сократите или разбейте его. Если безопасного "
            "канала нет — остановитесь и сообщите владельцу."
        )


def require_text(value: Any, field: str) -> str:
    """Непустой текст, возможно многострочный."""
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field}: ожидается непустая строка")
    check_characters(value, field)
    return value


def require_line(value: Any, field: str) -> str:
    """Непустой текст в одну строку: он попадает в заголовки промптов."""
    text = require_text(value, field)
    if text.splitlines() != [text]:
        raise ValidationError(f"{field}: ожидается одна строка без переносов")
    return text


def require_texts(value: Any, field: str, *, allow_empty: bool) -> list[str]:
    if not isinstance(value, list) or (not value and not allow_empty):
        raise ValidationError(f"{field}: ожидается {'список' if allow_empty else 'непустой список'} строк")
    return [require_text(item, f"{field}[{index}]") for index, item in enumerate(value)]


def require_objects(value: Any, field: str, keys: set[str]) -> list[dict[str, Any]]:
    """Список объектов, у каждого из которых ровно заданные поля."""
    if not isinstance(value, list):
        raise ValidationError(f"{field}: ожидается список объектов")
    for index, item in enumerate(value):
        require_keys(item, keys, set(), f"{field}[{index}]")
    return value


def require_keys(value: Any, required: set[str], optional: set[str], where: str) -> None:
    if not isinstance(value, dict):
        raise ValidationError(f"{where}: ожидается JSON-объект")
    missing = required - value.keys()
    if missing:
        raise ValidationError(f"{where}: отсутствуют обязательные поля: {', '.join(sorted(missing))}")
    unknown = value.keys() - required - optional
    if unknown:
        allowed = sorted(required | optional)
        # Опечатку не чиним тихой заменой — только указываем допустимые поля и,
        # если похоже имя, подсказываем, какое поле, вероятно, имелось в виду.
        hint = ""
        for bad in sorted(unknown):
            close = _closest_field(bad, allowed)
            if close:
                hint += f" Поле «{bad}» похоже на допустимое «{close}»."
        raise ValidationError(
            f"{where}: неизвестные поля: {', '.join(sorted(unknown))}. "
            f"Допустимые поля: {', '.join(allowed)}.{hint}"
        )


def require_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field}: ожидается целое число")
    return value


def require_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise ValidationError(f"{field}: ожидается true или false")
    return value


def require_choice(value: Any, field: str, choices: tuple[str, ...]) -> str:
    if not isinstance(value, str) or value not in choices:
        raise ValidationError(f"{field}: ожидается одно из значений: {', '.join(choices)}")
    return value


def require_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _ID_RE.fullmatch(value):
        raise ValidationError(
            f"{field}: допустимы латинские буквы, цифры, «_» и «-», первый символ — буква или цифра, "
            "не длиннее 100 символов"
        )
    return value


def require_session_label(value: Any, field: str) -> str:
    """Короткая справочная метка агентской сессии: латинские буквы, цифры, «_» и «-»."""
    if not isinstance(value, str) or not _SESSION_LABEL_RE.fullmatch(value):
        raise ValidationError(
            f"{field}: допустимы латинские буквы, цифры, «_» и «-», первый символ — буква или цифра, "
            f"от 1 до {MAX_LABEL_CHARS} символов (например, ORC-EXE-02)"
        )
    return value


def _looks_like_secret_context(text: str) -> bool:
    lowered = text.casefold()
    return bool(_URL_CREDENTIAL_RE.search(text)) or any(word in lowered for word in _SECRET_WORDS)


def require_optional_line(value: Any, field: str) -> str | None:
    """Необязательный однострочный текст контекста ПК проекта; пустое значит «не задано».

    Значение целиком попадает в промпт агента, поэтому оно обязано быть одной
    строкой без управляющих символов и не должно выглядеть как секрет: пароли,
    токены и ключи в контексте ПК не хранятся и не показываются агентам.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError(f"{field}: ожидается строка")
    text = value.strip()
    if not text:
        return None
    require_line(text, field)
    if _looks_like_secret_context(text):
        raise ValidationError(
            f"{field}: похоже на секрет (пароль, токен или ключ). Значения контекста ПК "
            "попадают в промпт агента открытым текстом: не записывайте туда пароли, "
            "токены, ключи и другие секреты — только имя ПК, папку и способ доступа."
        )
    return text


def require_optional_text(value: Any, field: str) -> str | None:
    """Необязательный текст, в том числе длинный и многострочный; пустое снимает значение.

    Как и контекст ПК, примечание оператора попадает в промпт агента, поэтому
    проверяются управляющие символы и признаки секретов, но переносы строк
    разрешены и исходный текст сохраняется без перекодировки.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError(f"{field}: ожидается строка")
    if not value.strip():
        return None
    require_text(value, field)
    if _looks_like_secret_context(value):
        raise ValidationError(
            f"{field}: похоже на секрет (пароль, токен или ключ). Значение попадёт "
            "в промпт агента открытым текстом: не записывайте туда пароли, токены, "
            "ключи и другие секреты."
        )
    return value


def require_sha(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _SHA_RE.fullmatch(value) or set(value) == {"0"}:
        raise ValidationError(
            f"{field}: ожидается полный SHA коммита — ровно 40 шестнадцатеричных символов"
        )
    return value.lower()


def require_branch(value: Any, field: str) -> str:
    # Имя попадает в промпт аудитора, поэтому допускается только безопасный набор символов.
    if not isinstance(value, str) or not _BRANCH_RE.fullmatch(value) or ".." in value:
        raise ValidationError(f"{field}: ожидается имя ветки из латинских букв, цифр и символов . _ / + -")
    return value


def canonical_json(value: Any) -> str:
    """Канонический JSON для сравнения неизменяемых гейтов."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def phase_specification(value: Any, *, source: str = "gates file", field_prefix: str = "") -> dict[str, Any]:
    """Разобрать описание фазы без обращения к базе.

    ``source`` и ``field_prefix`` позволяют сохранить прежние сообщения CLI
    и дать ответу Reviewer точный контекст ``phase.*``.
    """
    def field(name: str) -> str:
        return f"{field_prefix}{name}"

    if isinstance(value, list):
        value = {"gates": value}
    if not isinstance(value, dict):
        raise ValidationError(f"{source}: ожидается JSON-объект с полем gates или список гейтов")
    allowed = {"id", "name", "gates", "gates_version"}
    unknown = value.keys() - allowed
    if unknown:
        raise ValidationError(
            f"{source}: неизвестные поля: {', '.join(sorted(unknown))}. "
            f"Допустимые поля: {', '.join(sorted(allowed))}.")
    if "gates" not in value:
        raise ValidationError(f"{field('gates')}: обязательное поле отсутствует; ожидался JSON-объект с gates")
    gates = value["gates"]
    if not isinstance(gates, (list, dict)):
        raise ValidationError(f"{field('gates')}: ожидается список гейтов или JSON-объект")
    try:
        gates_json = canonical_json(gates)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{field('gates')}: значение нельзя представить как JSON ({exc})") from exc
    version = require_int(value.get("gates_version", 1), field("gates_version"))
    if version < 1:
        raise ValidationError(f"{field('gates_version')}: ожидается целое число не меньше 1")
    phase_id = value.get("id")
    if phase_id is not None:
        phase_id = require_id(phase_id, field("id"))
    name = require_line(value.get("name", phase_id or f"Phase {version}"), field("name"))
    return {"id": phase_id, "name": name, "name_explicit": "name" in value, "gates": gates,
            "gates_json": gates_json, "gates_version": version}
