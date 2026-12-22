"""Правила процесса: стадии, пределы и переходы между шагами.

Модуль не обращается к базе. По состоянию миссии (``view``, его собирает
``Store``) и ответу агента он либо отказывает, либо описывает переход.
Из того же ``view`` строится промпт, поэтому требования промпта и проверка
ответа не расходятся.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from . import answers
from .errors import ValidationError

# Пределы независимы: разъяснение не тратит попытку, а новая попытка не
# возвращает израсходованные разъяснения.
MAX_ATTEMPTS = 3
MAX_CLARIFICATIONS = 3

PROPOSAL = "mission_proposal"
EXECUTOR = "awaiting_executor"
AUDITOR = "awaiting_auditor"
CLARIFICATION = "awaiting_clarification"
FINAL = "awaiting_final_acceptance"
COMPLETED = "completed"
STOPPED = "stopped"

EXPECTED_ANSWER = {
    PROPOSAL: "mission_proposal",
    EXECUTOR: "executor_result",
    AUDITOR: "auditor_result",
    CLARIFICATION: "clarification_answer",
    FINAL: "final_acceptance",
}

_NEXT_ACTION = {
    PROPOSAL: "Передайте Reviewer промпт из команды prompt.",
    EXECUTOR: "Передайте Executor промпт из команды prompt.",
    AUDITOR: "Откройте новую чистую сессию Auditor и передайте ей промпт из команды prompt.",
    CLARIFICATION: "Передайте Reviewer промпт с вопросом аудитора из команды prompt.",
    FINAL: "Передайте Reviewer промпт итоговой приёмки из команды prompt.",
    COMPLETED: "Миссия завершена. Следующую начинает владелец командой new-mission.",
    STOPPED: "Миссия остановлена и ждёт решения владельца: изучите history; "
             "новую миссию начинает команда new-mission.",
}


@dataclass(frozen=True)
class Transition:
    """Переход, который вызывает принятый ответ.

    ``None`` в ``card_index``, ``attempt`` и ``clarifications_used`` значит
    «счётчик миссии не меняется».
    """

    event: str
    stage: str
    details: dict[str, Any] = field(default_factory=dict)
    card_index: int | None = None
    attempt: int | None = None
    clarifications_used: int | None = None
    audited_step_id: str | None = None
    proposal: dict[str, Any] | None = None
    opened_issues: list[dict[str, str]] = field(default_factory=list)
    closed_issues: dict[str, str] = field(default_factory=dict)
    stop_kind: str | None = None
    stop_reason: str | None = None
    warning: str | None = None


def next_action(stage: str, paused: bool) -> str:
    if paused:
        return "Процесс приостановлен. Продолжить: команда resume."
    return _NEXT_ACTION[stage]


def decide(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    """Проверить ответ на текущий шаг и определить переход."""
    return _DECISIONS[view["step"]["stage"]](view, payload)


def answer_template(view: dict[str, Any]) -> dict[str, Any]:
    """Шаблон ответа для текущего шага."""
    step, record = view["step"], view["current"]
    envelope = {"project_id": view["project"]["id"], "mission_id": view["mission"]["id"],
                "step_id": step["id"]}
    if record is not None:
        envelope.update(card_id=record["card"]["id"], attempt=step["attempt"])
    if step["stage"] == PROPOSAL:
        return answers.proposal_template(envelope)
    if step["stage"] == EXECUTOR:
        return answers.executor_template(envelope, record["card"])
    if step["stage"] == AUDITOR:
        return answers.auditor_template(envelope, record["card"], _ids(record["remarks"]),
                                        _ids(split_issues(view)[0]), concerns=possible_concerns(view),
                                        compare=bool(commits_to_compare(view)))
    if step["stage"] == CLARIFICATION:
        return answers.clarification_template(envelope)
    return answers.final_template(envelope, _card_ids(view), possible_concerns(view))


# --- решения по стадиям ----------------------------------------------------------------

def _decide_proposal(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    proposal = answers.read_proposal(payload)
    stuck = _unchecked_by(proposal["cards"], view["open_issues"])
    return Transition(
        event="mission_proposal_applied", stage=EXECUTOR,
        details={"goal": proposal["goal"], "cards": [card["id"] for card in proposal["cards"]]},
        card_index=0, attempt=1, clarifications_used=0, proposal=proposal,
        warning=None if not stuck else (
            f"В плане нет карточки, аудит которой закрыл бы {', '.join(_ids(stuck))}: принять такую миссию будет "
            f"нельзя. {_WHO_CLOSES} Если это не намеренно, остановите миссию командой stop и начните новую, "
            "попросив Reviewer добавить такую карточку."),
    )


def _decide_executor(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    step, record = view["step"], view["current"]
    card = record["card"]
    result = answers.read_executor_result(payload, card, step["attempt"])
    if card["code_change"]:
        _require_new_commit(view, result["sha"])
    return Transition(
        event="executor_result_applied", stage=AUDITOR,
        details={"card_id": card["id"], "attempt": step["attempt"], "base_sha": record["base_sha"], **result},
        audited_step_id=step["id"],
        warning=None if result["pushed"] is not False else (
            f"Исполнитель не отправил ветку {result['branch']}: аудитор не сможет получить коммит. "
            "Сначала отправьте её или попросите об этом исполнителя."),
    )


def _decide_auditor(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    step, record, result = view["step"], view["current"], view["result"]
    card = record["card"]
    audit = answers.read_auditor_result(
        payload, card, step["attempt"], audited_sha=result["sha"], remark_ids=_ids(record["remarks"]),
        open_issues=view["open_issues"], concerns=possible_concerns(view),
        rejected_shas=[item["sha"] for item in commits_to_compare(view)],
    )
    details = {"card_id": card["id"], "attempt": step["attempt"],
               "audited_step_id": step["audited_step_id"], "sha": result["sha"]}
    if audit["unavailable_commits"]:
        details["unavailable_commits"] = audit["unavailable_commits"]
    # Общее для всех вердиктов: без pass список закрытых проблем всегда пуст.
    common = {"event": f"auditor_{audit['verdict']}", "details": details, "warning": _audit_warning(view, audit),
              "opened_issues": audit["critical"], "closed_issues": audit["resolved_issues"]}

    if audit["verdict"] == "pass":
        if record["number"] < record["total"]:
            return Transition(**common, stage=EXECUTOR, card_index=record["number"], attempt=1,
                              clarifications_used=0)
        return Transition(**common, stage=FINAL)

    if audit["verdict"] == "rework":
        if step["attempt"] >= MAX_ATTEMPTS:
            return Transition(**common, stage=STOPPED, stop_kind="attempts_exhausted",
                              stop_reason=f"Карточка {card['id']}: исчерпаны попытки ({MAX_ATTEMPTS}).")
        return Transition(**common, stage=EXECUTOR, attempt=step["attempt"] + 1)

    used = view["mission"]["clarifications_used"]
    if used >= MAX_CLARIFICATIONS:
        return Transition(**common, stage=STOPPED, stop_kind="clarifications_exhausted",
                          stop_reason=f"Карточка {card['id']}: исчерпаны разъяснения ({MAX_CLARIFICATIONS}); "
                                      "последний вопрос аудитора остался без ответа.")
    return Transition(**common, stage=CLARIFICATION, clarifications_used=used + 1,
                      audited_step_id=step["audited_step_id"])


def _decide_clarification(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    step, card = view["step"], view["current"]["card"]
    answers.read_clarification_answer(payload, card, step["attempt"])
    # Проверяется тот же результат, но это новый шаг: прежний pass к нему не подойдёт.
    return Transition(
        event="clarification_answer_applied", stage=AUDITOR,
        details={"card_id": card["id"], "attempt": step["attempt"],
                 "audited_step_id": step["audited_step_id"], "sha": view["result"]["sha"]},
        audited_step_id=step["audited_step_id"],
    )


def _decide_final(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    final = answers.read_final_acceptance(payload, card_ids=_card_ids(view),
                                          open_issue_ids=_ids(view["open_issues"]),
                                          concerns=possible_concerns(view))
    details = {"decision": final["decision"], "sha": view["mission"]["result_sha"]}
    if final["decision"] == "accept":
        return Transition(event="final_acceptance_applied", stage=COMPLETED, details=details)
    return Transition(event="final_acceptance_applied", stage=STOPPED, details=details,
                      opened_issues=final["critical"], warning=_text_warning(final["critical"]),
                      stop_kind="final_rejected",
                      stop_reason="Reviewer отклонил миссию при итоговой приёмке.")


_DECISIONS: dict[str, Callable[[dict[str, Any], dict[str, Any]], Transition]] = {
    PROPOSAL: _decide_proposal,
    EXECUTOR: _decide_executor,
    AUDITOR: _decide_auditor,
    CLARIFICATION: _decide_clarification,
    FINAL: _decide_final,
}


# --- критичные проблемы -------------------------------------------------------------------

_WHO_CLOSES = ("Проблему в коде и неясную закрывает только аудит карточки с кодом, проблему в тексте — аудит "
               "карточки с текстом.")


def possible_concerns(view: dict[str, Any]) -> tuple[str, ...]:
    """Чего может касаться новая проблема: текста — только если участнику показали текст исполнителя."""
    seen = view["cards"] if view["current"] is None else view["cards"][:view["current"]["number"]]
    if all(record["card"]["code_change"] for record in seen):
        return answers.CODE, answers.UNCLEAR
    return answers.CONCERNS


def split_issues(view: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Открытые проблемы проекта: те, что проверяет аудит текущей карточки, и остальные."""
    others = _unchecked_by([view["current"]["card"]], view["open_issues"])
    return [issue for issue in view["open_issues"] if issue not in others], others


def _unchecked_by(cards: list[dict[str, Any]], issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [issue for issue in issues
            if not any(answers.audit_checks(card["code_change"], issue["concerns"]) for card in cards)]


def _audit_warning(view: dict[str, Any], audit: dict[str, Any]) -> str | None:
    """Что владельцу важно узнать сразу: какие проблемы остались открытыми и чего аудитор не увидел."""
    card = view["current"]["card"]
    later = [record["card"] for record in view["cards"][view["current"]["number"]:]]
    left = split_issues(view)[1] if audit["verdict"] == "pass" else []
    new = _unchecked_by([card], audit["critical"])
    parts: list[str | None] = []
    if left or new:
        names = [*_ids(left), *(["новые из этого ответа"] if new else [])]
        parts.append(f"Аудит карточки {card['id']} не закрывает критичные проблемы: {', '.join(names)}. Они "
                     f"открыты, и до их закрытия accept невозможен. {_WHO_CLOSES}")
        if _unchecked_by(later, [*left, *new]):
            parts.append("Дальше в этой миссии подходящей карточки нет, поэтому принять её не удастся: проблема "
                         "перейдёт в следующую миссию.")
    parts.append(_text_warning(audit["critical"]))
    if audit["unavailable_commits"]:
        parts.append(f"Аудитор не получил отклонённые коммиты {', '.join(audit['unavailable_commits'])}: не "
                     "вернулся ли тот же код, он не сравнил. Решите, достаточно ли вам этого.")
    return " ".join(part for part in parts if part) or None


def _text_warning(new_issues: list[dict[str, str]]) -> str | None:
    """Чего касается проблема, решает агент, а «text» снимает проверку кода. Поэтому владелец узнаёт об этом сразу."""
    if not any(issue["concerns"] == answers.TEXT for issue in new_issues):
        return None
    return ("Новая проблема отнесена только к тексту: её закроет проверка текста, кода при этом никто не увидит. "
            "Прочитайте её описание в status. Если она может быть и в коде, выполните issue-type --concerns code.")


# --- коммиты -------------------------------------------------------------------------------

def commits_to_compare(view: dict[str, Any]) -> list[dict[str, Any]]:
    """Отклонённые коммиты, с которыми аудитор сравнивает текущий результат. Тексту они не нужны."""
    return rejected_commits(view) if view["current"]["card"]["code_change"] else []


def rejected_commits(view: dict[str, Any]) -> list[dict[str, Any]]:
    """Коммиты, отклонённые аудиторами в этой миссии, — на любой её карточке."""
    return [{"sha": item["sha"], "card_id": record["card"]["id"], "attempt": item["attempt"]}
            for record in view["cards"] for item in record["rejected"] if item["sha"]]


def _require_new_commit(view: dict[str, Any], sha: str) -> None:
    """Результат карточки с кодом — новый коммит: не база, не принятый и не отклонённый.

    Сравниваются только SHA. Происхождение коммита и его содержимое проверяет аудитор.
    """
    known = {view["mission"]["base_sha"]}
    known.update(record["accepted"]["sha"] for record in view["cards"] if record["accepted"])
    if sha in known:
        raise ValidationError(
            f"sha: {sha} — базовый или уже принятый коммит миссии, изменений этой карточки в нём нет"
        )
    for rejected in rejected_commits(view):
        if sha == rejected["sha"]:
            raise ValidationError(
                f"sha: {sha} уже отклонён аудитором (карточка {rejected['card_id']}, попытка "
                f"{rejected['attempt']}) и в этой миссии больше не принимается. Нужен новый коммит; несогласие "
                "с замечанием можно подтвердить, например, новым тестом"
            )


def _ids(items: list[dict[str, Any]]) -> list[str]:
    return [item["id"] for item in items]


def _card_ids(view: dict[str, Any]) -> list[str]:
    return [record["card"]["id"] for record in view["cards"]]
