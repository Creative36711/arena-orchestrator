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
    opened_issues: list[str] = field(default_factory=list)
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
                                        _ids(view["open_issues"]))
    if step["stage"] == CLARIFICATION:
        return answers.clarification_template(envelope)
    return answers.final_template(envelope, _card_ids(view))


# --- решения по стадиям ----------------------------------------------------------------

def _decide_proposal(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    proposal = answers.read_proposal(payload)
    return Transition(
        event="mission_proposal_applied", stage=EXECUTOR,
        details={"goal": proposal["goal"], "cards": [card["id"] for card in proposal["cards"]]},
        card_index=0, attempt=1, clarifications_used=0, proposal=proposal,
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
        payload, card, step["attempt"], audited_sha=result["sha"],
        remark_ids=_ids(record["remarks"]), open_issue_ids=_ids(view["open_issues"]),
    )
    details = {"card_id": card["id"], "attempt": step["attempt"],
               "audited_step_id": step["audited_step_id"], "sha": result["sha"]}
    warning = None if card["code_change"] or not audit["critical"] else (
        f"Карточка {card['id']} не меняет код. Если критичная проблема в коде, остановите миссию командой "
        "stop и начните новую: незакрытая проблема перейдёт в неё.")

    if audit["verdict"] == "pass":
        if record["number"] < record["total"]:
            return Transition(event="auditor_pass", stage=EXECUTOR, details=details,
                              card_index=record["number"], attempt=1, clarifications_used=0,
                              closed_issues=audit["resolved_issues"])
        return Transition(event="auditor_pass", stage=FINAL, details=details,
                          closed_issues=audit["resolved_issues"])

    if audit["verdict"] == "rework":
        if step["attempt"] >= MAX_ATTEMPTS:
            return Transition(event="auditor_rework", stage=STOPPED, details=details,
                              opened_issues=audit["critical"], stop_kind="attempts_exhausted",
                              stop_reason=f"Карточка {card['id']}: исчерпаны попытки ({MAX_ATTEMPTS}).")
        return Transition(event="auditor_rework", stage=EXECUTOR, details=details, warning=warning,
                          attempt=step["attempt"] + 1, opened_issues=audit["critical"])

    used = view["mission"]["clarifications_used"]
    if used >= MAX_CLARIFICATIONS:
        return Transition(event="auditor_clarification", stage=STOPPED, details=details,
                          opened_issues=audit["critical"], stop_kind="clarifications_exhausted",
                          stop_reason=f"Карточка {card['id']}: исчерпаны разъяснения ({MAX_CLARIFICATIONS}); "
                                      "последний вопрос аудитора остался без ответа.")
    return Transition(event="auditor_clarification", stage=CLARIFICATION, details=details, warning=warning,
                      clarifications_used=used + 1, audited_step_id=step["audited_step_id"],
                      opened_issues=audit["critical"])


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
                                          open_issue_ids=_ids(view["open_issues"]))
    details = {"decision": final["decision"], "sha": view["mission"]["result_sha"]}
    if final["decision"] == "accept":
        return Transition(event="final_acceptance_applied", stage=COMPLETED, details=details)
    return Transition(event="final_acceptance_applied", stage=STOPPED, details=details,
                      opened_issues=final["critical"], stop_kind="final_rejected",
                      stop_reason="Reviewer отклонил миссию при итоговой приёмке.")


_DECISIONS: dict[str, Callable[[dict[str, Any], dict[str, Any]], Transition]] = {
    PROPOSAL: _decide_proposal,
    EXECUTOR: _decide_executor,
    AUDITOR: _decide_auditor,
    CLARIFICATION: _decide_clarification,
    FINAL: _decide_final,
}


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
