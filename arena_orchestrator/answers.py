"""Форматы ответов агентов: шаблон для промпта и строгая проверка — рядом.

Шаблоны намеренно непригодны к отправке: каждое поле, которое решает или
утверждает агент, заполнено заглушкой, а ответ с заглушкой отклоняется.

Проверка здесь формальная. Она не доказывает, что агент действительно
выполнил проверки или что проблема безопасности устранена.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
from typing import Any

from .errors import ValidationError
from .feedback import CODE, CONCERNS, TEXT, UNCLEAR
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
    require_optional_text,
    require_sha,
    require_text,
    require_texts,
    phase_specification,
)

KINDS = ("mission_proposal", "executor_result", "auditor_result", "clarification_answer",
         "final_acceptance")
# Feedback-канал (D-6, этап 2): executor_feedback принимается на шаге Executor
# вместо executor_result, feedback_resolution — ответ Reviewer на блокирующий
# feedback. KINDS выше остаётся набором исходных шаблонов промптов (его
# использует тест обхода всех стадий); конверт принимает все семь типов.
ANSWER_TYPES = KINDS + ("executor_feedback", "feedback_resolution")
FEEDBACK_KINDS = ("question", "blocker", "scope_request", "spec_conflict", "proposal", "dispute")
RESOLUTIONS = ("answer", "revise_card", "physical_blocker")
# Claim-freeze и Arbiter (Этап 3): со второй попытки у proposal v2-карточки
# критерии заморожены, rework аудитора обязан нести структурированные
# blocking_findings, а спор Executor<->Auditor решает Arbiter. Шаг Arbiter —
# стадия AUDITOR, а его ответ — та же форма auditor_result плюс поле
# arbiter_verdict: поэтому проверка типа шага в store и replay по verdict
# (pass/rework/clarification) работают без изменений. Соответствие вердиктов
# фиксировано здесь и проверяется в read_auditor_result.
ARBITER_VERDICTS = ("UPHOLD_EXECUTOR", "UPHOLD_AUDITOR", "BAD_SPEC")
_ARBITER_VERDICT_FOR = {"UPHOLD_EXECUTOR": "pass", "UPHOLD_AUDITOR": "rework",
                        "BAD_SPEC": "clarification"}
FINDING_FIELDS = {"id", "file", "symptom", "failing_check", "required_fix"}
# Утверждение о гигиене целевого проекта в приёмочном шаге (Этап 4, card-3).
EVIDENCE_STATUSES = ("pass", "fail", "skipped")
EVIDENCE_FIELDS = {"check", "status", "basis"}
# Правок спеки карточки — максимум 1 на карточку; счётчик ведётся отдельно от
# попыток (revision считается по принятым ответам в replay, а не по попыткам).
MAX_CARD_REVISIONS = 1
# Разделённые бюджеты ревизий: spec (изменение любых полей кроме allowed_paths)
# и scope (расширение allowed_paths без потери старых). Spec тратит spec-счётчик,
# scope не тратит spec-счётчик и не имеет отдельного лимита.
MAX_SPEC_REVISIONS = 1
MAX_SCOPE_REVISIONS = 2
# Репетиция B0 (Этап 3, слой 2): между принятым планом и первым промптом
# Executor оракул запускается на base_sha во временной копии; реально
# выполненных прогонов (ready-now и blocked с ran=true) — не более пяти,
# остальные карточки получают future-card-ready — проверено только наличие
# инструмента. blocked запрещает старт миссии.
REHEARSAL_STATUSES = ("ready-now", "future-card-ready", "blocked")
MAX_REHEARSAL_RUNS = 5
_ENVELOPE = {"type", "project_id", "mission_id", "step_id"}
_CARD_ENVELOPE = _ENVELOPE | {"card_id", "attempt"}
_IF_NOT_PASS = "on pass — how it was confirmed; on rework and clarification replace the whole list with []"
_IF_OLD_PROMPT = ("Если ответ дан на промпт прежней версии программы, получите промпт этого шага заново: "
                  "step_id не изменится")

# Чего касается критичная проблема. Это называет тот, кто её нашёл: сообщить о дефекте кода может и
# проверка текста, и итоговая приёмка, поэтому по источнику ответа тип не определить.
# Области и разбор tool_feedback живут в feedback.py, чтобы старые и новые ответы
# использовали один и тот же набор значений.
BOTH = "both"  # только решение владельца: запись появляется для каждой области. Агент пишет такую проблему дважды.


def audit_checks(code_change: bool, concerns: str) -> bool:
    """Проверяет ли аудит карточки то, чего касается проблема. Только такой аудит её закрывает.

    Неясная проблема может оказаться в коде, поэтому проверки текста для неё мало.
    """
    return code_change == (concerns != TEXT)


def answer_file_name(step_id: str) -> str:
    """Каноническое имя файла ответа шага (D-010): ``answer-<step_id>.json``.

    Имя выводится только из ``step_id`` — без вариаций по ролям и миссиям, —
    поэтому коллизии имён между шагами и миссиями невозможны. Точный ожидаемый
    путь этого файла для bridge-проекта печатается в промпте шага и в карточке
    ``handoff``; прямой ``validate``/``apply --file`` такого проекта принимает
    ответ только под этим именем. Приёмка ``watch`` по папке ``inbox`` имя не
    проверяет: файлы со старыми именами продолжают разбираться.
    """
    return f"answer-{step_id}.json"


def answer_allowed_fields(answer_type: str, *, code_change: bool | None = None,
                          parallel: bool = False) -> list[str]:
    """Допустимые поля ответа заданного типа — те же наборы, что проверяют ``read_*``.

    Нужно коррекции невалидного ответа (D-015): карантинная причина называет не
    только первую ошибку, но и полный список полей, которые примет повторная
    подача. ``code_change`` различает два вида ``executor_result`` (коммит или
    текст): при ``None`` возвращается объединение обоих вариантов.
    """
    if answer_type == "mission_proposal":
        fields = _ENVELOPE | {"goal", "cards", "tool_feedback", "phase", "criteria", "plan"}
    elif answer_type == "executor_result":
        fields = _CARD_ENVELOPE | {"summary", "files_changed", "tool_feedback", "checks_run",
                                   "checks_seconds", "skill_candidates", "evidence"}
        if code_change is not False:
            fields |= {"sha", "branch", "pushed"}
        if code_change is not True:
            fields |= {"result_text"}
    elif answer_type == "auditor_result":
        fields = (_CARD_ENVELOPE | {"verdict", "criteria_results", "remarks", "resolved_remarks",
                                    "critical_security_issues", "resolved_security_issues"}
                  | {"sha", "clarification_question", "unavailable_commits", "compared_commits",
                     "tool_feedback", "blocking_findings", "arbiter_verdict", "card"})
    elif answer_type == "executor_feedback":
        fields = (_CARD_ENVELOPE | {"kind", "message", "blocking"}
                  | {"tool_feedback", "requested_paths", "finding_ids"})
    elif answer_type in ("feedback_resolution", "clarification_answer"):
        fields = _CARD_ENVELOPE | {"answer", "tool_feedback", "resolution", "card"}
    elif answer_type == "final_acceptance":
        fields = (_ENVELOPE | {"decision", "card_reviews", "remarks", "critical_security_issues",
                               "tool_feedback", "minor_dispositions", "return_for_rework",
                               "fix_cards", "evidence"})
        if parallel:
            fields |= {"integrated_sha", "integration_basis"}
    elif answer_type == "rehearsal_result":
        # Репетиция B0 записывается оператором через apply, а не ответом на
        # шаг: step_id у неё нет, конверт уже остального (см. read_rehearsal_result).
        fields = {"type", "project_id", "mission_id", "base_sha", "results"}
    else:
        fields = set(_ENVELOPE)
    return sorted(fields)


def fingerprint(payload: dict[str, Any]) -> str:
    """Отпечаток ответа: порядок полей и пробелы в JSON значения не имеют."""
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# --- шаблоны -----------------------------------------------------------------------
#
# Поля выбора и булевы поля в шаблонах стоят с настоящим допустимым значением
# (первым из допустимых в проверке), а не со строкой-подсказкой внутри значения:
# именно подсказка («true or false» текстом вместо булева, «pass, rework or
# clarification» вместо verdict) провоцировала битый JSON и ложные отказы.
# Подсказка о допустимых значениях живёт текстом рядом в промпте, а раздел
# ответа прямо говорит: значение по умолчанию оставляют, только если оно и есть
# сделанный вывод. Текстовые поля остаются заглушками, поэтому шаблон целиком
# по-прежнему отклоняется, пока не заполнен.

def proposal_template(envelope: dict[str, Any], *, parallel: bool = False,
                      bootstrap: bool = False) -> dict[str, Any]:
    card = {
        "id": "card-1",
        "title": placeholder("short one-line title"),
        "description": placeholder("what to do"),
        "criteria": [placeholder("a checkable criterion")],
        # Планировочная bootstrap-миссия не выполняет код: её карточкам
        # программа требует code_change=false (см. read_proposal).
        "code_change": not bootstrap,
    }
    if parallel:
        # Заглушка одним элементом заставляет Reviewer решить явно: список id
        # зависимостей или пустой список для независимой карточки.
        card["depends_on"] = [placeholder("ids of cards that must be accepted earlier, or [] for an independent one")]
    template = {
        "type": "mission_proposal",
        **envelope,
        "goal": placeholder("mission goal from the owner's request, without widening it"),
        # null — legacy-план v1; список критериев миссии c1…cn включает proposal v2
        # и обязательные поля карточек (см. read_proposal).
        "criteria": None,
        # null — явный отказ от новой фазы; объект phase создаёт её при применении proposal.
        "phase": None,
        "cards": [card],
        "tool_feedback": [],
    }
    if bootstrap:
        # План проекта вместо обычной цели: инварианты и рассмотренные варианты,
        # фазы с гейтами и первая миссия, которую владелец начнёт после этой.
        template["plan"] = {
            "invariants": [placeholder("a project invariant the plan must keep")],
            "variants": [placeholder("a considered variant of the project plan")],
            "phases": [{
                "name": placeholder("phase name"),
                "gates": [placeholder("a gate of this phase")],
            }],
            "first_mission": {
                "goal": placeholder("goal of the first mission to start after this bootstrap"),
                "cards": [{
                    "id": "card-1",
                    "title": placeholder("short one-line title"),
                    "description": placeholder("what to do"),
                    "criteria": [placeholder("a checkable criterion")],
                    "code_change": True,
                }],
            },
        }
    return template


def executor_template(envelope: dict[str, Any], card: dict[str, Any]) -> dict[str, Any]:
    template = {
        "type": "executor_result",
        **envelope,
        "summary": placeholder("what was actually done"),
        "tool_feedback": [],
        # Телеметрия проверок (D-11): необязательные поля с настоящими
        # значениями по умолчанию — пустой список и 0; приёмку не гейтят.
        "checks_run": [],
        "checks_seconds": 0,
    }
    if card["code_change"]:
        return {
            **template,
            "files_changed": [placeholder("path of a changed file")],
            "sha": placeholder("full commit SHA: git rev-parse HEAD"),
            "branch": placeholder("working branch name"),
            "pushed": True,
        }
    return {
        **template,
        "files_changed": [],
        "result_text": placeholder("the full result text"),
    }


def auditor_template(envelope: dict[str, Any], card: dict[str, Any], remark_ids: list[str],
                     issue_ids: list[str], *, concerns: tuple[str, ...], compare: bool,
                     compared_shas: Iterable[str] = (), include_compared: bool = False) -> dict[str, Any]:
    sha = {"sha": placeholder("the SHA you checked: git rev-parse HEAD")} if card["code_change"] else {}
    unavailable = {"unavailable_commits": [
        placeholder("a rejected SHA you could not get; if you compared all of them — an empty list []")
    ]} if compare else {}
    # Параллельный снимок: отклонённые SHA на момент открытия аудиторского шага
    # (приближённо: программа не ведёт журнал выдачи промпта). Аудитор оставляет
    # здесь только действительно сравненные; остальные переносит в
    # unavailable_commits. Устаревший ответ не покроет sibling-отклонённые позже SHA.
    compared = {"compared_commits": list(compared_shas)} if compare and include_compared else {}
    return {
        "type": "auditor_result",
        **envelope,
        **sha,
        **unavailable,
        **compared,
        "verdict": "pass",
        "criteria_results": [
            {
                "criterion": number,
                "result": "met",
                "basis": placeholder("which check was run and what it showed"),
            }
            for number in range(1, len(card["criteria"]) + 1)
        ],
        "remarks": [placeholder("a remark; if there are none — an empty list []")],
        "resolved_remarks": [{"id": item, "basis": placeholder(_IF_NOT_PASS)} for item in remark_ids],
        "clarification_question": None,
        "critical_security_issues": _new_issues_template(concerns),
        "resolved_security_issues": [
            {"id": item, "basis": placeholder(_IF_NOT_PASS)} for item in issue_ids
        ],
        "tool_feedback": [],
    }


def arbiter_template(envelope: dict[str, Any], card: dict[str, Any], remark_ids: list[str],
                     issue_ids: list[str], *, concerns: tuple[str, ...], compare: bool,
                     compared_shas: Iterable[str] = (), include_compared: bool = False) -> dict[str, Any]:
    """Шаблон шага Arbiter: та же форма auditor_result плюс arbiter_verdict.

    Вердикты Arbiter отображаются на verdict replay-совместимо (см.
    _ARBITER_VERDICT_FOR): UPHOLD_EXECUTOR — pass, UPHOLD_AUDITOR — rework,
    BAD_SPEC — clarification с полной новой версией карточки в "card".
    Поля blocking_findings в шаблоне нет, как у fix_cards в final_template:
    их форму называет текст промпта Arbiter.
    """
    template = auditor_template(envelope, card, remark_ids, issue_ids, concerns=concerns,
                                compare=compare, compared_shas=compared_shas,
                                include_compared=include_compared)
    # arbiter_verdict — настоящее допустимое значение по умолчанию (как verdict).
    ordered: dict[str, Any] = {}
    for key, value in template.items():
        ordered[key] = value
        if key == "verdict":
            ordered["arbiter_verdict"] = "UPHOLD_EXECUTOR"
    return ordered


def _new_issues_template(concerns: tuple[str, ...]) -> list[dict[str, str]]:
    return [{
        "description": placeholder("a new critical issue and where it is; if there are none, replace the whole list with []"),
        "concerns": concerns[0] if concerns else UNCLEAR,
    }]


def executor_feedback_template(envelope: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "executor_feedback",
        **envelope,
        "kind": placeholder("question | blocker | scope_request | spec_conflict | proposal | dispute"),
        "message": placeholder("the question or problem for the Reviewer"),
        "blocking": True,
        "requested_paths": [placeholder("paths this card needs; required for scope_request")],
        "finding_ids": [],
    }


def feedback_resolution_template(envelope: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "feedback_resolution",
        **envelope,
        "resolution": "answer",
        "answer": placeholder("the answer, the revision explanation, or the physical blocker reason"),
    }


def clarification_template(envelope: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "clarification_answer",
        **envelope,
        "resolution": "answer",
        "answer": placeholder("the answer to the auditor's question"),
        "tool_feedback": [],
    }


def final_template(envelope: dict[str, Any], card_ids: list[str], concerns: tuple[str, ...], *,
                   parallel: bool = False, minor_ids: Iterable[str] = ()) -> dict[str, Any]:
    template = {
        "type": "final_acceptance",
        **envelope,
        "decision": "accept",
        "card_reviews": [
            {
                "card_id": card_id,
                "result": "confirmed",
                "basis": placeholder("what was checked and how it was confirmed"),
            }
            for card_id in card_ids
        ],
        "remarks": [placeholder("a remark; if there are none — an empty list []")],
        "critical_security_issues": _new_issues_template(concerns),
        # D-016: опциональные return_for_rework/fix_cards в шаблон не входят —
        # их форму и правила называет текст промпта финальной приёмки.
        "tool_feedback": [],
    }
    minors = list(minor_ids)
    if minors:
        # Каждый открытый минор миссии обязан получить диспозицию на этой приёмке:
        # пустых записей шаблон не содержит, поэтому пропуск невозможен молча.
        template["minor_dispositions"] = [
            {"issue": issue, "disposition": placeholder("fix_by_card | defer | dismiss"),
             "basis": ""} for issue in minors]
    if parallel:
        # Явная интеграция: программа отдельные принятые SHA не собирает и не
        # проверяет отсутствие конфликтов по словам агентов.
        template["integrated_sha"] = placeholder(
            "full SHA of the integrated commit: null on reject or if code did not change")
        template["integration_basis"] = placeholder(
            "how the card results were integrated manually, how conflicts were checked "
            "and which checks were run on the integrated result")
    return template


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
        "type": require_choice(payload.get("type"), "type", ANSWER_TYPES),
        "project_id": require_text(payload.get("project_id"), "project_id"),
        "mission_id": require_text(payload.get("mission_id"), "mission_id"),
        "step_id": require_id(payload["step_id"], "step_id"),
    }


_CARD_BASE_FIELDS = {"id", "title", "description", "criteria", "code_change"}
_CARD_V2_REQUIRED = {"covers", "negative_case", "allowed_paths", "context_files", "commands"}
_CARD_V2_OPTIONAL = {"cost", "risk", "role_id"}


def read_proposal(payload: dict[str, Any], *, bootstrap: bool = False,
                  roles: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    # phase необязателен для старых ответов: отсутствующий блок и null не создают
    # новую фазу и не сбрасывают уже заданную привязку; у legacy-миссии она остаётся NULL.
    # Объект проходит те же проверки, что phase-create.
    #
    # Proposal v2 включается верхнеуровневым блоком criteria (критерии миссии
    # c1…cn); отсутствующий блок или null — legacy v1 по прежним правилам.
    # Валидация слоем 1 при применении proposal: каждая карточка v2 обязана
    # объявить covers, negative_case, allowed_paths и context_files; все
    # критерии миссии должны быть покрыты хотя бы одной карточкой, иначе отказ
    # называет непокрытые критерии. Проверка идёт до _advance и внутри той же
    # транзакции, что и применение, поэтому невалидное поле оставит базу без
    # изменений. Поля карточек v2 сохраняются в cards_json как есть после
    # проверки формы; их исполнение (allowed_paths у executor-ответа, команды
    # и роли) — следующие карточки Этапа 2, здесь не добавляются.
    # B0 слой 1: у карточки v2 oracle-команды обязательны — поля commands нет,
    # список пуст или строка пуста: отказ называет карточку и поле, базу не
    # трогает (условие миссии «нет oracle — карточка невалидна»). Наследие
    # Этапа 2 в промптах (запасная строка регрессии без команд) остаётся
    # только для legacy v1-карточек, у которых поля commands нет по определению.
    require_keys(payload, _ENVELOPE | {"goal", "cards"}, {"tool_feedback", "phase", "criteria", "plan"},
                 "mission_proposal")
    goal = require_text(payload["goal"], "goal")
    phase = None
    if payload.get("phase") is not None:
        phase = phase_specification(payload["phase"], source="phase", field_prefix="phase.")
    mission_criteria = None
    if payload.get("criteria") is not None:
        mission_criteria = _read_mission_criteria(payload["criteria"])
    if not isinstance(payload["cards"], list):
        raise ValidationError("cards: ожидается список объектов")
    raw_cards = payload["cards"]
    if not raw_cards:
        raise ValidationError("cards: ожидается хотя бы одна карточка")
    v2 = mission_criteria is not None
    required = _CARD_BASE_FIELDS | (_CARD_V2_REQUIRED if v2 else set())
    optional = {"depends_on"} | (_CARD_V2_OPTIONAL if v2 else set())
    cards = []
    for index, card in enumerate(raw_cards):
        where = f"cards[{index}]"
        if v2 and isinstance(card, dict) and "commands" not in card:
            raise ValidationError(
                f"{where} (карточка {card.get('id')}): отсутствует обязательное поле commands: "
                "у карточки v2 обязан быть непустой список oracle-команд "
                "(нет oracle — карточка невалидна)")
        # depends_on необязателен для совместимости: старые ответы его не содержат
        # и означают отсутствие зависимостей. Режим миссии проверяет process.
        require_keys(card, required, optional, where)
        parsed = {
            "id": require_id(card["id"], f"{where}.id"),
            "title": require_line(card["title"], f"{where}.title"),
            "description": require_text(card["description"], f"{where}.description"),
            "criteria": require_texts(card["criteria"], f"{where}.criteria", allow_empty=False),
            "code_change": require_bool(card["code_change"], f"{where}.code_change"),
        }
        if "depends_on" in card:
            parsed["depends_on"] = _read_depends_on(card["depends_on"], where, parsed["id"])
        if v2:
            parsed["covers"] = _read_covers(card["covers"], f"{where}.covers")
            parsed["negative_case"] = require_text(card["negative_case"], f"{where}.negative_case")
            parsed["allowed_paths"] = _read_paths(card["allowed_paths"], f"{where}.allowed_paths",
                                                  allow_empty=not parsed["code_change"])
            parsed["context_files"] = _read_paths(card["context_files"], f"{where}.context_files",
                                                  allow_empty=True)
            parsed["commands"] = require_texts(
                card["commands"], f"{where} (карточка {parsed['id']}).commands", allow_empty=False)
            if "cost" in card:
                parsed["cost"] = require_text(card["cost"], f"{where}.cost")
            if "risk" in card:
                parsed["risk"] = require_text(card["risk"], f"{where}.risk")
            if "role_id" in card and card["role_id"] is not None:
                parsed["role_id"] = require_id(card["role_id"], f"{where}.role_id")
        cards.append(parsed)
    _require_unique([card["id"] for card in cards], "cards: id карточек")
    _require_valid_dependencies(cards)
    if mission_criteria is not None:
        _require_criterion_coverage(cards, mission_criteria)
    # Этап 4: привязка карточек v2 к ролям проекта. Если роли переданы (проект
    # уже содержит записи project_roles), каждая карточка v2 (включая карточки
    # без role_id или с role_id=null) проходит валидацию через check_card_role:
    # роль должна существовать, а allowed_paths — лежать внутри glob-шаблонов.
    # Без ролей (roles=None, старые базы) проверка пропускается — backward
    # compatibility с миссиями, запущенными до Этапа 4.
    if v2 and roles is not None:
        for card in cards:
            check_card_role(card, roles)
    # Lint фикстур (D-024): файлы из commands и критериев обязаны быть внутри
    # allowed_paths карточки до любой записи в базу.
    if v2:
        for index, card in enumerate(cards):
            require_card_fixtures_allowed(card, f"cards[{index}]")
    # Bootstrap: первая миссия нового проекта может быть только планировочной.
    # Reviewer возвращает план проекта (инварианты, варианты, фазы с гейтами,
    # первую миссию), а карточки самой миссии не меняют код: code_change=true
    # здесь отклоняется до любой записи, поэтому файлы репозитория не тронуты.
    plan = None
    if bootstrap:
        if payload.get("plan") is None:
            raise ValidationError(
                "plan: планировочная (bootstrap) миссия обязана вернуть план проекта: ожидается "
                "объект {\"invariants\", \"variants\", \"phases\", \"first_mission\"}")
        plan = _read_bootstrap_plan(payload["plan"])
        code_cards = [card["id"] for card in cards if card["code_change"]]
        if code_cards:
            raise ValidationError(
                "bootstrap: планировочная миссия не выполняет код и не меняет файлы репозитория; "
                f"карточки с code_change=true здесь недопустимы: {', '.join(code_cards)}. "
                "Кодовые карточки относятся к первой миссии из плана.")
    elif payload.get("plan") is not None:
        raise ValidationError(
            "plan: поле плана допустимо только в планировочной (bootstrap) миссии; "
            "начните её командой new-mission --bootstrap")
    return {"goal": goal, "cards": cards, "phase": phase, "criteria": mission_criteria, "plan": plan}


def read_rehearsal_result(payload: Any, cards: list[dict[str, Any]], *, base_sha: str) -> dict[str, Any]:
    """Проверить результат репетиции B0 (слой 2) по карточкам принятого плана.

    Репетиция — не ответ на шаг: оператор записывает её ответом
    ``rehearsal_result`` через обычную приёмку (``apply``/watch) до первого
    промпта Executor. Оракулы во временной копии на ``base_sha``
    запускает агент/оператор; программа команды из результата не исполняет —
    ответ есть только данные, как у всех ответов агентов. Запись нужна по
    каждой карточке плана; реально выполненных прогонов — не более пяти
    (``ready-now`` и ``blocked`` с ``ran=true``), остальные —
    ``future-card-ready`` (проверен только инструмент, ``ran=false``).
    ``detail`` обязателен для ``ready-now`` (что запускалось и с каким
    итогом, включая пробную правку из allowed_paths) и для ``blocked``
    (причина и был ли прогон — поле ``ran``), чтобы аудитор мог перепроверить
    результат. Статус ``ready-now`` требует объявленных команд оракула и
    выполненного прогона. ``blocked`` запись не отменяет: он запрещает старт
    (гейт ядра, слой 2, критерий 3).
    """
    if not isinstance(payload, dict):
        raise ValidationError("rehearsal_result: ожидается JSON-объект")
    require_keys(payload, {"type", "project_id", "mission_id", "base_sha", "results"}, set(),
                 "rehearsal_result")
    if payload["type"] != "rehearsal_result":
        raise ValidationError("rehearsal_result.type: ожидается «rehearsal_result»")
    project_id = require_text(payload["project_id"], "rehearsal_result.project_id")
    mission_id = require_text(payload["mission_id"], "rehearsal_result.mission_id")
    sha = require_sha(payload["base_sha"], "rehearsal_result.base_sha")
    if sha != base_sha:
        raise ValidationError(
            f"rehearsal_result.base_sha: ожидается базовый SHA миссии {base_sha}, получен {sha}: "
            "репетиция запускается во временной копии именно этого коммита")
    raw = payload["results"]
    if not isinstance(raw, list) or not raw:
        raise ValidationError("rehearsal_result.results: ожидается непустой список записей по карточкам плана")
    by_id = {card["id"]: card for card in cards}
    results = []
    seen: set[str] = set()
    runs = 0
    for index, item in enumerate(raw):
        where = f"rehearsal_result.results[{index}]"
        require_keys(item, {"card_id", "status"}, {"detail", "ran"}, where)
        card_id = require_id(item["card_id"], f"{where}.card_id")
        if card_id not in by_id:
            raise ValidationError(f"{where}.card_id: карточки {card_id} нет в принятом плане миссии")
        if card_id in seen:
            raise ValidationError(f"rehearsal_result.results: карточка {card_id} указана дважды")
        seen.add(card_id)
        status = require_choice(item["status"], f"{where}.status", REHEARSAL_STATUSES)
        ran_declared = item.get("ran")
        if ran_declared is not None and not isinstance(ran_declared, bool):
            raise ValidationError(f"{where}.ran: ожидается true или false")
        if status == "ready-now":
            if ran_declared is False:
                raise ValidationError(
                    f"{where}: статус ready-now означает выполненный прогон оракула, "
                    "а ran=false это отрицает")
            if not by_id[card_id].get("commands"):
                raise ValidationError(
                    f"{where}: статус ready-now требует объявленных команд оракула у карточки "
                    f"{card_id}, а карточка их не объявляет: запускать нечего")
            detail = require_text(item.get("detail"), f"{where}.detail")
            ran = True
        elif status == "blocked":
            detail = require_text(item.get("detail"), f"{where}.detail")
            ran = bool(ran_declared)
        else:  # future-card-ready: запуска не было, проверен только инструмент
            if ran_declared:
                raise ValidationError(
                    f"{where}: статус future-card-ready означает, что oracle не запускался, "
                    "а ran=true это отрицает")
            detail = require_optional_text(item.get("detail"), f"{where}.detail")
            ran = False
        if ran:
            runs += 1
        entry = {"card_id": card_id, "status": status, "ran": ran}
        if detail is not None:
            entry["detail"] = detail
        results.append(entry)
    missing = [card["id"] for card in cards if card["id"] not in seen]
    if missing:
        raise ValidationError(
            "rehearsal_result.results: нет статуса для карточек принятого плана: "
            f"{', '.join(missing)} (статус нужен по каждой карточке)")
    if runs > MAX_REHEARSAL_RUNS:
        raise ValidationError(
            f"rehearsal_result.results: реально выполнено прогонов oracle {runs} "
            f"(ready-now и blocked с ran=true), максимум {MAX_REHEARSAL_RUNS}")
    return {"project_id": project_id, "mission_id": mission_id, "base_sha": sha, "results": results}


def _read_bootstrap_plan(value: Any) -> dict[str, Any]:
    """План проекта из bootstrap-proposal: инварианты, варианты, фазы с гейтами, первая миссия.

    Фазы плана проверяются той же функцией, что phase-create (обязательные
    gates), но здесь не регистрируются: план — данные ответа, а фазы внесёт
    владелец/Reviewer обычными путями. Карточки первой миссии проверяются как
    обычные базовые карточки; критерии миссии v2 к будущему плану не применяются.
    """
    require_keys(value, {"invariants", "variants", "phases", "first_mission"}, set(), "plan")
    invariants = require_texts(value["invariants"], "plan.invariants", allow_empty=False)
    _require_unique(invariants, "plan.invariants")
    variants = require_texts(value["variants"], "plan.variants", allow_empty=False)
    _require_unique(variants, "plan.variants")
    raw_phases = value["phases"]
    if not isinstance(raw_phases, list) or not raw_phases:
        raise ValidationError("plan.phases: ожидается непустой список фаз с гейтами")
    phases = []
    for index, item in enumerate(raw_phases):
        parsed = phase_specification(item, source="plan phase",
                                     field_prefix=f"plan.phases[{index}].")
        phase = {"name": parsed["name"], "gates": parsed["gates"],
                 "gates_version": parsed["gates_version"]}
        if parsed["id"] is not None:
            phase = {"id": parsed["id"], **phase}
        phases.append(phase)
    first = value["first_mission"]
    require_keys(first, {"goal", "cards"}, set(), "plan.first_mission")
    first_goal = require_text(first["goal"], "plan.first_mission.goal")
    if not isinstance(first["cards"], list) or not first["cards"]:
        raise ValidationError("plan.first_mission.cards: ожидается непустой список карточек первой миссии")
    first_cards = []
    for index, card in enumerate(first["cards"]):
        where = f"plan.first_mission.cards[{index}]"
        require_keys(card, _CARD_BASE_FIELDS, set(), where)
        first_cards.append({
            "id": require_id(card["id"], f"{where}.id"),
            "title": require_line(card["title"], f"{where}.title"),
            "description": require_text(card["description"], f"{where}.description"),
            "criteria": require_texts(card["criteria"], f"{where}.criteria", allow_empty=False),
            "code_change": require_bool(card["code_change"], f"{where}.code_change"),
        })
    _require_unique([card["id"] for card in first_cards],
                    "plan.first_mission.cards: id карточек")
    return {"invariants": invariants, "variants": variants, "phases": phases,
            "first_mission": {"goal": first_goal, "cards": first_cards}}


def _read_mission_criteria(value: Any) -> list[dict[str, str]]:
    """Критерии миссии v2: объекты {id: c1…, text} или строки (id по позиции)."""
    if not isinstance(value, list) or not value:
        raise ValidationError(
            "criteria: ожидается непустой список критериев миссии c1…cn — "
            "объекты {\"id\": \"c1\", \"text\": \"…\"} или строки критериев")
    parsed = []
    for index, item in enumerate(value):
        where = f"criteria[{index}]"
        if isinstance(item, str):
            parsed.append({"id": f"c{index + 1}", "text": require_text(item, where)})
        elif isinstance(item, dict):
            require_keys(item, {"id", "text"}, set(), where)
            criterion_id = require_id(item["id"], f"{where}.id")
            _require_mission_criterion_id(criterion_id, f"{where}.id")
            parsed.append({"id": criterion_id, "text": require_text(item["text"], f"{where}.text")})
        else:
            raise ValidationError(
                f"{where}: ожидается объект {{\"id\": \"c1\", \"text\": \"…\"}} или строка критерия миссии")
    _require_unique([item["id"] for item in parsed], "criteria: id критериев миссии")
    return parsed


def _require_mission_criterion_id(value: str, field: str) -> None:
    digits = value[1:] if value.startswith("c") else ""
    if not digits.isdigit() or not digits or str(int(digits)) != digits or int(digits) < 1:
        raise ValidationError(f"{field}: ожидается идентификатор вида c1, c2, … (буква c и номер от 1)")


def _read_covers(value: Any, field: str) -> list[str]:
    covers = _read_paths(value, field, allow_empty=False)
    for index, item in enumerate(covers):
        require_id(item, f"{field}[{index}]")
    return covers


def _read_paths(value: Any, field: str, *, allow_empty: bool) -> list[str]:
    """Список путей/строк в одну строку без повторов (allowed_paths, context_files, covers)."""
    if not isinstance(value, list) or (not value and not allow_empty):
        raise ValidationError(
            f"{field}: ожидается {'список' if allow_empty else 'непустой список'} строк")
    items = [require_line(item, f"{field}[{index}]").strip() for index, item in enumerate(value)]
    _require_unique(items, field)
    return items


def _require_criterion_coverage(cards: list[dict[str, Any]], criteria: list[dict[str, str]]) -> None:
    """Слой 1: covers ссылаются на существующие критерии, все критерии покрыты."""
    known = {item["id"] for item in criteria}
    covered: set[str] = set()
    for card in cards:
        unknown = [criterion_id for criterion_id in card["covers"] if criterion_id not in known]
        if unknown:
            raise ValidationError(
                f"cards: карточка {card['id']} в covers ссылается на отсутствующие "
                f"критерии миссии: {', '.join(unknown)}")
        covered.update(card["covers"])
    uncovered = [item["id"] for item in criteria if item["id"] not in covered]
    if uncovered:
        raise ValidationError(
            f"criteria: критерии миссии без покрытия карточками (covers): {', '.join(uncovered)}. "
            "Непокрытый критерий план не принимает: укажите его в covers хотя бы одной карточки.")


def require_criterion_coverage(cards: list[dict[str, Any]],
                               criteria: list[dict[str, str]] | None) -> None:
    """Покрытие критериев миссии для готового списка карточек (без criteria — v1: пропуск).

    Общая проверка слоя 1 в одном месте: ею закрывается и применение proposal,
    и замена cards_json при resolution revise_card — ревизия одной карточки
    проверяется на всей миссии, а не только на самой себе.
    """
    if not criteria:
        return
    prepared = [card if "covers" in card else {**card, "covers": []} for card in cards]
    _require_criterion_coverage(prepared, criteria)


def _require_revision_coverage(revised: dict[str, Any], cards: list[dict[str, Any]],
                               criteria: list[dict[str, str]] | None) -> None:
    """Ревизия карточки: её covers и покрытие всех братьев проверяются вместе.

    ``cards`` — карточки миссии до ревизии; ``revised`` заменяет свою карточку
    по id. Неизвестный критерий в covers новой версии и потеря покрытия любого
    критерия миссии — отказ с именованной причиной. Проверка идёт до записи,
    поэтому неудачная ревизия не меняет ни cards_json, ни состояние миссии.
    """
    if not criteria:
        return
    known = {item["id"] for item in criteria}
    unknown = [criterion_id for criterion_id in revised.get("covers") or [] if criterion_id not in known]
    if unknown:
        raise ValidationError(
            f"card.covers: ревизия карточки {revised['id']} ссылается на отсутствующие критерии "
            f"миссии: {', '.join(unknown)}; критерии миссии — {', '.join(item['id'] for item in criteria)}")
    post_revision = [revised if card["id"] == revised["id"] else card for card in cards]
    try:
        require_criterion_coverage(post_revision, criteria)
    except ValidationError as error:
        raise ValidationError(
            f"card.covers: ревизия карточки {revised['id']} обязана сохранять покрытие всех "
            f"критериев миссии. {error}") from error


def _read_depends_on(value: Any, where: str, own_id: str) -> list[str]:
    if not isinstance(value, list):
        raise ValidationError(f"{where}.depends_on: ожидается список id карточек")
    deps = [require_id(item, f"{where}.depends_on[{index}]") for index, item in enumerate(value)]
    _require_unique(deps, f"{where}.depends_on")
    if own_id in deps:
        raise ValidationError(f"{where}.depends_on: карточка не может зависеть от самой себя")
    return deps


def _require_valid_dependencies(cards: list[dict[str, Any]]) -> None:
    """Зависимости должны ссылаться на карточки плана и не образовывать цикл."""
    ids = {card["id"] for card in cards}
    graph = {card["id"]: list(card.get("depends_on") or []) for card in cards}
    for card in cards:
        unknown = [dep for dep in graph[card["id"]] if dep not in ids]
        if unknown:
            raise ValidationError(
                f"cards: карточка {card['id']} зависит от отсутствующих в плане: {', '.join(unknown)}")
    # Итеративный DFS (цвета вершин): цепочка зависимостей длиннее предела
    # рекурсии Python не должна превращаться в необработанный RecursionError.
    state: dict[str, int] = {}  # 1 — в текущем стеке, 2 — полностью проверена
    for start in graph:
        if state.get(start) == 2:
            continue
        stack: list[tuple[str, Any]] = [(start, iter(graph[start]))]
        state[start] = 1
        while stack:
            card_id, dependencies = stack[-1]
            try:
                dep = next(dependencies)
            except StopIteration:
                state[card_id] = 2
                stack.pop()
                continue
            if state.get(dep) == 1:
                raise ValidationError(
                    f"cards: зависимости образуют цикл вокруг карточки {dep}; параллельный план должен быть DAG")
            if state.get(dep) == 2:
                continue
            state[dep] = 1
            stack.append((dep, iter(graph[dep])))


def require_disjoint_allowed_paths(cards: list[dict[str, Any]]) -> None:
    """Параллельный план: allowed_paths несравнимых карточек не пересекаются (D-014).

    Сравнимые карточки (зависимая идёт после своей зависимости) пересекаться
    могут — они не готовятся одновременно. Несравнимые готовятся одновременно,
    поэтому общий путь у них — отказ с именованием пары: разделите пути или
    постройте зависимость между карточками. Карточки без ``allowed_paths``
    (legacy v1) проверка пропускает: ограничивать нечего.
    """
    graph = {card["id"]: list(card.get("depends_on") or []) for card in cards}
    ancestors: dict[str, set[str]] = {}
    for card_id in graph:
        seen: set[str] = set()
        stack = list(graph[card_id])
        while stack:
            dep = stack.pop()
            if dep in seen:
                continue
            seen.add(dep)
            stack.extend(graph.get(dep) or [])
        ancestors[card_id] = seen
    for index, first in enumerate(cards):
        if first.get("allowed_paths") is None:
            continue
        for second in cards[index + 1:]:
            if second.get("allowed_paths") is None:
                continue
            if second["id"] in ancestors[first["id"]] or first["id"] in ancestors[second["id"]]:
                continue
            for left in first["allowed_paths"]:
                for right in second["allowed_paths"]:
                    if _path_patterns_overlap(str(left), str(right)):
                        raise ValidationError(
                            f"cards: allowed_paths карточек {first['id']} и {second['id']} пересекаются "
                            f"({left} / {right}): несравнимые в графе зависимостей карточки готовятся "
                            "одновременно и не должны трогать одни файлы. Разделите пути или "
                            "добавьте зависимость между карточками.")


# Lint фикстур плана (D-024): пути файлов в oracle-командах и фикстуры,
# на которые опираются критерии. Модульные имена вида tests.test_x (без '/'
# и расширения) не считаются файлами — это аргументы `-m`, а не файлы repo.
_REPO_PATH_TOKEN = re.compile(
    r"(?<![A-Za-z0-9_./:\\-])(?:\./)?([A-Za-z0-9_][A-Za-z0-9_.-]*"
    r"(?:/[A-Za-z0-9_.-]+)+|[A-Za-z0-9_-]+\.(?:py|json|yaml|yml|toml|ps1|sh|sql|md|txt|csv|ini|cfg))"
    r"(?![A-Za-z0-9_.-])"
)


def _card_referenced_files(card: dict[str, Any]) -> list[str]:
    """Файлы из commands и фикстуры из текста критериев (D-024, критерий 6)."""
    sources = [*(card.get("commands") or ()), *(card.get("criteria") or ())]
    found: list[str] = []
    for source in sources:
        for match in _REPO_PATH_TOKEN.finditer(str(source)):
            raw = match.group(1)
            if _is_filesystem_path(raw) or ".." in raw.replace("\\", "/").split("/"):
                continue
            path = _normalize_repo_path(raw)
            if path and path not in found:
                found.append(path)
    return found


def require_card_fixtures_allowed(card: dict[str, Any], where: str = "cards") -> None:
    """Lint фикстур: файлы из commands и критериев обязаны лежать в allowed_paths.

    D-024: Reviewer планирует карточку и её oracle заранее; если команда или
    критерий опирается на файл вне allowed_paths, исполнитель не сможет сдать
    результат без расширения scope. ``context_files`` карточка только читает —
    отказа из-за них нет; ``allowed_paths: ["**"]`` проходит всегда. Отказ
    называет карточку, файл и выход, включая развязку через ``depends_on`` для
    двух одновременных карточек.
    """
    allowed = card.get("allowed_paths")
    if allowed is None:
        return  # legacy v1: поля allowed_paths нет, проверять нечего
    allowed = [str(item) for item in allowed]
    if any(_normalize_repo_path(item) == "**" for item in allowed):
        return
    context = {_normalize_repo_path(str(item)) for item in (card.get("context_files") or [])}
    missing = [path for path in _card_referenced_files(card)
               if path not in context and not _path_allowed(path, allowed)]
    if missing:
        raise ValidationError(
            f"{where} (карточка {card.get('id')}): файл из commands или фикстура критерия "
            f"не входит в allowed_paths: {', '.join(missing)}. Выход: добавьте файл в "
            "allowed_paths карточки, а если он нужен двум одновременным карточкам — "
            "оставьте его одной из них или свяжите их depends_on; context_files карточка "
            "только читает и отказа из-за них не вызывает"
        )


def _path_patterns_overlap(first: str, second: str) -> bool:
    """Пересекаются ли два шаблона allowed_paths в смысле ``_path_allowed``."""
    left, right = _normalize_repo_path(first), _normalize_repo_path(second)
    if not left or not right or left == ".." or right == ".." \
            or left.startswith("../") or right.startswith("../"):
        return False
    if left == "**" or right == "**" or left == right:
        return True
    if fnmatch.fnmatchcase(right, left) or fnmatch.fnmatchcase(left, right):
        return True
    if left.startswith("**/") and fnmatch.fnmatchcase(right, left[3:]):
        return True
    if right.startswith("**/") and fnmatch.fnmatchcase(left, right[3:]):
        return True

    def directory(pattern: str) -> str:
        return (pattern[:-3] if pattern.endswith("/**") else pattern).rstrip("/")

    dl, dr = directory(left), directory(right)
    if dl == dr or dl.startswith(dr + "/") or dr.startswith(dl + "/"):
        return True

    def literal_prefix(pattern: str) -> str:
        cut = len(pattern)
        for symbol in "*?[":
            pos = pattern.find(symbol)
            if pos != -1:
                cut = min(cut, pos)
        return pattern[:cut].rstrip("/")

    pl, pr = literal_prefix(left), literal_prefix(right)
    return bool(pl and pr and (pl == pr or pl.startswith(pr + "/") or pr.startswith(pl + "/")))


# Детерминированный маркер упоминания критерия в summary (RU+EN): корни
# «критери»/«criteri». Прежний список фраз-переформулировок ловил только
# дословные обороты (прямой вызов пропускал 4 из 5 любых формулировок),
# поэтому правило одно и проверяемо: со второй попытки summary вообще не
# упоминает критерии — исполнитель отчитывается о замечаниях и захваченных
# findings, а не о критериях. Проверка — подстраховка: основной запрет
# называет промпт Executor, а критерии карточки напечатаны в нём как
# замороженные.
_CRITERIA_MENTION = re.compile(r"критери|criteri", re.IGNORECASE)


def _require_criteria_frozen(summary: str) -> None:
    """Claim-freeze: summary второй попытки не упоминает критерии вообще.

    Отказ называет режим и правильный выход (отчитываться о замечаниях и
    blocking_findings, а спор о спеке — через executor_feedback), а не
    конкретную фразу: запрещено само упоминание критериев задним числом.
    """
    if _CRITERIA_MENTION.search(summary):
        raise ValidationError(
            "summary: claim-freeze со второй попытки: критерии карточки заморожены, "
            "summary не упоминает критерии вообще. Отчитывайтесь о замечаниях и "
            "blocking_findings аудитора; если критерий невозможно выполнить как "
            "написанный, отправьте executor_feedback (spec_conflict или dispute), "
            "а не рассуждение о критериях в summary")


def read_executor_result(payload: dict[str, Any], card: dict[str, Any], attempt: int) -> dict[str, Any]:
    require_keys(payload, _CARD_ENVELOPE | {"summary", "files_changed"},
                 {"sha", "branch", "pushed", "result_text", "tool_feedback",
                  "checks_run", "checks_seconds", "skill_candidates", "evidence"}, "executor_result")
    _check_card(payload, card, attempt)
    summary = require_text(payload["summary"], "summary")
    if attempt >= 2:
        # Заморозка summary — для любой версии карточки со второй попытки:
        # критерий 2 версии не делит (как и findings-гейт аудитора ниже).
        _require_criteria_frozen(summary)
    files = require_texts(payload["files_changed"], "files_changed", allow_empty=True)
    if card["code_change"]:
        _require_absent(payload, ("result_text",),
                        "результат карточки с изменением кода — коммит, а не текст")
        if not files:
            raise ValidationError("files_changed: для карточки с изменением кода список не может быть пустым")
        result = {
            "sha": require_sha(payload.get("sha"), "sha"),
            "branch": require_branch(payload.get("branch"), "branch"),
            "pushed": require_bool(payload.get("pushed"), "pushed"),
        }
        _require_files_changed_allowed(files, card)
        result.update(_read_checks(payload))
        result.update(_read_evidence(payload.get("evidence")))
        result["skill_candidates"] = _read_skill_candidates(payload.get("skill_candidates"))
        return result
    _require_absent(payload, ("sha", "branch", "pushed"),
                    "карточка не меняет код, поэтому поле должно отсутствовать или быть null")
    if files:
        raise ValidationError("files_changed: карточка не меняет код, список должен быть пустым")
    require_text(payload.get("result_text"), "result_text")
    return {"sha": None, "branch": None, "pushed": None,
            "skill_candidates": _read_skill_candidates(payload.get("skill_candidates")),
            **_read_checks(payload), **_read_evidence(payload.get("evidence"))}


def _read_checks(payload: dict[str, Any]) -> dict[str, Any]:
    """Необязательные поля executor_result о проверках (D-11 п.2).

    checks_run — список строк с командами; checks_seconds — целое число
    секунд от 0. Телеметрия без гейтинга: отсутствие полей (или null) ничего
    не меняет, а присутствующие значения сохраняются в ответе и деталях
    события. Отрицательные секунды и нецелые значения отклоняются.
    """
    checks: dict[str, Any] = {}
    if payload.get("checks_run") is not None:
        checks["checks_run"] = require_texts(payload["checks_run"], "checks_run", allow_empty=True)
    if payload.get("checks_seconds") is not None:
        value = payload["checks_seconds"]
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValidationError("checks_seconds: ожидается целое число секунд (0 или больше)")
        if value < 0:
            raise ValidationError("checks_seconds: значение не может быть отрицательным")
        checks["checks_seconds"] = value
    return checks


def _read_evidence(raw: Any) -> dict[str, Any]:
    """Необязательное поле evidence приёмочного шага (Этап 4, card-3).

    Утверждение исполнителя о гигиене целевого проекта: список объектов
    ``{check, status, basis}`` — какая проверка запущена, её статус
    (pass/fail/skipped) и чем подтверждён результат. Как и ``checks_run``,
    поле не гейтит приёмку, но сохраняется в ответе и деталях события:
    оценку утверждения делает аудитор. Отсутствие или null — утверждений нет.
    """
    if raw is None:
        return {}
    if not isinstance(raw, list):
        raise ValidationError("evidence: ожидается список объектов {check, status, basis}")
    items = []
    seen = set()
    for index, item in enumerate(raw):
        where = f"evidence[{index}]"
        require_keys(item, EVIDENCE_FIELDS, set(), where)
        check = require_text(item["check"], f"{where}.check").strip()
        if check in seen:
            raise ValidationError(f"{where}.check: дубликат проверки {check!r}")
        seen.add(check)
        status = require_choice(item["status"], f"{where}.status", EVIDENCE_STATUSES)
        basis = require_text(item["basis"], f"{where}.basis")
        items.append({"check": check, "status": status, "basis": basis})
    return {"evidence": items}


def _read_skill_candidates(raw: Any) -> list[dict[str, Any]]:
    """Необязательное поле executor_result: кандидаты в скиллы (Этап 4, card-2).

    skill_candidates — список объектов {slug, why, commands}. Отсутствие поля
    или null возвращает пустой список. Каждый кандидат должен содержать slug
    (идентификатор скилла), why (обоснование) и commands (непустой список команд).
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValidationError("skill_candidates: ожидается список объектов {slug, why, commands}")
    candidates = []
    seen_slugs = set()
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValidationError(f"skill_candidates[{i}]: ожидается объект {{slug, why, commands}}")
        slug = item.get("slug")
        if not isinstance(slug, str) or not slug.strip():
            raise ValidationError(f"skill_candidates[{i}].slug: ожидается непустая строка")
        slug = slug.strip()
        if slug in seen_slugs:
            raise ValidationError(f"skill_candidates: дубликат slug {slug!r}")
        seen_slugs.add(slug)
        why = item.get("why")
        if not isinstance(why, str) or not why.strip():
            raise ValidationError(f"skill_candidates[{i}].why: ожидается непустая строка")
        commands = item.get("commands")
        if not isinstance(commands, list) or not commands:
            raise ValidationError(f"skill_candidates[{i}].commands: ожидается непустой список команд")
        commands = [require_text(cmd, f"skill_candidates[{i}].commands[]") for cmd in commands]
        candidates.append({"slug": slug, "why": why.strip(), "commands": commands})
    return candidates


def _require_files_changed_allowed(files: list[str], card: dict[str, Any]) -> None:
    """Проверка слоя 1 для proposal v2: files_changed внутри allowed_paths карточки.

    Legacy-карточки v1 поля allowed_paths не имеют и проверяются по прежним
    правилам (проверки здесь нет). Для v2 запись принимается, только если каждый
    файл совпал с разрешённым путём или glob этой карточки; иначе отказ называет
    файлы вне скоупа и разрешённые пути. Проверка идёт в read_executor_result —
    до _advance и внутри той же транзакции, поэтому миссия не меняется.
    """
    if "allowed_paths" not in card or card["allowed_paths"] is None:
        return
    # До нормализации и glob: путь файловой системы (абсолютный, с буквой диска,
    # UNC) или выход за корень репозитория — отказ, а не совпадение с разрешённым
    # путём. Иначе `/docs/secret.py` и `C:/outside/secret.py` выглядели бы как
    # файлы карточки: первый — потому что нормализация молча снимает ведущий
    # разделитель, второй — потому что шаблон `**` совпадает с чем угодно.
    for path in files:
        _require_repo_relative(path)
    allowed = [str(item) for item in card["allowed_paths"]]
    outside = [path for path in files if not _path_allowed(path, allowed)]
    if outside:
        raise ValidationError(
            f"files_changed: файлы вне allowed_paths карточки {card.get('id')}: {', '.join(outside)}. "
            f"Разрешённые пути карточки: {', '.join(allowed) if allowed else '(пустой список)'}"
        )


def _path_allowed(path: str, allowed_paths: list[str]) -> bool:
    if _is_filesystem_path(path):
        return False
    normalized = _normalize_repo_path(path)
    if not normalized or normalized == ".." or normalized.startswith("../"):
        return False
    for raw_pattern in allowed_paths:
        pattern = _normalize_repo_path(raw_pattern)
        if not pattern or pattern == ".." or pattern.startswith("../"):
            continue
        if pattern == "**" or normalized == pattern:
            return True
        if fnmatch.fnmatchcase(normalized, pattern):
            return True
        if pattern.startswith("**/") and fnmatch.fnmatchcase(normalized, pattern[3:]):
            return True
        directory = pattern[:-3].rstrip("/") if pattern.endswith("/**") else pattern.rstrip("/")
        if directory and (normalized == directory or normalized.startswith(directory + "/")):
            return True
    return False


# Буква диска в начале пути: `C:`, `C:/outside`, `C:\\outside` и drive-relative
# `C:secret.py` — всё это пути файловой системы, а не репозитория. Разделитель
# после двоеточия не обязателен: Windows считает `C:secret.py` путём относительно
# текущего каталога диска C:, то есть файлом вне репозитория.
_DRIVE_PATH = re.compile(r"^[A-Za-z]:")


def _path_form(value: str) -> str:
    """Единая форма пути: без пробелов по краям — та же, что берёт нормализация.

    Проверка файловой системы обязана смотреть на эту же форму. Иначе `' /docs/x.py'`
    проходил проверку ведущего разделителя (строка начинается с пробела), терял
    пробел при нормализации — и попадал в `allowed_paths` как `docs/x.py`. Одна
    форма в двух местах убирает этот зазор: где нормализация отбрасывает пробелы,
    там их отбрасывает и проверка.
    """
    return value.strip()


def _is_filesystem_path(value: str) -> bool:
    """Путь файловой системы, а не путь репозитория: абсолютный, drive-letter или UNC.

    Проверка смотрит на запись до нормализации: нормализация отбрасывает пустые
    сегменты, пробелы по краям и поэтому стирает признак (`/docs/x.py` становится
    `docs/x.py`). Такой путь нельзя принимать молча — он называет файл вне
    репозитория, которого карточка не разрешала.
    """
    form = _path_form(value)
    return form.startswith(("/", "\\")) or _DRIVE_PATH.match(form) is not None


def _require_repo_relative(path: str) -> None:
    """`files_changed` называет только относительные пути внутри репозитория.

    Отказ до сопоставления с `allowed_paths`: абсолютные пути, пути с буквой
    диска и UNC-пути отклоняются всегда, даже против шаблона `**`, а ведущий
    разделитель не снимается молча. Путь, уходящий сегментом `..` выше корня
    репозитория, — тоже отказ: он адресует файл вне репозитория.

    Проверка идёт по той же форме, что и нормализация (без пробелов по краям):
    `' /docs/secret.py'` — это тот же абсолютный путь, и пробел не способ обойти
    проверку.
    """
    form = _path_form(path)
    padded = "" if form == path else " (после отбрасывания пробелов по краям)"
    if form.startswith(("/", "\\")):
        raise ValidationError(
            f"files_changed: путь «{path}» начинается с разделителя{padded}: абсолютные и UNC-пути "
            "не разрешены. files_changed называет файлы относительно корня репозитория, и ведущий "
            "разделитель молча не снимается: иначе /docs/secret.py выглядел бы как разрешённый docs.")
    if _DRIVE_PATH.match(form) is not None:
        raise ValidationError(
            f"files_changed: путь «{path}» с буквой диска{padded} не разрешён. files_changed называет "
            "файлы относительно корня репозитория, а не пути файловой системы "
            "(C:/outside/secret.py, C:secret.py).")
    normalized = _normalize_repo_path(form)
    if not normalized:
        raise ValidationError(
            f"files_changed: путь «{path}» не называет файл репозитория после нормализации.")
    if normalized == ".." or normalized.startswith("../"):
        raise ValidationError(
            f"files_changed: путь «{path}» выходит за корень репозитория: сегмент «..» выше корня "
            "не разрешён.")


def _normalize_repo_path(value: str) -> str:
    """Путь репозитория с разрешёнными сегментами `.` и `..` до сопоставления.

    Сегменты разделяются и `/`, и `\\`. `.` и пустые сегменты отбрасываются,
    `..` снимает предыдущий сегмент; если снимать нечего, родительский сегмент
    остаётся в начале результата — такой путь считается выходящим за корень
    репозитория, и _path_allowed его не пропускает. Без резолва запись
    `docs/../secret.py` ошибочно считалась бы лежащей внутри `docs`.
    """
    resolved: list[str] = []
    for segment in _path_form(value).replace("\\", "/").split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            if resolved and resolved[-1] != "..":
                resolved.pop()
            else:
                resolved.append(segment)
        else:
            resolved.append(segment)
    return "/".join(resolved)


def _read_blocking_findings(value: Any) -> list[dict[str, str]]:
    """Структурированные blocking_findings rework (claim-freeze, Этап 3).

    Каждая находка называет ровно пять полей: стабильный id, файл симптома,
    сам симптом, падающую проверку и требуемое исправление. Отсутствие поля
    или пустой текст — отказ; дубли id внутри ответа не допускаются. Пустой
    список и отсутствующее поле означают «находок нет» (легаси-путь remarks).
    """
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValidationError("blocking_findings: ожидается список объектов или null")
    findings: list[dict[str, str]] = []
    for index, item in enumerate(value):
        where = f"blocking_findings[{index}]"
        require_keys(item, FINDING_FIELDS, set(), where)
        findings.append({
            "id": require_id(item["id"], f"{where}.id"),
            "file": require_line(item["file"], f"{where}.file"),
            "symptom": require_text(item["symptom"], f"{where}.symptom"),
            "failing_check": require_text(item["failing_check"], f"{where}.failing_check"),
            "required_fix": require_text(item["required_fix"], f"{where}.required_fix"),
        })
    _require_unique([finding["id"] for finding in findings], "blocking_findings: id находок")
    return findings


def read_auditor_result(payload: dict[str, Any], card: dict[str, Any], attempt: int, *,
                        audited_sha: str | None, remark_ids: list[str], open_issues: list[dict[str, Any]],
                        concerns: tuple[str, ...], rejected_shas: list[str],
                        already_closed_issues: Iterable[dict[str, Any]] = (),
                        prompt_rejected_shas: Iterable[str] | None = None) -> dict[str, Any]:
    require_keys(payload, _CARD_ENVELOPE | {"verdict", "criteria_results", "remarks", "resolved_remarks",
                                            "critical_security_issues", "resolved_security_issues"},
                 {"sha", "clarification_question", "unavailable_commits", "compared_commits",
                  "tool_feedback", "blocking_findings", "arbiter_verdict", "card"}, "auditor_result")
    _check_card(payload, card, attempt)
    if card["code_change"]:
        sha = require_sha(payload.get("sha"), "sha")
        if sha != audited_sha:
            raise ValidationError(f"sha: аудитор проверил {sha}, а на проверку передан {audited_sha}")
    else:
        _require_absent(payload, ("sha",), "карточка не меняет код, поле должно отсутствовать или быть null")
    unavailable = _read_unavailable(payload, rejected_shas, prompt_rejected_shas)

    verdict = require_choice(payload["verdict"], "verdict", ("pass", "rework", "clarification"))
    criteria = _read_criteria(payload["criteria_results"], len(card["criteria"]))
    remarks = require_texts(payload["remarks"], "remarks", allow_empty=True)
    critical = _read_new_issues(payload["critical_security_issues"], concerns)
    resolved_remarks = _read_confirmations(payload["resolved_remarks"], "resolved_remarks")
    resolved_issues = _read_confirmations(payload["resolved_security_issues"], "resolved_security_issues")
    question = payload.get("clarification_question")
    if verdict == "clarification":
        require_text(question, "clarification_question")
    elif question is not None:
        raise ValidationError("clarification_question: вопрос допустим только при verdict=clarification")

    if verdict == "pass":
        issue_ids = _check_issues_of_pass(card, critical, resolved_issues, open_issues,
                                          already_closed_issues)
        failed = [str(number) for number in range(1, len(card["criteria"]) + 1)
                  if criteria.get(number) != "met"]
        if failed:
            raise ValidationError(
                f"criteria_results: pass требует результата met по каждому критерию; нет для: {', '.join(failed)}"
            )
        _require_exactly(resolved_remarks, remark_ids, "resolved_remarks")
        _require_exactly(resolved_issues, issue_ids, "resolved_security_issues")
    elif resolved_remarks or resolved_issues:
        raise ValidationError(
            "resolved_remarks и resolved_security_issues: закрытие фиксируется только вместе с pass; "
            f"при {verdict} оба списка должны быть пустыми"
        )
    elif verdict == "rework" and not remarks and not _about_result(card, critical):
        raise ValidationError(
            "rework требует хотя бы одно конкретное замечание в remarks или критичную проблему в самом результате. "
            "Проблема вне его верному результату не мешает: её можно вернуть вместе с pass, она останется открытой"
            if critical else "rework требует хотя бы одно конкретное замечание в remarks"
        )

    # Arbiter (Этап 3): форма ответа та же, но вердикт Arbiter обязан совпадать
    # с verdict по фиксированной карте, а полная версия карточки — только у
    # BAD_SPEC (её проверяет уже process через read_arbiter_revision).
    arbiter_verdict = None
    if payload.get("arbiter_verdict") is not None:
        arbiter_verdict = require_choice(payload["arbiter_verdict"], "arbiter_verdict", ARBITER_VERDICTS)
        mapped = _ARBITER_VERDICT_FOR[arbiter_verdict]
        if verdict != mapped:
            raise ValidationError(
                f"arbiter_verdict: {arbiter_verdict} обязан идти с verdict={mapped}, а не {verdict}")
    if arbiter_verdict != "BAD_SPEC" and payload.get("card") is not None:
        raise ValidationError(
            "card: полная новая версия карточки допустима только при arbiter_verdict=BAD_SPEC")
    # blocking_findings: структура проверяется всегда, когда находки присланы;
    # обязательность — у любого rework (любая попытка, любая версия карточки,
    # кодовая и текстовая): rework без единого finding невалиден.
    findings = _read_blocking_findings(payload.get("blocking_findings"))
    if findings and verdict != "rework":
        raise ValidationError(
            "blocking_findings: структурированные находки допустимы только при verdict=rework")
    if verdict == "rework" and not findings:
        raise ValidationError(
            "rework: rework обязан нести непустой список blocking_findings "
            "{id, file, symptom, failing_check, required_fix}; rework без единого "
            "finding невалиден")
    return {"verdict": verdict, "critical": critical, "resolved_issues": resolved_issues,
            "unavailable_commits": unavailable, "remarks": remarks,
            "arbiter_verdict": arbiter_verdict, "blocking_findings": findings}


def read_executor_feedback(payload: dict[str, Any], card: dict[str, Any], attempt: int) -> dict[str, Any]:
    """Feedback исполнителя вместо результата (D-6).

    Неблокирующий feedback не открывает шаг Reviewer и не сжигает попытку:
    исполнитель продолжает работу с тем же номером попытки. Scope-запрос
    обязан назвать пути и относится к карточкам v2 (allowed_paths есть только
    у них); расширение оформит Reviewer новой версией карточки.
    """
    require_keys(payload, _CARD_ENVELOPE | {"kind", "message", "blocking"},
                 {"tool_feedback", "requested_paths", "finding_ids"}, "executor_feedback")
    _check_card(payload, card, attempt)
    kind = require_choice(payload["kind"], "kind", FEEDBACK_KINDS)
    feedback: dict[str, Any] = {
        "kind": kind,
        "message": require_text(payload["message"], "message"),
        "blocking": require_bool(payload["blocking"], "blocking"),
    }
    if "requested_paths" in payload:
        feedback["requested_paths"] = _read_requested_paths(payload["requested_paths"])
    if "finding_ids" in payload:
        feedback["finding_ids"] = require_texts(payload["finding_ids"], "finding_ids", allow_empty=True)
    if kind == "scope_request":
        if not feedback.get("requested_paths"):
            raise ValidationError(
                "requested_paths: scope_request обязан назвать пути, которые нужны карточке: "
                "укажите непустой список путей")
        if "allowed_paths" not in card:
            raise ValidationError(
                "kind: scope_request расширяет allowed_paths, а он объявлен только у карточек "
                "proposal v2; у этой карточки scope расширять нечего")
    return feedback


def _read_requested_paths(value: Any) -> list[str]:
    if not isinstance(value, list):
        raise ValidationError("requested_paths: ожидается список путей")
    paths = []
    for index, item in enumerate(value):
        normalized = _normalize_repo_path(require_line(item, f"requested_paths[{index}]"))
        if not normalized or normalized.startswith("../") or normalized == "..":
            raise ValidationError(
                f"requested_paths[{index}]: путь выходит за корень репозитория: {item!r}")
        paths.append(normalized)
    _require_unique(paths, "requested_paths")
    return paths


def _read_revised_card(value: Any, old_card: dict[str, Any]) -> dict[str, Any]:
    """Новая версия карточки от Reviewer (resolution revise_card).

    Проверяется как карточка proposal (v2 — если исходная карточка v2), но id
    и code_change менять нельзя, а depends_on по умолчанию наследуется:
    ревизия меняет спеку/скоуп, а не место карточки в DAG. Версию ставит
    программа: старая версия + 1; поле version в ответе не допускается.
    """
    v2 = "covers" in old_card
    required = _CARD_BASE_FIELDS | (_CARD_V2_REQUIRED if v2 else set())
    optional = {"depends_on"} | (_CARD_V2_OPTIONAL if v2 else set())
    if v2 and isinstance(value, dict) and "commands" not in value:
        raise ValidationError(
            f"card (карточка {old_card['id']}): отсутствует обязательное поле commands: "
            "у карточки v2 обязан быть непустой список oracle-команд "
            "(нет oracle — карточка невалидна)")
    require_keys(value, required, optional, "card")
    parsed = {
        "id": require_id(value["id"], "card.id"),
        "title": require_line(value["title"], "card.title"),
        "description": require_text(value["description"], "card.description"),
        "criteria": require_texts(value["criteria"], "card.criteria", allow_empty=False),
        "code_change": require_bool(value["code_change"], "card.code_change"),
    }
    if parsed["id"] != old_card["id"]:
        raise ValidationError(f"card.id: ревизия обязана сохранять id карточки {old_card['id']}")
    if parsed["code_change"] != old_card["code_change"]:
        raise ValidationError(
            f"card.code_change: ревизия не меняет тип карточки {old_card['id']}: "
            f"было {old_card['code_change']}, стало {parsed['code_change']}")
    if "depends_on" in value:
        parsed["depends_on"] = _read_depends_on(value["depends_on"], "card", parsed["id"])
        if parsed["depends_on"] != list(old_card.get("depends_on") or []):
            raise ValidationError(
                "card.depends_on: ревизия не меняет зависимости карточки "
                f"{old_card['id']}: было {list(old_card.get('depends_on') or [])}, "
                f"стало {parsed['depends_on']}")
    elif old_card.get("depends_on"):
        parsed["depends_on"] = list(old_card["depends_on"])
    if v2:
        parsed["covers"] = _read_covers(value["covers"], "card.covers")
        parsed["negative_case"] = require_text(value["negative_case"], "card.negative_case")
        parsed["allowed_paths"] = _read_paths(value["allowed_paths"], "card.allowed_paths",
                                              allow_empty=not parsed["code_change"])
        parsed["context_files"] = _read_paths(value["context_files"], "card.context_files",
                                              allow_empty=True)
        parsed["commands"] = require_texts(
            value["commands"], f"card (карточка {old_card['id']}).commands", allow_empty=False)
        if "cost" in value:
            parsed["cost"] = require_text(value["cost"], "card.cost")
        if "risk" in value:
            parsed["risk"] = require_text(value["risk"], "card.risk")
        # Этап 4: role_id сохраняется из ревизии (если передан) или наследуется
        # от старой карточки. Это предотвращает потерю привязки к роли при revise_card.
        if "role_id" in value:
            if value["role_id"] is not None:
                parsed["role_id"] = require_id(value["role_id"], "card.role_id")
            else:
                parsed["role_id"] = None
        elif old_card.get("role_id") is not None:
            parsed["role_id"] = old_card["role_id"]
        require_card_fixtures_allowed(parsed, "card")
    parsed["version"] = int(old_card.get("version", 1)) + 1
    return parsed


_SHA_MENTION = re.compile(r"(?<![0-9a-zA-Z])[0-9a-fA-F]{7,40}(?![0-9a-zA-Z])")
_RESUBMIT_CUES = ("подать", "отправить", "сдать", "снова", "повторно", "заново", "тот же",
                  "этот sha", "тем же sha", "resubmit", "submit", "again", "same sha")
_NEW_COMMIT_CUES = ("новый коммит", "новым коммитом", "нового коммита", "new commit",
                    "поверх", "on top")


def require_no_rejected_sha_resubmission(text: str, rejected_shas: Iterable[str], where: str) -> None:
    """Reviewer не обещает то, чего движок не исполнит (D-019, B2).

    ``_require_new_commit`` категорически не принимает уже отклонённый SHA;
    ответ Reviewer с предписанием сдать его снова ведёт исполнителя в
    гарантированный отказ. Разрешено только указание на новый коммит поверх.
    Упоминание отклонённого SHA с прямым советом сделать новый коммит не
    отклоняется.
    """
    rejected = [str(sha).lower() for sha in rejected_shas if str(sha).strip()]
    if not rejected:
        return
    lower = text.lower()
    if not any(cue in lower for cue in _RESUBMIT_CUES):
        return
    for match in _SHA_MENTION.finditer(text):
        mention = match.group(0)
        token = mention.lower()
        if not any(sha.startswith(token) or token.startswith(sha) for sha in rejected):
            continue
        window = lower[max(0, match.start() - 120):match.end() + 120]
        if (any(cue in window for cue in _RESUBMIT_CUES)
                and not any(cue in window for cue in _NEW_COMMIT_CUES)):
            raise ValidationError(
                f"{where}: ответ предписывает повторно подать уже отклонённый SHA {mention}; "
                "движок его не примет. Вместо повторной подачи сделайте новый коммит поверх "
                "(новый SHA; если правки не нужны — пустой коммит с тем же деревом)"
            )


def _read_resolution(payload: dict[str, Any], card: dict[str, Any], *, revisions_used: int,
                     spec_revisions_used: int = 0, scope_revisions_used: int = 0,
                     pending_feedback: dict[str, Any] | None = None,
                     mission_criteria: list[dict[str, str]] | None = None,
                     sibling_cards: list[dict[str, Any]] | None = None,
                     project_roles: list[dict[str, Any]] | None = None,
                     rejected_shas: Iterable[str] = ()) -> dict[str, Any]:
    """Общий resolution Reviewer: feedback_resolution и clarification_answer.

    Отсутствующий resolution — прежний ответ «answer» (старые clarification
    без поля остаются валидны). Revise допускается один раз на карточку;
    scope-запрос обязан получить запрошенные пути в новой версии. Ревизия v2
    проверяется на всей миссии: критерии из covers обязаны существовать, а
    набор карточек после замены — покрывать все критерии миссии целиком.
    """
    # Lazy import to avoid circular dependency
    from arena_orchestrator.process import classify_revision

    resolution = require_choice(payload.get("resolution", "answer"), "resolution", RESOLUTIONS)
    resolved: dict[str, Any] = {
        "resolution": resolution,
        "answer": require_text(payload["answer"], "answer"),
    }
    require_no_rejected_sha_resubmission(resolved["answer"], rejected_shas, "answer")
    if resolution == "revise_card":
        # Сначала разбираем карточку (_read_revised_card наследует опущенные
        # role_id/depends_on и нормализует allowed_paths), и только распарсенную
        # классифицируем: одна классификация — для бюджета здесь и для
        # revision_kind в replay через resolved["revision_kind"] (finding-2).
        # Классификация сырого payload до разбора называла чистой scope-ревизии
        # без role_id spec-ревизией.
        revised_card = payload.get("card")
        if revised_card is None:
            raise ValidationError(
                "card: resolution revise_card обязан вернуть полную новую версию карточки")
        revised = _read_revised_card(revised_card, card)
        revision_kind = classify_revision(card, revised)

        # Подсчитываем фактическое использование после этой ревизии
        spec_used = spec_revisions_used or revisions_used
        effective_spec = spec_used + (1 if revision_kind == "spec" else 0)
        effective_scope = scope_revisions_used + (1 if revision_kind == "scope" else 0)

        # Проверяем соответствующий бюджет
        if revision_kind == "spec" and effective_spec > MAX_SPEC_REVISIONS:
            raise ValidationError(
                f"resolution: карточка {card['id']} уже ревизилась "
                f"({spec_used} из {MAX_SPEC_REVISIONS}); вторая ревизия спеки запрещена — "
                "ответьте answer или остановите работу как physical_blocker")
        if revision_kind == "scope" and effective_scope > MAX_SCOPE_REVISIONS:
            raise ValidationError(
                f"resolution: карточка {card['id']} уже расширяла scope "
                f"({scope_revisions_used} из {MAX_SCOPE_REVISIONS}); лимит scope-ревизий исчерпан — "
                "ответьте answer")
        # Этап 4: ревизия v2-карточки проверяется на соответствие ролям проекта.
        # Ревизия не может сослаться на несуществующую роль или расширить allowed_paths
        # за пределы glob-шаблонов роли.
        v2_revision = "covers" in card
        if v2_revision and project_roles is not None:
            check_card_role(revised, project_roles)
        _require_revision_coverage(revised, list(sibling_cards or [card]), mission_criteria)
        if pending_feedback and pending_feedback.get("kind") == "scope_request":
            # Расширение scope — строгое надмножество прежнего: запрошенные пути
            # присутствуют, ни один прежний путь не отброшен, и набор стал шире.
            # Замена scope на запрошенный путь (старый путь потерян) — отказ.
            allowed = {_normalize_repo_path(path) for path in revised.get("allowed_paths") or []}
            previous = {_normalize_repo_path(path) for path in card.get("allowed_paths") or []}
            missing = [path for path in pending_feedback.get("requested_paths") or []
                       if _normalize_repo_path(path) not in allowed]
            if missing:
                raise ValidationError(
                    "card.allowed_paths: scope_request просил пути "
                    f"{pending_feedback.get('requested_paths')}, но новая версия их не расширила "
                    f"до требуемых: отсутствуют {missing}")
            dropped = sorted(previous - allowed)
            if dropped:
                raise ValidationError(
                    "card.allowed_paths: scope_request расширяет scope, а не заменяет его: "
                    f"новая версия отбросила прежние пути {dropped}; прежний scope "
                    f"{sorted(previous)} обязан сохраниться целиком")
            if len(allowed) <= len(previous):
                raise ValidationError(
                    "card.allowed_paths: scope_request обязан расширить scope: новый набор "
                    f"{sorted(allowed)} не шире прежнего {sorted(previous)}")
        resolved["card"] = revised
        resolved["revision_kind"] = revision_kind
    elif payload.get("card") is not None:
        raise ValidationError(
            "card: полное тело карточки допустимо только при resolution revise_card")
    return resolved


def read_feedback_resolution(payload: dict[str, Any], card: dict[str, Any], attempt: int, *,
                             revisions_used: int = 0, spec_revisions_used: int = 0,
                             scope_revisions_used: int = 0,
                             pending_feedback: dict[str, Any] | None = None,
                             mission_criteria: list[dict[str, str]] | None = None,
                             sibling_cards: list[dict[str, Any]] | None = None,
                             project_roles: list[dict[str, Any]] | None = None,
                             rejected_shas: Iterable[str] = ()) -> dict[str, Any]:
    require_keys(payload, _CARD_ENVELOPE | {"answer"}, {"tool_feedback", "resolution", "card"},
                 "feedback_resolution")
    _check_card(payload, card, attempt)
    return _read_resolution(payload, card, revisions_used=revisions_used,
                            spec_revisions_used=spec_revisions_used,
                            scope_revisions_used=scope_revisions_used,
                            pending_feedback=pending_feedback, mission_criteria=mission_criteria,
                            sibling_cards=sibling_cards, project_roles=project_roles,
                            rejected_shas=rejected_shas)


def read_clarification_answer(payload: dict[str, Any], card: dict[str, Any], attempt: int, *,
                              revisions_used: int = 0, spec_revisions_used: int = 0,
                              scope_revisions_used: int = 0,
                              mission_criteria: list[dict[str, str]] | None = None,
                              sibling_cards: list[dict[str, Any]] | None = None,
                              project_roles: list[dict[str, Any]] | None = None,
                              rejected_shas: Iterable[str] = ()) -> dict[str, Any]:
    require_keys(payload, _CARD_ENVELOPE | {"answer"},
                 {"tool_feedback", "resolution", "card"}, "clarification_answer")
    _check_card(payload, card, attempt)
    return _read_resolution(payload, card, revisions_used=revisions_used,
                            spec_revisions_used=spec_revisions_used,
                            scope_revisions_used=scope_revisions_used,
                            mission_criteria=mission_criteria, sibling_cards=sibling_cards,
                            project_roles=project_roles, rejected_shas=rejected_shas)


def read_arbiter_revision(payload: dict[str, Any], card: dict[str, Any], *, revisions_used: int = 0,
                          spec_revisions_used: int = 0,
                          mission_criteria: list[dict[str, str]] | None = None,
                          sibling_cards: list[dict[str, Any]] | None = None,
                          project_roles: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Новая версия карточки по вердикту Arbiter BAD_SPEC.

    BAD_SPEC всегда считается spec-ревизией. Бюджет spec-ревизий не больше
    MAX_SPEC_REVISIONS.
    """
    effective_spec = spec_revisions_used or revisions_used
    if effective_spec >= MAX_SPEC_REVISIONS:
        raise ValidationError(
            f"arbiter_verdict: карточка {card['id']} уже ревизилась ({effective_spec} spec из "
            f"{MAX_SPEC_REVISIONS}); BAD_SPEC с ревизией запрещён — вынесите "
            "UPHOLD_EXECUTOR или UPHOLD_AUDITOR")
    if payload.get("card") is None:
        raise ValidationError(
            "card: BAD_SPEC обязан вернуть полную новую версию карточки")
    revised = _read_revised_card(payload["card"], card)
    # Этап 4: ревизия v2-карточки по BAD_SPEC проверяется на соответствие ролям проекта.
    v2_revision = "covers" in card
    if v2_revision and project_roles is not None:
        check_card_role(revised, project_roles)
    _require_revision_coverage(revised, list(sibling_cards or [card]), mission_criteria)
    return revised


def _read_fix_cards(raw: Any, remarks: list[str], existing_ids: list[str],
                    mission_criteria: list[dict[str, str]] | None,
                    roles: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Fix-карточки возврата миссии на доработку (D-016).

    Каждая карточка — обычная карточка плана (при критериях миссии — со всеми
    полями v2, включая обязательные commands) плюс ``covers_remarks``: непустые
    индексы замечаний финала, которые карточка закрывает. Покрытие проверяется
    здесь, на валидации финального ответа: непокрытое замечание делает ответ
    невалидным. Id fix-карточек обязаны быть новыми относительно принятого плана.
    """
    if not isinstance(raw, list) or not raw:
        raise ValidationError("fix_cards: ожидается непустой список объектов")
    v2 = mission_criteria is not None
    required = _CARD_BASE_FIELDS | {"covers_remarks"} | (_CARD_V2_REQUIRED if v2 else set())
    optional = {"depends_on"} | (_CARD_V2_OPTIONAL if v2 else set())
    criteria_ids = [item["id"] for item in mission_criteria] if v2 else []
    known_ids = set(existing_ids)
    covered: set[int] = set()
    cards = []
    for index, card in enumerate(raw):
        where = f"fix_cards[{index}]"
        if v2 and isinstance(card, dict) and "commands" not in card:
            raise ValidationError(
                f"{where} (карточка {card.get('id')}): отсутствует обязательное поле commands: "
                "у карточки v2 обязан быть непустой список oracle-команд "
                "(нет oracle — карточка невалидна)")
        require_keys(card, required, optional, where)
        parsed = {
            "id": require_id(card["id"], f"{where}.id"),
            "title": require_line(card["title"], f"{where}.title"),
            "description": require_text(card["description"], f"{where}.description"),
            "criteria": require_texts(card["criteria"], f"{where}.criteria", allow_empty=False),
            "code_change": require_bool(card["code_change"], f"{where}.code_change"),
        }
        if parsed["id"] in known_ids:
            raise ValidationError(
                f"{where}.id: карточка {parsed['id']} уже есть в принятом плане — "
                "fix-карточка обязана быть новой")
        known_ids.add(parsed["id"])
        if "depends_on" in card:
            parsed["depends_on"] = _read_depends_on(card["depends_on"], where, parsed["id"])
        cover_value = card["covers_remarks"]
        if not isinstance(cover_value, list) or not cover_value:
            raise ValidationError(f"{where}.covers_remarks: ожидается непустой список индексов замечаний")
        covers = []
        for item in cover_value:
            if isinstance(item, bool) or not isinstance(item, int):
                raise ValidationError(f"{where}.covers_remarks: индексы обязаны быть целыми числами")
            if not 0 <= item < len(remarks):
                raise ValidationError(
                    f"{where}.covers_remarks: индекс {item} вне списка замечаний "
                    f"(всего замечаний: {len(remarks)})")
            if item in covers:
                raise ValidationError(f"{where}.covers_remarks: индекс {item} указан дважды")
            covers.append(item)
        covered.update(covers)
        parsed["covers_remarks"] = covers
        if v2:
            parsed["covers"] = _read_covers(card["covers"], f"{where}.covers")
            unknown = [cid for cid in parsed["covers"] if cid not in criteria_ids]
            if unknown:
                raise ValidationError(
                    f"{where}.covers: неизвестные критерии миссии: {', '.join(unknown)}")
            parsed["negative_case"] = require_text(card["negative_case"], f"{where}.negative_case")
            parsed["allowed_paths"] = _read_paths(card["allowed_paths"], f"{where}.allowed_paths",
                                                  allow_empty=not parsed["code_change"])
            parsed["context_files"] = _read_paths(card["context_files"], f"{where}.context_files",
                                                  allow_empty=True)
            parsed["commands"] = require_texts(
                card["commands"], f"{where} (карточка {parsed['id']}).commands", allow_empty=False)
            if "cost" in card:
                parsed["cost"] = require_text(card["cost"], f"{where}.cost")
            if "risk" in card:
                parsed["risk"] = require_text(card["risk"], f"{where}.risk")
            if "role_id" in card and card["role_id"] is not None:
                parsed["role_id"] = require_id(card["role_id"], f"{where}.role_id")
        # Этап 4: fix-карточки v2 подчиняются той же ролевой проверке, что и
        # карточки плана, — иначе возврат миссии на доработку стал бы третьим
        # путём в обход валидатора ролей. roles=None — явный legacy-путь.
        if v2 and roles is not None:
            check_card_role(parsed, roles)
        cards.append(parsed)
    uncovered = [index for index in range(len(remarks)) if index not in covered]
    if uncovered:
        named = "; ".join(f"[{index}] {remarks[index]}" for index in uncovered)
        raise ValidationError(
            "fix_cards: замечания финала без fix-карточки (ответ невалиден): " + named)
    return cards


def read_final_acceptance(payload: dict[str, Any], *, card_ids: list[str], open_issue_ids: list[str],
                          concerns: tuple[str, ...], parallel: bool = False, has_code: bool = False,
                          base_sha: str | None = None,
                          accepted_code_shas: Iterable[str] = (),
                          rejected_code_shas: Iterable[str] = (),
                          open_minor_ids: Iterable[str] = (),
                          mission_criteria: list[dict[str, str]] | None = None,
                          roles: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    extra_required = {"integrated_sha", "integration_basis"} if parallel else set()
    require_keys(payload, _ENVELOPE | {"decision", "card_reviews", "remarks", "critical_security_issues"}
                 | extra_required, {"tool_feedback", "minor_dispositions", "return_for_rework",
                                    "fix_cards", "evidence"}, "final_acceptance")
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
    critical = _read_new_issues(payload["critical_security_issues"], concerns)
    integration = _read_integration(payload, decision, parallel=parallel, has_code=has_code,
                                    base_sha=base_sha, accepted_code_shas=accepted_code_shas,
                                    rejected_code_shas=rejected_code_shas)
    dispositions = _read_minor_dispositions(payload, list(open_minor_ids))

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
    # D-016: возврат миссии на доработку возможен только рядом с terminal reject,
    # с непустыми remarks и fix-карточками, покрывающими каждое замечание.
    return_for_rework = payload.get("return_for_rework", False)
    if not isinstance(return_for_rework, bool):
        raise ValidationError("return_for_rework: ожидается true или false")
    fix_cards: list[dict[str, Any]] = []
    if return_for_rework:
        if decision != "reject":
            raise ValidationError(
                "return_for_rework возможен только вместе с reject: миссия возвращается "
                "на доработку из финального отклонения, а не из приёмки")
        if not remarks:
            raise ValidationError(
                "return_for_rework требует непустых remarks[]: каждое замечание обязано "
                "получить fix-карточку")
        fix_cards = _read_fix_cards(payload.get("fix_cards"), remarks, card_ids, mission_criteria,
                                    roles=roles)
    elif payload.get("fix_cards"):
        raise ValidationError(
            "fix_cards допустимы только при return_for_rework=true: без возврата "
            "миссии новые карточки движок не создаёт")
    return {"decision": decision, "critical": critical, "minor_dispositions": dispositions,
            "remarks": remarks, "return_for_rework": return_for_rework, "fix_cards": fix_cards,
            **integration, **_read_evidence(payload.get("evidence"))}


MINOR_DISPOSITIONS = ("fix_by_card", "defer", "dismiss")


def _read_minor_dispositions(payload: dict[str, Any],
                             open_minor_ids: list[str]) -> list[dict[str, Any]]:
    """Диспозиции миноров на финальной приёмке (D-11): ровно по одной на каждый
    открытый минор миссии, без повторов и чужих id.

    fix_by_card — минор исправит карточка; defer — отложен с обоснованием
    (basis обязателен, минор остаётся открытым); dismiss — отклонён.
    Покрытие требуется при любом решении приёмки: закрытие миссии не должно
    молча терять миноры.
    """
    raw = payload.get("minor_dispositions", [])
    by_issue: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(require_objects(raw, "minor_dispositions",
                                                 {"issue", "disposition", "basis"})):
        where = f"minor_dispositions[{index}]"
        issue = item["issue"]
        if not isinstance(issue, str) or not issue.strip():
            raise ValidationError(f"{where}.issue: ожидается непустая строка")
        if issue not in open_minor_ids:
            raise ValidationError(
                f"{where}.issue: минора {issue!r} нет среди открытых миноров этой миссии "
                f"({', '.join(open_minor_ids) or 'открытых миноров нет'})")
        if issue in by_issue:
            raise ValidationError(f"minor_dispositions: минор {issue} указан дважды")
        disposition = require_choice(item["disposition"], f"{where}.disposition", MINOR_DISPOSITIONS)
        basis_raw = item["basis"]
        basis = None
        if basis_raw is not None and (not isinstance(basis_raw, str) or basis_raw.strip()):
            basis = require_text(basis_raw, f"{where}.basis")
        if disposition == "defer" and basis is None:
            raise ValidationError(
                f"{where}.basis: диспозиция defer требует обоснования отсрочки")
        by_issue[issue] = {"issue": issue, "disposition": disposition, "basis": basis}
    missing = [issue for issue in open_minor_ids if issue not in by_issue]
    if missing:
        raise ValidationError(
            "minor_dispositions: финальная приёмка обязана дать диспозицию по каждому "
            f"открытому минору миссии; нет для: {', '.join(missing)}")
    return [by_issue[issue] for issue in open_minor_ids]


# --- общие части проверок ---------------------------------------------------------------

def _read_integration(payload: dict[str, Any], decision: str, *, parallel: bool, has_code: bool,
                      base_sha: str | None, accepted_code_shas: Iterable[str],
                      rejected_code_shas: Iterable[str] = ()) -> dict[str, Any]:
    """Явная интеграция параллельных результатов — отдельное утверждение Reviewer.

    Программа SHA не проверяет по репозиторию, но не принимает под видом
    интегрированного коммита базу миссии, SHA отдельной карточки (при нескольких
    кодовых карточках) или коммит, который аудитор этой миссии уже отклонил:
    объединение нужно собрать и проверить вручную.
    """
    if not parallel:
        return {}
    basis = require_text(payload["integration_basis"], "integration_basis")
    raw_sha = payload.get("integrated_sha")
    accepted = [sha.lower() for sha in accepted_code_shas if sha]
    rejected = {sha.lower() for sha in rejected_code_shas if sha}
    if decision == "accept" and has_code:
        sha = require_sha(raw_sha, "integrated_sha")
        if sha in rejected:
            raise ValidationError(
                f"integrated_sha: {sha} — это коммит, уже отклонённый аудитором в этой миссии. "
                "Интегрированный результат нужно собрать заново из принятых результатов "
                "и проверить целиком; отклонённый коммит основанием не становится")
        if base_sha is not None and sha == base_sha.lower():
            raise ValidationError(
                "integrated_sha: это базовый SHA миссии, изменений карточек в нём нет. "
                "Соберите интегрированный коммит вручную и укажите его полный SHA")
        if len(accepted) > 1 and sha in accepted:
            raise ValidationError(
                "integrated_sha: это принятый результат отдельной карточки, а не интеграция всех "
                "результатов. В параллельной миссии интегрированный коммит Reviewer собирает вручную "
                "(слияние/cherry-pick принятых веток, проверка конфликтов) и проверяет целиком")
    elif decision == "accept" and not has_code and raw_sha is not None:
        raise ValidationError(
            "integrated_sha: карточки с изменением кода в миссии нет, укажите null; "
            "как тексты объединены в итоговый результат, опишите в integration_basis")
    else:
        sha = require_sha(raw_sha, "integrated_sha") if raw_sha is not None else None
    return {"integrated_sha": sha, "integration_basis": basis}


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


def _read_new_issues(value: Any, concerns: tuple[str, ...]) -> list[dict[str, str]]:
    field = "critical_security_issues"
    if isinstance(value, list) and any(isinstance(item, str) for item in value):
        raise ValidationError(
            f"{field}: у каждой проблемы нужны два поля: description и concerns — чего она касается "
            f"({', '.join(concerns)}). {_IF_OLD_PROMPT}"
        )
    issues = []
    for index, item in enumerate(require_objects(value, field, {"description", "concerns"})):
        where = f"{field}[{index}]"
        if item["concerns"] == TEXT and TEXT not in concerns:
            raise ValidationError(
                f"{where}.concerns: «{TEXT}» — это проблема в тексте из ответа исполнителя, а здесь такого текста "
                f"нет. Проблема в файле репозитория, в том числе в документации, — «{CODE}»; если место не "
                f"установлено — «{UNCLEAR}»"
            )
        issues.append({"description": require_text(item["description"], f"{where}.description"),
                       "concerns": require_choice(item["concerns"], f"{where}.concerns", concerns)})
    return issues


def _read_unavailable(payload: dict[str, Any], rejected_shas: list[str],
                      prompt_rejected_shas: Iterable[str] | None = None) -> list[str]:
    """Отклонённые коммиты, с которыми аудитор не смог сравнить результат. Молчать об этом нельзя.

    ``prompt_rejected_shas`` — набор на момент открытия аудиторского шага. Если
    sibling-аудитор после этого отклонил новые коммиты, устаревший ответ не может
    молча заявить []: каждый такой SHA обязан быть явно перечислен в
    ``unavailable_commits`` обновлённого ответа. Программа не отличает «аудитор
    успел сравнить после исходного промпта» от устаревшего ответа, поэтому
    требует явного учёта, а не угадывает; шаг при отказе остаётся открытым.
    """
    field = "unavailable_commits"
    if not rejected_shas:
        _require_absent(payload, (field,), "сравнивать не с чем, поле должно отсутствовать или быть null")
        _require_absent(payload, ("compared_commits",), "сравнивать не с чем, поле должно отсутствовать или быть null")
        return []
    compared = _read_sha_list(payload, "compared_commits", rejected_shas)
    raw = payload.get(field)
    if raw is None:
        if prompt_rejected_shas is not None:
            known = {sha.lower() for sha in prompt_rejected_shas}
            new_since_prompt = [sha for sha in rejected_shas if sha.lower() not in known]
            unaccounted = [sha for sha in new_since_prompt if sha.lower() not in compared]
            if unaccounted:
                raise ValidationError(
                    f"{field}: после открытия этого аудиторского шага отклонены новые коммиты: "
                    f"{', '.join(unaccounted)}. На момент открытия этого шага в снимке отклонённых "
                    "коммитов их ещё не было (программа ведёт снимок по времени открытия шага, "
                    "а не журнал выдачи промпта), поэтому ответ не применён, ничего не сохранено "
                    "и замечания не потеряны. Получите актуальный prompt этого же шага заново, "
                    "проверьте ответ по нему и явно учтите эти SHA: сравните с ними и оставьте в "
                    "compared_commits либо перечислите в unavailable_commits; шаг остался открыт, "
                    "повтор безопасен."
                )
        raise ValidationError(
            f"{field}: обязательное поле, потому что в миссии есть отклонённые коммиты. Перечислите те, которые не "
            f"удалось получить, а если результат сравнён со всеми — верните []. {_IF_OLD_PROMPT}"
        )
    shas = [require_sha(item, f"{field}[{index}]")
            for index, item in enumerate(require_texts(raw, field, allow_empty=True))]
    _require_unique(shas, f"{field}: SHA")
    unknown = [sha for sha in shas if sha not in rejected_shas]
    if unknown:
        raise ValidationError(f"{field}: в этой миссии не отклоняли {', '.join(unknown)}")
    if prompt_rejected_shas is not None:
        accounted = {sha.lower() for sha in [*shas, *compared]}
        if "compared_commits" in payload:
            # Снимок в ответе обязан покрывать все отклонённые коммиты миссии:
            # новые sibling-SHA сюда попадают только из обновлённого промпта.
            unaccounted = [sha for sha in rejected_shas if sha.lower() not in accounted]
        else:
            known = {sha.lower() for sha in prompt_rejected_shas}
            unaccounted = [sha for sha in rejected_shas
                           if sha.lower() not in known and sha.lower() not in accounted]
        if unaccounted:
            raise ValidationError(
                f"{field}: после открытия этого аудиторского шага отклонены новые коммиты, не учтённые "
                f"в ответе: {', '.join(unaccounted)}. Молча считать их сравненными нельзя: ответ не "
                "применён, замечания не потеряны (шаг открыт). Получите prompt этого же шага заново и "
                "в новом ответе каждый такой SHA либо оставьте в compared_commits после сравнения, "
                "либо перечислите в unavailable_commits; повтор после обновления безопасен."
            )
    return shas


def _read_sha_list(payload: dict[str, Any], field: str, rejected_shas: list[str]) -> list[str]:
    """Необязательный снимок сравненных отклонённых коммитов (параллельный аудит)."""
    if payload.get(field) is None:
        return []
    shas = [require_sha(item, f"{field}[{index}]")
            for index, item in enumerate(require_texts(payload[field], field, allow_empty=True))]
    _require_unique(shas, f"{field}: SHA")
    unknown = [sha for sha in shas if sha not in rejected_shas]
    if unknown:
        raise ValidationError(f"{field}: в этой миссии не отклоняли {', '.join(unknown)}")
    return shas


def _about_result(card: dict[str, Any], critical: list[dict[str, str]]) -> list[dict[str, str]]:
    """Новые проблемы, которые есть или могут быть в самом проверяемом результате."""
    return [issue for issue in critical
            if issue["concerns"] == UNCLEAR or audit_checks(card["code_change"], issue["concerns"])]


def _check_issues_of_pass(card: dict[str, Any], critical: list[dict[str, str]], resolved: dict[str, str],
                          open_issues: list[dict[str, Any]],
                          already_closed_issues: Iterable[dict[str, Any]] = ()) -> list[str]:
    """Проверить, что pass не обходит критичные проблемы. Возвращает id тех, что он обязан закрыть.

    ``already_closed_issues`` сюда передаёт только store/process и только те
    записи, которые подпадают под окно этого шага: открыты не позже его
    открытия и закрыты sibling-проверкой позже. Это приближение по времени
    создания шага и закрытия проблемы, а не журнал выдачи или чтения промпта:
    программа не знает, какая проблема была фактически показана или прочитана
    аудитором. Их повторное подтверждение здесь допустимо, но запись о первом
    закрытии store не перезаписывает. Произвольно уже закрытая проблема
    (закрыта до открытия шага или открыта после него) подтверждением не
    становится.
    """
    if _about_result(card, critical):
        raise ValidationError(
            "pass несовместим с критичной проблемой безопасности, которая есть или может быть в проверяемом "
            "результате. Попросите аудитора вернуть валидный rework или clarification с тем же списком "
            "critical_security_issues: только тогда проблемы будут зафиксированы"
        )
    required = [issue["id"] for issue in open_issues if audit_checks(card["code_change"], issue["concerns"])]
    permitted_closed = [issue["id"] for issue in already_closed_issues
                        if audit_checks(card["code_change"], issue["concerns"]) and issue["id"] in resolved]
    others = [issue["id"] for issue in open_issues if issue["id"] not in required and issue["id"] in resolved]
    if others:
        raise ValidationError(
            f"resolved_security_issues: {', '.join(others)} — карточка этого не проверяет. "
            + ("Проблему в коде и неясную закрывает только аудит карточки с кодом, на точном SHA. "
               if not card["code_change"] else "Проблему в тексте закрывает только аудит карточки с текстом. ")
            + "Уберите её из списка: она останется открытой и этому pass не мешает"
        )
    unshown = [item for item in resolved
               if item not in required and item not in permitted_closed and item not in others]
    if unshown:
        raise ValidationError(
            f"resolved_security_issues: {', '.join(unshown)} — проблема вне окна этого шага, "
            "которую проверяет эта карточка (уже закрыта до открытия шага, открыта после него "
            "или относится к другой области). Программа не знает, какая проблема была фактически "
            "показана или прочитана аудитором: она лишь приближённо определяет это по времени "
            "создания шага и закрытия проблемы, а не по журналу выдачи или чтения промпта. "
            "Получите актуальный prompt этого же шага заново и проверьте ответ по нему: при "
            "этом отказе ничего не сохранено и замечания не потеряны (шаг остался открыт)."
        )
    unconfirmed = [item for item in required if item not in resolved]
    if unconfirmed:
        raise ValidationError(
            f"pass невозможен: не подтверждено закрытие критичных проблем{_listing(unconfirmed)}. Аудитору "
            "нужно вернуть валидный rework или clarification либо подтвердить закрытие каждой "
            "в resolved_security_issues с основанием"
        )
    return [*required, *[item for item in permitted_closed if item not in required]]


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


# --- роли проекта (Этап 4, card-1) -----------------------------------------------

ROLE_TYPES = ("executor", "audit", "curator")

# Встроенная роль process_curator: только skills/docs-процессные пути.
BUILTIN_PROCESS_CURATOR = {
    "id": "process_curator",
    "role_type": "curator",
    "allowed_paths": ["skills/**", "docs/process/**"],
    "min_commands": [],
    "built_in": True,
}


def read_role(value: Any, where: str) -> dict[str, Any]:
    """Разобрать запись роли проекта: id, role_type, allowed_paths, min_commands."""
    if not isinstance(value, dict):
        raise ValidationError(f"{where}: ожидается JSON-объект")
    required = {"id", "role_type", "allowed_paths"}
    optional = {"min_commands"}
    require_keys(value, required, optional, where)
    role_id = require_id(value["id"], f"{where}.id")
    role_type = require_choice(value["role_type"], f"{where}.role_type", ROLE_TYPES)
    allowed_paths = _read_paths(value["allowed_paths"], f"{where}.allowed_paths", allow_empty=False)
    min_commands: list[str] = []
    if "min_commands" in value:
        min_commands = require_texts(value["min_commands"], f"{where}.min_commands", allow_empty=True)
    return {"id": role_id, "role_type": role_type, "allowed_paths": allowed_paths,
            "min_commands": min_commands, "built_in": False}


def require_role_allowed_paths(card_allowed_paths: list[str], role: dict[str, Any],
                               card_id: str) -> None:
    """Проверить, что все allowed_paths карточки лежат внутри glob-шаблонов роли.

    Каждый шаблон карточки должен быть покрыт хотя бы одним шаблоном роли:
    либо совпадать, либо быть подчинённым (fnmatch). Иначе карточка получает
    право писать файлы, которые роль не разрешает.
    """
    role_patterns = role["allowed_paths"]
    for card_path in card_allowed_paths:
        if not _path_covered_by_role(card_path, role_patterns):
            raise ValidationError(
                f"cards: allowed_paths карточки {card_id} выходят за пределы роли "
                f"{role['id']}: путь «{card_path}» не покрыт glob-шаблонами роли "
                f"({', '.join(role_patterns)}).")


def _path_covered_by_role(card_path: str, role_patterns: list[str]) -> bool:
    """Покрыт ли шаблон карточки хотя бы одним glob-шаблоном роли.

    Проверка смотрит на шаблон карточки целиком, не на отдельные файлы:
    карточка с ``arena_orchestrator/**`` должна быть покрыта ролью, у которой
    есть шаблон ``arena_orchestrator/**`` или ``**`` (иначе карточка получит
    право записи шире, чем разрешает роль).
    """
    normalized = _normalize_repo_path(card_path)
    if not normalized or normalized == ".." or normalized.startswith("../"):
        return False
    for raw_pattern in role_patterns:
        pattern = _normalize_repo_path(raw_pattern)
        if not pattern or pattern == ".." or pattern.startswith("../"):
            continue
        # Шаблон роли «**» покрывает всё.
        if pattern == "**":
            return True
        # Точное совпадение.
        if normalized == pattern:
            return True
        # Шаблон роли — директория или более широкий glob: шаблон карточки
        # должен совпасть через fnmatch с ролью или лежать внутри её.
        if fnmatch.fnmatchcase(normalized, pattern):
            return True
        # Роль с ``**/`` — покрывает шаблон карточки, если его хвост совпадает.
        if pattern.startswith("**/") and fnmatch.fnmatchcase(normalized, pattern[3:]):
            return True
        # Шаблон роли — директория: шаблон карточки начинается с неё.
        role_dir = pattern[:-3].rstrip("/") if pattern.endswith("/**") else pattern.rstrip("/")
        if role_dir and (normalized == role_dir or normalized.startswith(role_dir + "/")):
            return True
    return False


def check_card_role(card: dict[str, Any], roles: list[dict[str, Any]]) -> dict[str, Any]:
    """Найти роль карточки и проверить, что её allowed_paths в пределах роли.

    Возвращает найденную роль. Карточка без role_id (отсутствует или null)
    отклоняется: вызывающий код пропускает эту проверку только в явном
    legacy-пути (роли не переданы вовсе — roles=None), а не по молчанию.
    """
    role_id = card.get("role_id")
    if role_id is None:
        raise ValidationError(
            f"cards: карточка {card['id']} не указывает role_id: proposal v2 обязан "
            "привязывать каждую карточку к роли проекта.")
    if not isinstance(role_id, str):
        raise ValidationError(f"cards: карточка {card['id']}: role_id должен быть строкой")
    role = next((r for r in roles if r["id"] == role_id), None)
    if role is None:
        available = [r["id"] for r in roles]
        raise ValidationError(
            f"cards: карточка {card['id']} ссылается на роль «{role_id}», которой нет "
            f"в проекте{_listing(available)}.")
    require_role_allowed_paths(card.get("allowed_paths") or [], role, card["id"])
    return role
