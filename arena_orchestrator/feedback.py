"""Необязательные наблюдения агента об инструментах.

Feedback — это данные, а не команда и не канал передачи файлов. Он сохраняется
вместе с принятым ответом; критичное наблюдение дополнительно получает запись в
существующей системе критичных проблем. Сами значения программа не проверяет:
она только требует поля, не выполняет текст и не ищет секреты.
"""

from __future__ import annotations

import json
from typing import Any

from .errors import ValidationError
from .validation import require_choice, require_keys, require_line, require_text

WISH = "wish"
CRITICAL = "critical"
SEVERITIES = (WISH, CRITICAL)

# Те же области, что и у critical_security_issues. Они нужны только для
# критичного наблюдения: обычное пожелание не создаёт проблему безопасности.
CODE, TEXT, UNCLEAR = CONCERNS = ("code", "text", "unclear")

FEEDBACK_STATUSES = ("open", "reviewed", "awaiting_owner", "resolved", "dismissed")
TRIAGE_DECISIONS = ("reviewed", "resolved", "dismissed")

_FIELDS = {"tool", "version", "expected", "actual", "basis", "severity"}


def feedback_id(step_id: str, index: int) -> str:
    """Стабильный id наблюдения внутри принятого ответа (index — с нуля)."""
    return f"fb-{step_id}-{index + 1}"


def read_tool_feedback(payload: dict[str, Any]) -> list[dict[str, str]]:
    """Разобрать необязательное ``tool_feedback`` и вернуть нормализованный список.

    Отсутствующее поле и null означают отсутствие наблюдений. Так старые
    ответы остаются валидными. В одном ответе одинаковые наблюдения не
    дублируются: это ошибка формата, а не способ потерять или продублировать
    запись при повторной передаче.
    """
    value = payload.get("tool_feedback")
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValidationError("tool_feedback: ожидается список объектов или null")
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        where = f"tool_feedback[{index}]"
        require_keys(item, _FIELDS, {"concerns"}, where)
        severity = require_choice(item["severity"], f"{where}.severity", SEVERITIES)
        normalized = {
            "tool": require_line(item["tool"], f"{where}.tool"),
            "version": require_line(item["version"], f"{where}.version"),
            "expected": require_text(item["expected"], f"{where}.expected"),
            "actual": require_text(item["actual"], f"{where}.actual"),
            "basis": require_text(item["basis"], f"{where}.basis"),
            "severity": severity,
        }
        if severity == WISH:
            if "concerns" in item:
                raise ValidationError(f"{where}.concerns: обычное пожелание не создаёт критичную проблему; "
                                      "уберите concerns или поменяйте severity на critical")
        else:
            # По умолчанию неясно: программа не угадывает, какая проверка
            # может закрыть проблему. Владелец может уточнить это issue-type.
            normalized["concerns"] = require_choice(item.get("concerns", UNCLEAR), f"{where}.concerns", CONCERNS)
        marker = json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if marker in seen:
            raise ValidationError(f"{where}: одинаковое наблюдение указано в этом ответе дважды")
        seen.add(marker)
        result.append(normalized)
    return result
