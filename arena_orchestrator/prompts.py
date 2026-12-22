"""Генерация промптов для ролей Reviewer, Executor и Auditor.

Промпты — только текст для ручной вставки в сессию Arena. Программа не
делает сетевых вызовов и не доказывает личность агента по метке чата или
JSON: это самопровозглашённая роль, а не идентификация.
"""

from __future__ import annotations

import json
from typing import Any


def _criteria_block(criteria: list[str]) -> str:
    return "\n".join(f"{i}. {c}" for i, c in enumerate(criteria, start=1))


def _json_example(obj: dict[str, Any]) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2)


def mission_proposal_prompt(project: dict[str, Any], mission_id: str) -> str:
    return f"""Роль: Reviewer
Проект: {project["name"]} (id: {project["id"]})
Миссия: {mission_id}
Репозиторий для записи — единственный: {project["repo_url"]}

Предложи цель миссии и упорядоченный список карточек. У каждой карточки
должны быть проверяемые критерии: что именно можно проверить независимо,
а не общее описание намерений. Не начинай работу по карточкам — это
сделает Executor по отдельному промпту.

Ответь только одним JSON-объектом (без пояснений вокруг):

{_json_example({
    "type": "mission_proposal",
    "project_id": project["id"],
    "mission_id": mission_id,
    "goal": "Что должна дать миссия",
    "cards": [
        {
            "id": "card-1",
            "title": "Короткий заголовок",
            "description": "Что сделать",
            "criteria": ["Критерий 1", "Критерий 2"],
            "code_change": True,
        }
    ],
})}

JSON и метка чата не доказывают личность агента и независимость проверки.
"""


def executor_prompt(
    project: dict[str, Any],
    mission: dict[str, Any],
    card: dict[str, Any],
) -> str:
    sha_rule = (
        "Изменения кода: да. Включи поле \"sha\" — полный SHA-1 коммита "
        "(40 шестнадцатеричных символов). Синтаксическая проверка SHA не "
        "доказывает, что коммит существует или содержит заявленные "
        "изменения: это проверяет человек и Auditor."
        if card["code_change"]
        else "Изменения кода: нет. Поле \"sha\" должно отсутствовать или "
        "быть null."
    )
    return f"""Роль: Executor
Проект: {project["name"]} (id: {project["id"]})
Миссия: {mission["id"]}
Репозиторий для записи — единственный: {project["repo_url"]}
Карточка: {card["id"]} — {card["title"]}
Попытка: {mission["attempt"]} из 3

Выполни только эту карточку. Другие карточки и другие проекты не трогай.

Описание:
{card["description"]}

Критерии приёмки:
{_criteria_block(card["criteria"])}

{sha_rule}

Ответь только одним JSON-объектом (без пояснений вокруг):

{_json_example({
    "type": "executor_result",
    "project_id": project["id"],
    "mission_id": mission["id"],
    "card_id": card["id"],
    "attempt": mission["attempt"],
    "summary": "Краткое фактическое описание результата",
    "files_changed": ["path/to/file"],
    "sha": "0123456789abcdef0123456789abcdef01234567",
})}

Поле summary — самопровозглашённое описание исполнителя, а не доказательство.
Auditor получит критерии и SHA, но не защитные объяснения исполнителя.
"""


def auditor_prompt(
    project: dict[str, Any],
    mission: dict[str, Any],
    card: dict[str, Any],
    pending_sha: str | None,
) -> str:
    sha_block = (
        f"SHA, переданный исполнителем: {pending_sha}\n"
        f"В ответе поле \"sha\" должно быть тем же значением: {pending_sha}."
        if pending_sha
        else "SHA: не применим (карточка без изменений кода). "
        "Поле \"sha\" должно отсутствовать или быть null."
    )
    return f"""Роль: Независимый Auditor
Режим: ТОЛЬКО ЧТЕНИЕ. Запись в репозиторий запрещена.
Проект: {project["name"]} (id: {project["id"]})
Репозиторий (только чтение): {project["repo_url"]}
Миссия: {mission["id"]}
Карточка: {card["id"]} — {card["title"]}
Попытка: {mission["attempt"]} из 3

Проверь результат по критериям. Исполнительские объяснения и защитные
пояснения в этот промпт не включены и не являются доказательством.
{sha_block}

Критерии приёмки:
{_criteria_block(card["criteria"])}

Правила вердикта:
- "pass" — только если все критерии выполнены, а новых критичных проблем
  безопасности не обнаружено.
- Не игнорируй новые критичные проблемы безопасности только потому, что
  исходные критерии уже утверждены: если такая проблема есть, ставь
  "rework" или "clarification" и перечисли её в "critical_security_issues".
  При вердикте "pass" с непустым "critical_security_issues" результат
  будет отклонён программой.
- "rework" — нужен непустой список конкретных замечаний в "remarks".
  Пустой rework не считается pass и не принимается.
- "clarification" — нужен непустой "clarification_question" для Reviewer.
  Это не pass и не rework: процесс перейдёт к Reviewer и вернётся обратно.

Ответь только одним JSON-объектом (без пояснений вокруг):

{_json_example({
    "type": "auditor_result",
    "project_id": project["id"],
    "mission_id": mission["id"],
    "card_id": card["id"],
    "attempt": mission["attempt"],
    "sha": pending_sha,
    "verdict": "pass",
    "remarks": [],
    "clarification_question": None,
    "critical_security_issues": [],
})}

JSON и метка чата не доказывают личность агента и его независимость от
исполнителя. Фактическое выполнение проверок подтверждает только сам
Auditor и владелец; программа проверяет лишь формат, идентификаторы и
совпадение SHA.
"""


def clarification_prompt(
    project: dict[str, Any],
    mission: dict[str, Any],
    card: dict[str, Any],
    question: str,
) -> str:
    return f"""Роль: Reviewer
Проект: {project["name"]} (id: {project["id"]})
Миссия: {mission["id"]}
Репозиторий — единственный (только чтение, без изменений кода): {project["repo_url"]}

Auditor запросил разъяснение по карточке {card["id"]} — {card["title"]}
(попытка {mission["attempt"]} из 3). Это не pass и не rework.

Вопрос Auditor:
{question}

Критерии карточки:
{_criteria_block(card["criteria"])}

Ответь только одним JSON-объектом (без пояснений вокруг):

{_json_example({
    "type": "clarification_answer",
    "project_id": project["id"],
    "mission_id": mission["id"],
    "card_id": card["id"],
    "attempt": mission["attempt"],
    "answer": "Разъяснение по критериям",
})}
"""


def final_acceptance_prompt(
    project: dict[str, Any],
    mission: dict[str, Any],
) -> str:
    accepted = mission.get("accepted_cards") or []
    lines = []
    for entry in accepted:
        sha = entry.get("sha") or "без SHA"
        lines.append(f"- {entry['card_id']} (попытка {entry['attempt']}, SHA: {sha})")
    accepted_block = "\n".join(lines) if lines else "- (нет принятых карточек)"
    return f"""Роль: Reviewer
Проект: {project["name"]} (id: {project["id"]})
Миссия: {mission["id"]}
Репозиторий — единственный (только чтение, без изменений кода): {project["repo_url"]}

Все карточки миссии приняты Auditor. Цель миссии:
{mission.get("goal") or ""}

Принятые карточки:
{accepted_block}

Дай итоговую приёмку миссии. При решении "reject" нужен непустой список
замечаний в "remarks"; процесс остановится и будет ждать решения владельца,
а не начнёт следующую миссию автоматически.

Ответь только одним JSON-объектом (без пояснений вокруг):

{_json_example({
    "type": "final_acceptance",
    "project_id": project["id"],
    "mission_id": mission["id"],
    "decision": "accept",
    "remarks": [],
})}
"""
