"""Форматы ответов агентов: шаблон для промпта и строгая проверка — рядом.

Шаблоны намеренно непригодны к отправке: каждое поле, которое решает или
утверждает агент, заполнено заглушкой, а ответ с заглушкой отклоняется.

Проверка здесь формальная. Она не доказывает, что агент действительно
выполнил проверки или что проблема безопасности устранена.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .errors import ValidationError
from .validation import (
    check_payload,
    placeholder,
    require_bool,
    require_branch,
    require_choice,
    require_id,
    require_int,
    require_keys,
    require_line,
    require_objects,
    require_sha,
    require_text,
    require_texts,
)

KINDS = ("mission_proposal", "executor_result", "auditor_result", "clarification_answer",
         "final_acceptance")
_ENVELOPE = {"type", "project_id", "mission_id", "step_id"}
_CARD_ENVELOPE = _ENVELOPE | {"card_id", "attempt"}
_IF_NOT_PASS = "при pass — чем подтверждено; при rework и clarification замени весь список на []"


def fingerprint(payload: dict[str, Any]) -> str:
    """Отпечаток ответа: порядок полей и пробелы в JSON значения не имеют."""
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# --- шаблоны -----------------------------------------------------------------------

def proposal_template(envelope: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "mission_proposal",
        **envelope,
        "goal": placeholder("цель миссии по запросу владельца, без расширения"),
        "cards": [{
            "id": "card-1",
            "title": placeholder("короткий заголовок в одну строку"),
            "description": placeholder("что сделать"),
            "criteria": [placeholder("проверяемый критерий")],
            "code_change": placeholder("true или false"),
        }],
    }


def executor_template(envelope: dict[str, Any], card: dict[str, Any]) -> dict[str, Any]:
    template = {
        "type": "executor_result",
        **envelope,
        "summary": placeholder("что фактически сделано"),
    }
    if card["code_change"]:
        return {
            **template,
            "files_changed": [placeholder("путь к изменённому файлу")],
            "sha": placeholder("полный SHA коммита: git rev-parse HEAD"),
            "branch": placeholder("имя рабочей ветки"),
            "pushed": placeholder("true или false — отправлена ли ветка"),
        }
    return {
        **template,
        "files_changed": [],
        "result_text": placeholder("полный текст результата"),
    }


def auditor_template(envelope: dict[str, Any], card: dict[str, Any], remark_ids: list[str],
                     open_issue_ids: list[str]) -> dict[str, Any]:
    sha = {"sha": placeholder("SHA, который ты проверил: git rev-parse HEAD")} if card["code_change"] else {}
    return {
        "type": "auditor_result",
        **envelope,
        **sha,
        "verdict": placeholder("pass, rework или clarification"),
        "criteria_results": [
            {
                "criterion": number,
                "result": placeholder("met, not_met или not_checked"),
                "basis": placeholder("какая проверка выполнена и что она показала"),
            }
            for number in range(1, len(card["criteria"]) + 1)
        ],
        "remarks": [placeholder("замечание; если замечаний нет — пустой список []")],
        "resolved_remarks": [{"id": item, "basis": placeholder(_IF_NOT_PASS)} for item in remark_ids],
        "clarification_question": placeholder("вопрос Reviewer при clarification, иначе null"),
        "critical_security_issues": [
            placeholder("новая критичная проблема; если их нет — пустой список []")
        ],
        "resolved_security_issues": [
            {"id": item, "basis": placeholder(_IF_NOT_PASS)} for item in open_issue_ids
        ],
    }


def clarification_template(envelope: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "clarification_answer",
        **envelope,
        "answer": placeholder("ответ на вопрос аудитора"),
    }


def final_template(envelope: dict[str, Any], card_ids: list[str]) -> dict[str, Any]:
    return {
        "type": "final_acceptance",
        **envelope,
        "decision": placeholder("accept или reject"),
        "card_reviews": [
            {
                "card_id": card_id,
                "result": placeholder("confirmed или not_confirmed"),
                "basis": placeholder("что проверено и чем подтверждено"),
            }
            for card_id in card_ids
        ],
        "remarks": [placeholder("замечание; если замечаний нет — пустой список []")],
        "critical_security_issues": [
            placeholder("новая критичная проблема; если их нет — пустой список []")
        ],
    }


# --- проверка ------------------------------------------------------------------------

def read_envelope(payload: Any) -> dict[str, str]:
    """Проверить общие поля и символы ответа — до любого обращения к базе."""
    if not isinstance(payload, dict):
        raise ValidationError("Ответ должен быть одним JSON-объектом.")
    if "step_id" not in payload:
        raise ValidationError(
            "step_id: обязательное поле. Возьмите ответ на текущий промпт (команда prompt): "
            "в нём указан step_id этого шага."
        )
    check_payload(payload)
    return {
        "type": require_choice(payload.get("type"), "type", KINDS),
        "project_id": require_text(payload.get("project_id"), "project_id"),
        "mission_id": require_text(payload.get("mission_id"), "mission_id"),
        "step_id": require_id(payload["step_id"], "step_id"),
    }


def read_proposal(payload: dict[str, Any]) -> dict[str, Any]:
    require_keys(payload, _ENVELOPE | {"goal", "cards"}, set(), "mission_proposal")
    goal = require_text(payload["goal"], "goal")
    raw_cards = require_objects(payload["cards"], "cards",
                                {"id", "title", "description", "criteria", "code_change"})
    if not raw_cards:
        raise ValidationError("cards: ожидается хотя бы одна карточка")
    cards = [
        {
            "id": require_id(card["id"], f"cards[{index}].id"),
            "title": require_line(card["title"], f"cards[{index}].title"),
            "description": require_text(card["description"], f"cards[{index}].description"),
            "criteria": require_texts(card["criteria"], f"cards[{index}].criteria", allow_empty=False),
            "code_change": require_bool(card["code_change"], f"cards[{index}].code_change"),
        }
        for index, card in enumerate(raw_cards)
    ]
    _require_unique([card["id"] for card in cards], "cards: id карточек")
    return {"goal": goal, "cards": cards}


def read_executor_result(payload: dict[str, Any], card: dict[str, Any], attempt: int) -> dict[str, Any]:
    require_keys(payload, _CARD_ENVELOPE | {"summary", "files_changed"},
                 {"sha", "branch", "pushed", "result_text"}, "executor_result")
    _check_card(payload, card, attempt)
    require_text(payload["summary"], "summary")
    files = require_texts(payload["files_changed"], "files_changed", allow_empty=True)
    if card["code_change"]:
        _require_absent(payload, ("result_text",),
                        "результат карточки с изменением кода — коммит, а не текст")
        if not files:
            raise ValidationError("files_changed: для карточки с изменением кода список не может быть пустым")
        return {
            "sha": require_sha(payload.get("sha"), "sha"),
            "branch": require_branch(payload.get("branch"), "branch"),
            "pushed": require_bool(payload.get("pushed"), "pushed"),
        }
    _require_absent(payload, ("sha", "branch", "pushed"),
                    "карточка не меняет код, поэтому поле должно отсутствовать или быть null")
    if files:
        raise ValidationError("files_changed: карточка не меняет код, список должен быть пустым")
    require_text(payload.get("result_text"), "result_text")
    return {"sha": None, "branch": None, "pushed": None}


def read_auditor_result(payload: dict[str, Any], card: dict[str, Any], attempt: int, *,
                        audited_sha: str | None, remark_ids: list[str],
                        open_issue_ids: list[str]) -> dict[str, Any]:
    require_keys(payload, _CARD_ENVELOPE | {"verdict", "criteria_results", "remarks", "resolved_remarks",
                                            "critical_security_issues", "resolved_security_issues"},
                 {"sha", "clarification_question"}, "auditor_result")
    _check_card(payload, card, attempt)
    if card["code_change"]:
        sha = require_sha(payload.get("sha"), "sha")
        if sha != audited_sha:
            raise ValidationError(f"sha: аудитор проверил {sha}, а на проверку передан {audited_sha}")
    else:
        _require_absent(payload, ("sha",), "карточка не меняет код, поле должно отсутствовать или быть null")

    verdict = require_choice(payload["verdict"], "verdict", ("pass", "rework", "clarification"))
    criteria = _read_criteria(payload["criteria_results"], len(card["criteria"]))
    remarks = require_texts(payload["remarks"], "remarks", allow_empty=True)
    critical = require_texts(payload["critical_security_issues"], "critical_security_issues", allow_empty=True)
    resolved_remarks = _read_confirmations(payload["resolved_remarks"], "resolved_remarks")
    resolved_issues = _read_confirmations(payload["resolved_security_issues"], "resolved_security_issues")
    question = payload.get("clarification_question")
    if verdict == "clarification":
        require_text(question, "clarification_question")
    elif question is not None:
        raise ValidationError("clarification_question: вопрос допустим только при verdict=clarification")

    if verdict == "pass":
        _reject_pass_with_critical(critical, [item for item in open_issue_ids if item not in resolved_issues])
        failed = [str(number) for number in range(1, len(card["criteria"]) + 1)
                  if criteria.get(number) != "met"]
        if failed:
            raise ValidationError(
                f"criteria_results: pass требует результата met по каждому критерию; нет для: {', '.join(failed)}"
            )
        _require_exactly(resolved_remarks, remark_ids, "resolved_remarks")
        _require_exactly(resolved_issues, open_issue_ids, "resolved_security_issues")
    elif resolved_remarks or resolved_issues:
        raise ValidationError(
            "resolved_remarks и resolved_security_issues: закрытие фиксируется только вместе с pass; "
            f"при {verdict} оба списка должны быть пустыми"
        )
    elif verdict == "rework" and not remarks and not critical:
        raise ValidationError("rework требует хотя бы одно конкретное замечание в remarks")
    return {"verdict": verdict, "critical": critical, "resolved_issues": resolved_issues}


def read_clarification_answer(payload: dict[str, Any], card: dict[str, Any], attempt: int) -> None:
    require_keys(payload, _CARD_ENVELOPE | {"answer"}, set(), "clarification_answer")
    _check_card(payload, card, attempt)
    require_text(payload["answer"], "answer")


def read_final_acceptance(payload: dict[str, Any], *, card_ids: list[str],
                          open_issue_ids: list[str]) -> dict[str, Any]:
    require_keys(payload, _ENVELOPE | {"decision", "card_reviews", "remarks", "critical_security_issues"},
                 set(), "final_acceptance")
    decision = require_choice(payload["decision"], "decision", ("accept", "reject"))
    reviews = {}
    for index, item in enumerate(require_objects(payload["card_reviews"], "card_reviews",
                                                 {"card_id", "result", "basis"})):
        where = f"card_reviews[{index}]"
        card_id = require_choice(item["card_id"], f"{where}.card_id", tuple(card_ids))
        if card_id in reviews:
            raise ValidationError(f"card_reviews: карточка {card_id} указана дважды")
        reviews[card_id] = require_choice(item["result"], f"{where}.result", ("confirmed", "not_confirmed"))
        require_text(item["basis"], f"{where}.basis")
    remarks = require_texts(payload["remarks"], "remarks", allow_empty=True)
    critical = require_texts(payload["critical_security_issues"], "critical_security_issues", allow_empty=True)

    if decision == "accept":
        if critical or open_issue_ids:
            raise ValidationError(
                "accept невозможен, пока есть незакрытые критичные проблемы безопасности"
                f"{_listing(open_issue_ids)}. Верните валидный reject: новые проблемы из "
                "critical_security_issues сохранятся как незакрытые"
            )
        unconfirmed = [card_id for card_id in card_ids if reviews.get(card_id) != "confirmed"]
        if unconfirmed:
            raise ValidationError(
                f"card_reviews: accept требует confirmed по каждой карточке; нет для: {', '.join(unconfirmed)}"
            )
    elif not remarks and not critical:
        raise ValidationError("reject требует хотя бы одно конкретное замечание в remarks")
    return {"decision": decision, "critical": critical}


# --- общие части проверок ---------------------------------------------------------------

def _check_card(payload: dict[str, Any], card: dict[str, Any], attempt: int) -> None:
    if payload["card_id"] != card["id"]:
        raise ValidationError(f"card_id: текущая карточка — {card['id']}")
    if require_int(payload["attempt"], "attempt") != attempt:
        raise ValidationError(f"attempt: текущая попытка — {attempt}")


def _read_criteria(value: Any, count: int) -> dict[int, str]:
    results: dict[int, str] = {}
    for index, item in enumerate(require_objects(value, "criteria_results", {"criterion", "result", "basis"})):
        where = f"criteria_results[{index}]"
        number = require_int(item["criterion"], f"{where}.criterion")
        if not 1 <= number <= count:
            raise ValidationError(f"{where}.criterion: у карточки критерии с 1 по {count}")
        if number in results:
            raise ValidationError(f"criteria_results: критерий {number} указан дважды")
        results[number] = require_choice(item["result"], f"{where}.result", ("met", "not_met", "not_checked"))
        require_text(item["basis"], f"{where}.basis")
    return results


def _read_confirmations(value: Any, field: str) -> dict[str, str]:
    """Список подтверждений «id → основание»."""
    confirmations: dict[str, str] = {}
    for index, item in enumerate(require_objects(value, field, {"id", "basis"})):
        item_id = require_id(item["id"], f"{field}[{index}].id")
        if item_id in confirmations:
            raise ValidationError(f"{field}: {item_id} указан дважды")
        confirmations[item_id] = require_text(item["basis"], f"{field}[{index}].basis")
    return confirmations


def _reject_pass_with_critical(critical: list[str], unconfirmed: list[str]) -> None:
    if critical:
        raise ValidationError(
            "pass несовместим с критичными проблемами безопасности из этого же ответа. Попросите аудитора "
            "вернуть валидный rework или clarification с тем же списком critical_security_issues: "
            "только тогда проблемы будут зафиксированы"
        )
    if unconfirmed:
        raise ValidationError(
            f"pass невозможен: не подтверждено закрытие критичных проблем{_listing(unconfirmed)}. Аудитору "
            "нужно вернуть валидный rework или clarification либо подтвердить закрытие каждой "
            "в resolved_security_issues с основанием"
        )


def _require_exactly(given: dict[str, str], expected: list[str], field: str) -> None:
    missing = [item for item in expected if item not in given]
    if missing:
        raise ValidationError(f"{field}: pass требует подтвердить каждый пункт; нет для: {', '.join(missing)}")
    unknown = [item for item in given if item not in expected]
    if unknown:
        raise ValidationError(f"{field}: нет такого открытого пункта: {', '.join(unknown)}")


def _require_absent(payload: dict[str, Any], fields: tuple[str, ...], reason: str) -> None:
    present = [field for field in fields if payload.get(field) is not None]
    if present:
        raise ValidationError(f"{', '.join(present)}: {reason}")


def _require_unique(values: list[str], what: str) -> None:
    if len(set(values)) != len(values):
        raise ValidationError(f"{what} должны быть уникальными")


def _listing(items: list[str]) -> str:
    return f" ({', '.join(items)})" if items else ""
