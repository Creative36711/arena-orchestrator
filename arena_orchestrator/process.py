"""Правила процесса: стадии, пределы и переходы между шагами.

Модуль не обращается к базе. По состоянию миссии (``view``, его собирает
``Store``) и ответу агента он либо отказывает, либо описывает переход.
Из того же ``view`` строится промпт, поэтому требования промпта и проверка
ответа не расходятся.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Callable

from . import answers
from .errors import StateError, ValidationError

# Пределы независимы: разъяснение не тратит попытку, а новая попытка не
# возвращает израсходованные разъяснения.
MAX_ATTEMPTS = 3
MAX_CLARIFICATIONS = 3
# Бюджет ревизий разделён (card-5, п.2):
# - spec-ревизия (любое изменение кроме чистого расширения paths): макс 1
# - scope-ревизия (все поля прежние, allowed_paths строго шире): макс 2
# Scope не тратит spec-счётчик. Старые записи revisions считаются spec.
MAX_SPEC_REVISIONS = 1
MAX_SCOPE_REVISIONS = 2

PROPOSAL = "mission_proposal"
EXECUTOR = "awaiting_executor"
AUDITOR = "awaiting_auditor"
CLARIFICATION = "awaiting_clarification"
# Шаг Reviewer по блокирующему executor_feedback (D-6): тот же адресат, что у
# clarification, но вопрос задал исполнитель до результата, а не аудит после.
FEEDBACK = "awaiting_feedback"
FINAL = "awaiting_final_acceptance"
COMPLETED = "completed"
STOPPED = "stopped"
# Этап миссии в параллельном режиме, пока карточки идут независимыми цепочками
# executor/auditor. У каждого шага свой этап; этап миссии один и этот.
PARALLEL = "parallel_execution"

SEQUENTIAL = "sequential"
PARALLEL_MODE = "parallel"
EXECUTION_MODES = (SEQUENTIAL, PARALLEL_MODE)

ROLE_REVIEWER = "reviewer"
ROLE_EXECUTOR = "executor"
ROLE_AUDITOR = "auditor"
ROLES = (ROLE_REVIEWER, ROLE_EXECUTOR, ROLE_AUDITOR)

STAGE_ROLE = {
    PROPOSAL: ROLE_REVIEWER,
    EXECUTOR: ROLE_EXECUTOR,
    AUDITOR: ROLE_AUDITOR,
    CLARIFICATION: ROLE_REVIEWER,
    FEEDBACK: ROLE_REVIEWER,
    FINAL: ROLE_REVIEWER,
}

SESSION_LABEL_NOTE = (
    "Метка — только справочная пометка владельца для поиска сессии: "
    "она не подтверждает личность, независимость аудитора или выполнение работы и не заменяет step_id."
)
# Тот же смысл для английского промпта: смысл метки не зависит от языка инструкций.
SESSION_LABEL_NOTE_EN = (
    "The label is only the owner's reference mark for finding a session: "
    "it does not confirm identity, auditor independence or that the work was done, and it never replaces step_id."
)
SESSION_LABEL_SCOPE_NOTE = (
    "Метки сессий — только справочные пометки владельца для поиска чатов Arena; "
    "оркестратор не создаёт и не переименовывает чаты, а метки не подтверждают "
    "личность, независимость аудитора или выполнение работы и не заменяют step_id."
)

EXPECTED_ANSWER = {
    PROPOSAL: "mission_proposal",
    EXECUTOR: "executor_result",
    AUDITOR: "auditor_result",
    CLARIFICATION: "clarification_answer",
    FEEDBACK: "feedback_resolution",
    FINAL: "final_acceptance",
}

_NEXT_ACTION = {
    PROPOSAL: "Передайте Reviewer промпт из команды prompt.",
    EXECUTOR: "Передайте Executor промпт из команды prompt.",
    AUDITOR: "Откройте новую чистую сессию Auditor и передайте ей промпт из команды prompt.",
    CLARIFICATION: "Передайте Reviewer промпт с вопросом аудитора из команды prompt.",
    FEEDBACK: ("Передайте Reviewer промпт из команды prompt: там либо блокирующий feedback "
               "исполнителя, либо варианты возобновления после physical_blocker."),
    FINAL: "Передайте Reviewer промпт итоговой приёмки из команды prompt.",
    PARALLEL: ("Параллельная миссия: промпт каждой готовой карточки выдаёт команда prompt "
               "с --step <id> или --card <id>."),
    COMPLETED: "Миссия завершена. Следующую без цели владельца начинает команда next-mission "
               "(база — принятый результат этой миссии); обычную миссию по-прежнему начинает new-mission.",
    STOPPED: "Миссия остановлена и ждёт решения владельца: изучите history; "
             "новую миссию начинает команда new-mission.",
}


class StartRefused(ValidationError):
    """Отказ гейта старта B0: миссия ещё не стартовала, ответ не дефектен.

    Отдельный тип нужен, чтобы операторские пути (cli apply/watch) не
    карантинили годный ответ: образец — _StartGateRefused в cli, поднятый до
    уровня ядра, чтобы apply, watch, validate и интерфейс отвечали одинаково.
    """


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
    # Новая версия одной карточки (resolution revise_card): store заменяет её
    # в cards_json, не трогая остальные карточки и цель миссии.
    revised_card: dict[str, Any] | None = None
    # card-5: вид ревизии — spec или scope;None если не ревизия
    revision_kind: str | None = None
    # D-016: fix-карточки возврата миссии на доработку: store дописывает их
    # в конец cards_json и открывает работу с первой (последовательная) или
    # со всех готовых (параллельная). covers_remarks в cards_json не хранится.
    fix_cards: list[dict[str, Any]] | None = None
    # D-7: переход в blocked (физический блокер или исчерпан лимит вопросов).
    # Stage при этом — шаг-продолжение: store открывает его, но миссия в
    # blocked не выдаёт промпты и не принимает ответы до resume владельца;
    # тот же открытый шаг и счётчики продолжают работу после resume.
    blocked: bool = False
    # Тексты минорных замечаний pass аудитора (D-11): store регистрирует их
    # в minor_remarks с номерами minor-N в той же транзакции. Только pass:
    # rework-замечания идут прежним потоком remark-N/resolved_remarks.
    minor_remarks: list[str] = field(default_factory=list)
    opened_issues: list[dict[str, str]] = field(default_factory=list)
    closed_issues: dict[str, str] = field(default_factory=dict)
    stop_kind: str | None = None
    stop_reason: str | None = None
    warning: str | None = None


def role_of(stage: str) -> str:
    """Роль агента для этапа шага."""
    return STAGE_ROLE[stage]


def next_action(stage: str, paused: bool) -> str:
    if paused:
        return "Процесс приостановлен. Продолжить: команда resume."
    return _NEXT_ACTION[stage]


def open_after_end(stage: str, issue_ids: list[str]) -> str:
    """Что сказать об открытых проблемах, когда миссия закончена. Сама собой проверка не повторится."""
    names = ", ".join(issue_ids)
    if stage == COMPLETED:
        return (f"Но критичные проблемы открыты: {names}. Приёмка этого не учитывала и не повторялась: закрыть их "
                "может только проверка в новой миссии.")
    return f"Открытые критичные проблемы перейдут в неё: {names}. До их закрытия принять её будет нельзя."


def is_parallel(view: dict[str, Any]) -> bool:
    """Режим миссии из вида шага. Старые виды без поля считаются последовательными."""
    return view["mission"].get("execution_mode") == PARALLEL_MODE


def is_bootstrap(view: dict[str, Any]) -> bool:
    """Планировочная первая миссия. Старые виды без поля — обычные миссии."""
    return bool(view["mission"].get("bootstrap"))


def is_arbiter_step(view: dict[str, Any]) -> bool:
    """Шаг Arbiter: стадия AUDITOR, но проверяемый результат — прошлой попытки.

    Обычный шаг аудитора всегда проверяет результат той же попытки, что стоит
    на шаге; шаг Arbiter открывается после спора (blocking dispute feedback)
    и судит результат предыдущей попытки, поэтому его ``audited_step_id``
    ведёт на результат с меньшим номером попытки. Других auditor-шагов с таким
    расхождением нет (clarification переаудитит тот же результат с тем же
    номером попытки), и маркер не требует новых полей во view.
    """
    result = view.get("result")
    return bool(result) and result.get("attempt") != view["step"]["attempt"]


def card_snapshot(record: dict[str, Any]) -> dict[str, Any]:
    """Глубокая копия карточки из записи — снимок для промптов.

    Возвращает копию, а не алиас: мутация снимка не влияет на record['card'].
    Используется при сборке промптов Reviewer (feedback, clarification), чтобы
    Reviewer видел все поля карточки и мог собрать revise_card без обращения
    к базе.
    """
    return copy.deepcopy(record.get("card", {}))


def classify_revision(old_card: dict[str, Any], new_card: dict[str, Any]) -> str:
    """Классифицировать ревизию карточки: scope или spec.

    Scope-ревизия: все поля (кроме allowed_paths и version) дословно прежние И
    allowed_paths строго шире (все прежние пути сохранены, хотя бы один добавлен).
    Не тратит spec-счётчик. Всё остальное — spec-ревизия.

    Опущенные наследуемые поля (role_id, depends_on) не считаются изменением:
    ``_read_revised_card`` их наследует от старой карточки, и та же
    классификация обязана получаться и по распарсенной карточке, и по сырому
    payload без этих полей (finding-2). Явно переданное значение (включая
    ``role_id: None``) изменением остаётся.
    """
    # Сравнение по нормализованным путям — тем же, что у разобранной карточки:
    # "./arena/x.py" и "arena/x.py" — один прежний путь, а не потеря плюс добавка
    old_paths = {answers._normalize_repo_path(str(path))
                 for path in old_card.get("allowed_paths") or []} - {""}
    new_paths = {answers._normalize_repo_path(str(path))
                 for path in new_card.get("allowed_paths") or []} - {""}
    # allowed_paths должны быть строго шире (все прежние сохранены + новые)
    if not new_paths > old_paths:
        return "spec"
    # Все поля КРОМЕ allowed_paths и version должны быть идентичны
    skip = {"version", "allowed_paths"}
    old_fields = {k: v for k, v in old_card.items() if k not in skip}
    new_fields = {k: v for k, v in new_card.items() if k not in skip}
    # Опущенное наследуемое поле равно прежнему значению
    for field in ("role_id", "depends_on"):
        if field not in new_fields and field in old_fields:
            new_fields[field] = old_fields[field]
    # Отсутствие depends_on и пустой список зависимостей — одно и то же
    if old_fields.get("depends_on") in (None, []) and new_fields.get("depends_on") in (None, []):
        old_fields.pop("depends_on", None)
        new_fields.pop("depends_on", None)
    if old_fields.get("role_id") is None and new_fields.get("role_id") is None:
        old_fields.pop("role_id", None)
        new_fields.pop("role_id", None)
    if old_fields != new_fields:
        return "spec"
    return "scope"


def reject_executor_chat_question(payload: dict[str, Any]) -> None:
    """Отказ, если summary — это вопрос Reviewer.

    Вопрос Executor в summary — невалидный ход при любой длине и любом числе
    строк. Вопросы — только через blocking executor_feedback. Проверяем наличие
    вопросительного знака: он может быть в конце строки, перед переносом, или
    в конце предложения внутри строки.
    """
    summary = (payload.get("summary") or "").strip()
    if not summary:
        return
    import re
    # Ищем вопросительный знак: в конце строки, перед переносом, или как конец предложения
    # Паттерн: ? не внутри слова, а как знак препинания (после пробела/начала или буквы)
    if re.search(r'\?', summary):
        raise ValidationError(
            "summary: ответ исполнителя не может содержать вопросов. Для вопросов к Reviewer "
            "используйте executor_feedback (поля kind, message, blocking: true). "
            "Вопросы в summary — невалидный ход при любой длине и числе строк.")


# Правило автономности Reviewer (требование владельца D-023):
# Reviewer решает самостоятельно и владельца не спрашивает. Единственная
# эскалация — physical_blocker по внешнему ресурсу.
REVIEWER_AUTONOMY_NOTE = (
    "Reviewer decides independently and does not ask the owner. The only\n"
    "escalation path is physical_blocker for an external resource."
)


def decide(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    """Проверить ответ на текущий шаг и определить переход."""
    if is_parallel(view):
        return _PARALLEL_DECISIONS[view["step"]["stage"]](view, payload)
    return _DECISIONS[view["step"]["stage"]](view, payload)


def answer_template(view: dict[str, Any]) -> dict[str, Any]:
    """Шаблон ответа для текущего шага."""
    step, record = view["step"], view["current"]
    envelope = {"project_id": view["project"]["id"], "mission_id": view["mission"]["id"],
                "step_id": step["id"]}
    if record is not None:
        envelope.update(card_id=record["card"]["id"], attempt=step["attempt"])
    if step["stage"] == PROPOSAL:
        return answers.proposal_template(envelope, parallel=is_parallel(view),
                                         bootstrap=is_bootstrap(view))
    if step["stage"] == EXECUTOR:
        return answers.executor_template(envelope, record["card"])
    if step["stage"] == AUDITOR:
        template = answers.arbiter_template if is_arbiter_step(view) else answers.auditor_template
        return template(envelope, record["card"], _ids(record["remarks"]),
                        _ids(split_issues(view)[0]), concerns=possible_concerns(view),
                        compare=bool(commits_to_compare(view)),
                        compared_shas=[item["sha"] for item in commits_to_compare(view)],
                        include_compared=is_parallel(view))
    if step["stage"] == CLARIFICATION:
        return answers.clarification_template(envelope)
    if step["stage"] == FEEDBACK:
        return answers.feedback_resolution_template(envelope)
    return answers.final_template(envelope, _card_ids(view), possible_concerns(view),
                                  parallel=is_parallel(view),
                                  minor_ids=_ids(view.get("open_minors", [])))


# --- решения по стадиям ----------------------------------------------------------------

def _decide_proposal(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    proposal = answers.read_proposal(payload, bootstrap=is_bootstrap(view),
                                     roles=view.get("roles"))
    declared = [card["id"] for card in proposal["cards"] if card.get("depends_on")]
    if declared:
        raise ValidationError(
            f"depends_on: карточки {', '.join(declared)} объявляют зависимости, но миссия не параллельная. "
            "Параллельный режим включается владельцем явно при создании миссии (new-mission --parallel); "
            "в последовательной миссии зависимости не выполняются и карточка получила бы промпт молча не тогда")
    details = {"goal": proposal["goal"], "cards": [card["id"] for card in proposal["cards"]]}
    if proposal.get("criteria"):
        details["criteria"] = proposal["criteria"]
    if proposal.get("plan") is not None:
        details["plan"] = proposal["plan"]
    return Transition(
        event="mission_proposal_applied", stage=EXECUTOR,
        details=details,
        card_index=0, attempt=1, clarifications_used=0, proposal=proposal,
        warning=_plan_warning(proposal["cards"], view["open_issues"]),
    )


def _coverage_context(view: dict[str, Any]) -> dict[str, Any]:
    """Критерии миссии, карточки-братья и роли проекта для проверки ревизии карточки.

    Критерии известны только по применённому proposal v2; у legacy v1 их нет,
    и ревизия идёт по прежним правилам. Проверка покрытия этими данными идёт
    в decide, то есть до любой записи: неудачная ревизия не трогает базу.
    Роли проекта (Этап 4) передаются для валидации role_id и allowed_paths
    при revise_card через clarification/feedback/arbiter пути.
    """
    return {"mission_criteria": view["mission"].get("criteria"),
            "sibling_cards": [record["card"] for record in view["cards"]],
            "project_roles": view.get("roles")}


def _pending_feedback(record: dict[str, Any]) -> dict[str, Any] | None:
    """Блокирующий feedback карточки, ожидающий resolution Reviewer."""
    return next((item for item in reversed(record.get("feedbacks") or [])
                 if item.get("status") == "pending"), None)


# Тупики процесса: их снимает Reviewer ответом или новой версией карточки
# (spec-ревизия — 1, scope-ревизия — 2 на карточку), пока бюджет не исчерпан.
# physical_blocker по ним — преждевременная эскалация: внешнего ресурса тут нет
# (критерий 4 карточки 6), и такой отказ называет правильный выход.
PROCESS_DEADLOCK_KINDS = ("question", "scope_request", "spec_conflict", "proposal", "dispute")


def is_resume_step(view: dict[str, Any]) -> bool:
    """Шаг возобновления после physical_blocker (маркер — стадия FEEDBACK без
    ожидающего feedback исполнителя).

    Обычный шаг Reviewer по feedback исполнителя всегда имеет pending-feedback
    в истории карточки: replay держит его pending до ответа этого шага. Шаг
    возобновления открывает движок сам после physical_blocker, и вопроса
    исполнителя у него нет — только варианты resume.
    """
    if view["step"]["stage"] != FEEDBACK:
        return False
    record = view.get("current")
    return record is not None and _pending_feedback(record) is None


def _require_physical_blocker_allowed(view: dict[str, Any], resolved: dict[str, Any],
                                      pending: dict[str, Any] | None = None) -> None:
    """physical_blocker — только внешний ресурс или неразрешимое противоречие.

    Тупик процесса (вопрос, scope, конфликт спеки, спор, предложение) снимается
    ответом Reviewer или новой версией карточки: пока бюджет ревизий не
    исчерпан, physical_blocker отклоняется — это не внешняя недоступность, а
    работа Reviewer. Исчерпанный бюджет — законная эскалация владельцу.
    """
    if resolved["resolution"] != "physical_blocker" or pending is None:
        return
    kind = pending.get("kind")
    if kind not in PROCESS_DEADLOCK_KINDS:
        return
    record = view["current"]
    spec_left = MAX_SPEC_REVISIONS - int(record.get("spec_revisions", record.get("revisions", 0)))
    scope_left = MAX_SCOPE_REVISIONS - int(record.get("scope_revisions", 0))
    if spec_left > 0 or scope_left > 0:
        raise ValidationError(
            "resolution: physical_blocker — только недоступный внешний ресурс или противоречие, "
            "которое Reviewer не может снять ни ответом, ни новой версией карточки. "
            f"Тупик процесса ({kind}) снимается ответом или revise_card: бюджет ревизий ещё не "
            f"исчерпан (spec {spec_left}, scope {scope_left}). Ответьте answer или revise_card, "
            "а physical_blocker оставьте для недоступного внешнего ресурса")


def _pending_dispute(record: dict[str, Any], attempt: int) -> dict[str, Any] | None:
    """Блокирующий спор исполнителя именно этой попытки, ещё никем не решённый."""
    return next((item for item in reversed(record.get("feedbacks") or [])
                 if item.get("status") == "pending" and item.get("kind") == "dispute"
                 and item.get("attempt") == attempt), None)


def _disputed_result(view: dict[str, Any], card: dict[str, Any],
                     before_attempt: int) -> tuple[str, int] | None:
    """Шаг исполнителя и попытка оспариваемого результата карточки.

    Спор подаётся вместо результата текущей попытки, поэтому оспаривается
    последний результат карточки раньше неё. ``executor_result_steps`` во view
    несёт step_id и кодовых, и текстовых результатов (у текстовых sha=None),
    поэтому спор по текстовой карточке находит свой результат так же, как
    по кодовой (см. _decide_executor_feedback); фолбэк на ``executor_results``
    — для hand-built view без нового ключа.
    """
    candidates = [item for item in (view.get("executor_result_steps")
                                     or view.get("executor_results") or [])
                  if item["card_id"] == card["id"] and item["attempt"] < before_attempt]
    if not candidates:
        return None
    latest = max(candidates, key=lambda item: item["attempt"])
    return latest["step_id"], latest["attempt"]


def _decide_executor_feedback(view: dict[str, Any], payload: dict[str, Any], *,
                              parallel: bool = False) -> Transition:
    """Feedback вместо результата: блокирующий открывает шаг Reviewer,
    неблокирующий — просто запись, и исполнитель продолжает ту же попытку.

    Блокирующий спор (kind=dispute) со второй попытки открывает шаг Arbiter
    (стадия AUDITOR по оспариваемому результату прошлой попытки), а не шаг
    Reviewer — для любой карточки: кодовой и текстовой, proposal v2 и legacy.
    Открытие шага Arbiter спором попытку не тратит: шаг судит прошлый результат
    задним числом, и вердикт уже решает, что с ним делать (UPHOLD_AUDITOR
    спишет попытку спора как обычный rework — см. _decide_arbiter). Спор до
    второй попытки или без прошлого результата идёт прежним путём Reviewer.
    """
    step, record = view["step"], view["current"]
    card = record["card"]
    feedback = answers.read_executor_feedback(payload, card, step["attempt"])
    details = {"card_id": card["id"], "attempt": step["attempt"], "feedback": feedback}
    subject = {"card_index": _subject(view)} if parallel else {}
    if feedback["blocking"] and feedback["kind"] == "dispute" and step["attempt"] >= 2:
        disputed = _disputed_result(view, card, step["attempt"])
        if disputed is not None:
            details["arbiter_dispute"] = True
            details["disputed_attempt"] = disputed[1]
            return Transition(event="executor_feedback_applied", stage=AUDITOR,
                              details=details, attempt=step["attempt"],
                              audited_step_id=disputed[0], **subject)
    if feedback["blocking"]:
        return Transition(event="executor_feedback_applied", stage=FEEDBACK, details=details,
                          audited_step_id=step["id"], **subject)
    return Transition(event="executor_feedback_applied", stage=EXECUTOR,
                      attempt=step["attempt"], details=details, **subject)


def _feedback_resolution_transition(view: dict[str, Any], resolved: dict[str, Any], *,
                                    parallel: bool = False) -> Transition:
    """Переход Reviewer по feedback исполнителя. Answer и revise_card возвращают
    исполнителя с тем же номером попытки: спор о спеке попытку не сжигает."""
    step, record = view["step"], view["current"]
    card = record["card"]
    pending = _pending_feedback(record)
    details = {"card_id": card["id"], "attempt": step["attempt"],
               "resolution": resolved["resolution"], "answer": resolved["answer"],
               "feedback_kind": pending["kind"] if pending else None}
    subject = {"card_index": _subject(view)} if parallel else {}
    if resolved["resolution"] == "physical_blocker":
        # D-6/D-7: physical_blocker — не мёртвый стоп и не возврат в тот же
        # замороженный шаг. Движок сам открывает шаг возобновления: Reviewer
        # (стадия FEEDBACK) после resume выбирает вариант — answer (продолжать
        # прерванный шаг как есть), revise_card (новая версия карточки) или
        # physical_blocker (блокер не снят). Попытка не тратится.
        details["resume"] = True
        return Transition(event="feedback_resolution_applied", stage=FEEDBACK,
                          attempt=step["attempt"], details=details, blocked=True,
                          stop_kind="physical_blocker", stop_reason=resolved["answer"], **subject)
    if resolved["resolution"] == "revise_card":
        details["card"] = resolved["card"]
        details["revision_kind"] = resolved.get("revision_kind") or classify_revision(card, resolved["card"])
    return Transition(event="feedback_resolution_applied", stage=EXECUTOR,
                      attempt=step["attempt"], details=details,
                      revised_card=resolved.get("card"),
                      revision_kind=details.get("revision_kind"), **subject)


def _decide_feedback(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    step, record = view["step"], view["current"]
    card = record["card"]
    pending = _pending_feedback(record)
    if pending is None:
        # Шаг возобновления после physical_blocker: вопроса исполнителя у него
        # нет, есть только варианты resume (см. _decide_resume).
        return _decide_resume(view, payload)
    resolved = answers.read_feedback_resolution(
        payload, card, step["attempt"],
        spec_revisions_used=record.get("spec_revisions", record.get("revisions", 0)),
        scope_revisions_used=record.get("scope_revisions", 0),
        pending_feedback=pending,
        rejected_shas=[item["sha"] for item in rejected_commits(view)],
        **_coverage_context(view))
    _require_physical_blocker_allowed(view, resolved, pending)
    return _feedback_resolution_transition(view, resolved)


def _decide_resume(view: dict[str, Any], payload: dict[str, Any], *, parallel: bool = False) -> Transition:
    """Шаг возобновления после physical_blocker: варианты resume решает Reviewer.

    answer — прерванный шаг продолжается как есть: исполнитель с тем же номером
    попытки или аудитор по тому же результату (это помнит audited_step_id шага
    возобновления). revise_card — новая версия карточки и исполнитель с той же
    попыткой: процессный тупик попытку не тратит. physical_blocker — блокер не
    снят, миссия остаётся blocked и шаг возобновления открывается снова.
    """
    step, record = view["step"], view["current"]
    card = record["card"]
    resolved = answers.read_feedback_resolution(
        payload, card, step["attempt"],
        spec_revisions_used=record.get("spec_revisions", record.get("revisions", 0)),
        scope_revisions_used=record.get("scope_revisions", 0),
        rejected_shas=[item["sha"] for item in rejected_commits(view)],
        **_coverage_context(view))
    _require_physical_blocker_allowed(view, resolved)
    details = {"card_id": card["id"], "attempt": step["attempt"], "resume": True,
               "resolution": resolved["resolution"], "answer": resolved["answer"]}
    subject = {"card_index": _subject(view)} if parallel else {}
    if resolved["resolution"] == "physical_blocker":
        details["resume_pending"] = True
        return Transition(event="resume_applied", stage=FEEDBACK, attempt=step["attempt"],
                          details=details, blocked=True, stop_kind="physical_blocker",
                          stop_reason=resolved["answer"], audited_step_id=step["audited_step_id"],
                          **subject)
    if resolved["resolution"] == "revise_card":
        details["card"] = resolved["card"]
        details["revision_kind"] = resolved.get("revision_kind") or classify_revision(card, resolved["card"])
        return Transition(event="resume_applied", stage=EXECUTOR, attempt=step["attempt"],
                          details=details, revised_card=resolved["card"],
                          revision_kind=details["revision_kind"], **subject)
    resumed = AUDITOR if step["audited_step_id"] else EXECUTOR
    details["resumed_stage"] = resumed
    return Transition(event="resume_applied", stage=resumed, attempt=step["attempt"],
                      details=details, audited_step_id=step["audited_step_id"], **subject)


# Репетиция B0 (Этап 3): до первого промпта Executor план можно перевыдать не
# более трёх раз. Перевыдача идёт ответом на ещё не начатый шаг Executor, у
# карточек попытки ещё нет, поэтому revise-петля попытки карточек не тратит
# (критерий 4 B0). Лимит держит ядро: до старта в executor_answers хранятся
# только ответы-перевыдачи, поэтому их число и есть счётчик петли; повтор уже
# принятого ответа распознаётся раньше (store._repeat_of_closed_step до decide).
MAX_PLAN_REVISIONS = 3

# Порядок репетиции словами для того, кто её проводит (замечание 6): отказ
# гейта обязан называть поля записи и статусы, а не только запрещать старт.
REHEARSAL_ORDER = (
    "Порядок репетиции (запись — ответ rehearsal_result через apply; поля каждой записи: "
    "card_id, status, ran, detail): 1) в эфемерной копии base_sha запустите oracle карточки — "
    "красный результат или ошибка запуска: status=blocked (detail: что запускалось и что упало, ran=true); "
    "2) в той же копии сделайте пробную правку в файле из allowed_paths карточки и запустите oracle снова — "
    "красный: status=blocked (проверка на неизменённом дереве этого не видит; именно так ловится инцидент "
    "замороженного scope-списка из v3); 3) оба прогона зелёные: status=ready-now (detail: команды, итоги "
    "обоих прогонов и какая пробная правка была); oracle не запускался (не входит в бюджет прогонов): "
    "status=future-card-ready, ran=false. Реально выполненных прогонов (ready-now и blocked с ran=true) — не более 5."
)


def blocked_cards(results: list[dict[str, Any]]) -> list[str]:
    """Карточки со статусом blocked в записи репетиции B0."""
    blocked = []
    for item in results or []:
        if isinstance(item, dict) and item.get("status") == "blocked":
            blocked.append(str(item.get("card_id") or "?"))
    return blocked


def execution_started(view: dict[str, Any]) -> bool:
    """Началась ли работа миссии: выдан промпт Executor или есть след исполнения.

    Единое определение старта для всех гейтов B0 (репетиция, перевыдачи плана):
    журнал выдачи ``prompt_issued`` либо любой настоящий результат/след
    исполнения в записях карточек (принятый результат, принятая карточка,
    замечания, уточнения, feedback). Сами ответы-перевыдачи плана следом не
    считаются — иначе петля правки до старта разрешилась бы ровно один раз.
    """
    records = view.get("cards") or []
    return bool(
        view.get("executor_prompts", 0)
        or view.get("executor_results")
        or any(record.get("accepted") or record.get("remarks") or record.get("clarifications")
               or record.get("feedbacks") for record in records))


def rehearsal_refusal_text(rehearsal: dict[str, Any], card_id: str | None = None) -> str:
    """Причина запрета старта из состояния репетиции во view (B0, замечание 6)."""
    if rehearsal.get("blocked"):
        head = ("Репетиция B0 запрещает старт миссии: заблокированы карточки "
                + ", ".join(rehearsal["blocked"]) + ".")
    elif rehearsal.get("stale"):
        head = ("Репетиция B0 недействительна: она записана до последнего принятого плана "
                "(перевыдача плана обнуляет прежнюю запись).")
    else:
        head = "Репетиция B0 не записана."
    who = f" карточки {card_id}" if card_id else ""
    return (f"{head} Первый промпт Executor{who} выдавать нельзя, первый результат миссии "
            "не принимается. " + REHEARSAL_ORDER +
            f" План чинится перевыдачей (не более {MAX_PLAN_REVISIONS} перевыдач до старта, "
            "попытки карточек не тратятся; каждая перевыдача требует новой репетиции), "
            "либо миссию останавливают командой stop.")


def require_rehearsal_clear(results: list[dict[str, Any]], card_id: str | None = None) -> None:
    """Любой blocked в записи репетиции запрещает старт миссии (B0, критерий 3)."""
    blocked = blocked_cards(results)
    if blocked:
        raise ValidationError(rehearsal_refusal_text({"blocked": blocked}, card_id))


def require_rehearsal_state(rehearsal: dict[str, Any], *, started: bool = False,
                            card_id: str | None = None) -> None:
    """Единое правило гейта B0 по нормализованному состоянию репетиции.

    Репетиция требуется только обычной миссии proposal v2 (README, раздел
    «Репетиция перед стартом»): bootstrap-миссия от неё свободна, даже если у
    последнего плана есть критерии, — записать репетицию bootstrap-миссии
    нельзя, и требовать её означало бы тупик. Пока работа миссии не началась
    (``started`` — выданный промпт, принятый результат или след исполнения),
    старт разрешает только актуальная чистая запись: ``required`` истинно,
    ``clear`` истинно (запись после последнего принятого плана и без blocked).
    Это единственное место правила: ядро зовёт его из view миссии, командная
    оболочка — из журнала событий, с тем же текстом отказа.
    """
    if rehearsal.get("bootstrap"):
        return
    if not rehearsal.get("required") or rehearsal.get("clear") or started:
        return
    raise StartRefused(rehearsal_refusal_text(rehearsal, card_id))


def require_rehearsal_for_start(view: dict[str, Any], card_id: str) -> None:
    """Гейт старта B0 в ядре: до старта обычная миссия v2 требует чистой репетиции.

    Один и тот же отказ для apply, watch, validate и интерфейса (все идут
    через Store/process): пока работа не началась, первый результат Executor
    принимается только при актуальной (после последнего принятого плана)
    записи без blocked. Если старт уже начался (промпт выдан прежней версией
    или есть настоящий результат), гейт не применяется — миссия не застревает.
    Bootstrap-миссия освобождена здесь же, по флагу миссии во view: её
    состояние в базе (``_rehearsal_state``) пока может требовать репетицию и
    при критериях, но гейт по README её не требует.
    """
    rehearsal = view.get("rehearsal") or {}
    mission = view.get("mission") or {}
    state = {**rehearsal, "bootstrap": bool(mission.get("bootstrap"))}
    require_rehearsal_state(state, started=execution_started(view), card_id=card_id)


def _require_reproposal_allowed(view: dict[str, Any]) -> None:
    """Перевыдача плана допустима только до первого промпта Executor (D-D7/критерий 5):

    границей служит выданный (а не принятый) промпт: выдача записывается в журнал
    (событие ``prompt_issued`` в ``issue_prompt``/``handoff_prompt``; показ промпта
    ``next_prompt`` журнала не пишет), и пока такой
    записи нет, план ещё не у исполнителя — перевыдать можно. Как только промпт
    выдан (хоть ответ ещё и не принят), работу уже начали: дальше изменения только
    через revise_card (feedback-канал) или stop с новой миссией.

    B0 (Этап 3, критерий 4): петля правки плана до старта допускает до
    MAX_PLAN_REVISIONS перевыдач; счётчик — executor_answers (до старта там
    только ответы-перевыдачи на шагах Executor). Лимит держит ядро, поэтому
    validate и интерфейс отказывают так же, как apply. Повтор уже принятого
    ответа распознаётся в store до decide и лимитом не затрагивается.
    """
    if execution_started(view):
        raise ValidationError(
            "mission_proposal: план можно перевыдать только до первого промпта Executor; "
            "работа уже начата — дальше изменения только через revise_card (feedback-канал) "
            "или stop с новой миссией")
    if view.get("executor_answers", 0) >= MAX_PLAN_REVISIONS:
        raise ValidationError(
            f"mission_proposal: лимит перевыдач плана до старта исчерпан "
            f"({MAX_PLAN_REVISIONS} перевыдачи уже применены): дальше — только stop с новой "
            "миссией; попытки карточек петля не тратила и не тратит")


def _decide_executor(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    step, record = view["step"], view["current"]
    card = record["card"]
    if payload.get("type") == "mission_proposal":
        _require_reproposal_allowed(view)
        return _decide_proposal(view, payload)
    if payload.get("type") == "executor_feedback":
        return _decide_executor_feedback(view, payload)
    require_rehearsal_for_start(view, card["id"])
    result = answers.read_executor_result(payload, card, step["attempt"])
    reject_executor_chat_question(payload)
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


def _arbiter_spec_revisions_used(record: dict[str, Any]) -> int:
    """Spec-ревизии для бюджета BAD_SPEC: только replay-счётчик spec_revisions.

    Replay считает каждую принятую BAD_SPEC ровно одной spec-ревизией
    (finding-1), поэтому прибавлять «неотвеченные clarification» здесь нельзя:
    это двойной счёт того же расхода, а очередной неотвеченный вопрос
    аудитора — ещё и чужой расход. Промпты и бюджеты feedback/clarification
    читают тот же spec_revisions.
    """
    return int(record.get("spec_revisions", record.get("revisions", 0)))


def _decide_arbiter(view: dict[str, Any], payload: dict[str, Any], *, parallel: bool) -> Transition:
    """Вердикт Arbiter по спору Executor<->Auditor (шаг после блокирующего dispute).

    Форма ответа — auditor_result с arbiter_verdict (см. answers): UPHOLD_EXECUTOR
    идёт как pass (карточка принята по оспариваемому результату), UPHOLD_AUDITOR
    как rework (исполнитель переделывает следующую попытку — вердикт списывает
    попытку спора, как обычный rework аудитора; на последней попытке миссия
    останавливается attempts_exhausted, иначе спор на ней не исчерпался бы),
    BAD_SPEC как clarification с полной новой версией карточки (revise_card,
    попытка не тратится). События pass/rework — те же auditor_* (store по
    ним регистрирует миноры и в параллели открывает готовые карточки), детали
    несут arbiter_verdict и текст спора.
    """
    step, record, result = view["step"], view["current"], view["result"]
    card = record["card"]
    dispute = _pending_dispute(record, step["attempt"])
    if dispute is None:
        raise ValidationError(
            "arbiter_verdict: на шаге Arbiter нет ожидающего спора исполнителя "
            f"(blocking dispute feedback попытки {step['attempt']})")
    audit = answers.read_auditor_result(
        payload, card, step["attempt"], audited_sha=result["sha"],
        remark_ids=_ids(record["remarks"]), open_issues=view["open_issues"],
        concerns=possible_concerns(view),
        rejected_shas=[item["sha"] for item in commits_to_compare(view)],
        already_closed_issues=_shown_closed_issues(view) if parallel else (),
        prompt_rejected_shas=view.get("prompt_rejected_shas") if parallel else None,
    )
    details = {"card_id": card["id"], "attempt": step["attempt"],
               "audited_step_id": step["audited_step_id"], "sha": result["sha"],
               "arbiter": True, "arbiter_verdict": audit["arbiter_verdict"],
               "dispute": dispute["message"], "disputed_attempt": result["attempt"]}
    if audit.get("blocking_findings"):
        details["blocking_findings"] = audit["blocking_findings"]
    common = {"details": details, "warning": _audit_warning(view, audit),
              "opened_issues": audit["critical"], "closed_issues": audit["resolved_issues"]}
    if parallel:
        common["card_index"] = _subject(view)

    if audit["verdict"] == "pass":
        if parallel:
            others_done = all(item["accepted"] is not None
                              for item in view["cards"] if item is not record)
            if others_done:
                return Transition(event="auditor_pass", stage=FINAL,
                                  minor_remarks=audit["remarks"], **common)
            return Transition(event="auditor_pass", stage=EXECUTOR,
                              minor_remarks=audit["remarks"], **common)
        if record["number"] < record["total"]:
            return Transition(event="auditor_pass", stage=EXECUTOR,
                              card_index=record["number"], attempt=1,
                              clarifications_used=0, minor_remarks=audit["remarks"], **common)
        return Transition(event="auditor_pass", stage=FINAL,
                          minor_remarks=audit["remarks"], **common)

    if audit["verdict"] == "rework":
        # Вердикт в пользу аудитора списывает попытку спора, как обычный rework:
        # исполнитель переделывает следующую попытку, а на последней миссия
        # останавливается — прежняя ветка возвращала тот же номер попытки, и
        # спор на попытке 3 уводил в тот же номер бесконечно.
        if step["attempt"] >= MAX_ATTEMPTS:
            return Transition(event="auditor_rework", stage=STOPPED,
                              stop_kind="attempts_exhausted",
                              stop_reason=f"Карточка {card['id']}: исчерпаны попытки ({MAX_ATTEMPTS}).",
                              **common)
        return Transition(event="auditor_rework", stage=EXECUTOR,
                          attempt=step["attempt"] + 1, **common)

    # BAD_SPEC: спека карточки плоха — ревизия без траты попытки.
    # BAD_SPEC всегда ровно одна spec-ревизия (finding-1): бюджет выше смотрит
    # на тот же replay-счётчик, а revision_kind="spec" уходит в replay.
    revised = answers.read_arbiter_revision(
        payload, card, revisions_used=_arbiter_spec_revisions_used(record), **_coverage_context(view))
    details["card"] = revised
    details["revision_kind"] = "spec"
    details["basis"] = payload["clarification_question"]
    return Transition(event="arbiter_bad_spec", stage=EXECUTOR,
                      attempt=step["attempt"], revised_card=revised,
                      revision_kind="spec", **common)


def _require_arbiter_routing(view: dict[str, Any], payload: dict[str, Any]) -> None:
    """Шаг Arbiter принимает только arbiter-ответ; обычный аудит — только обычный.

    Маркер шага — is_arbiter_step; форма ответа — поле arbiter_verdict. Их
    расхождение отклоняется здесь, до разбора ответа, чтобы ни обычный rework
    не решил спор молча, ни вердикт Arbiter не проскочил мимо спора.
    """
    if is_arbiter_step(view):
        if payload.get("arbiter_verdict") is None:
            raise ValidationError(
                "arbiter_verdict: это шаг Arbiter (спор Executor<->Auditor): ответ обязан "
                "нести arbiter_verdict — UPHOLD_EXECUTOR, UPHOLD_AUDITOR или BAD_SPEC")
    elif payload.get("arbiter_verdict") is not None:
        raise ValidationError(
            "arbiter_verdict: вердикт Arbiter допустим только на шаге Arbiter "
            "(после блокирующего dispute исполнителя со второй попытки)")


def _decide_auditor(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    _require_arbiter_routing(view, payload)
    if is_arbiter_step(view):
        return _decide_arbiter(view, payload, parallel=False)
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
    if audit.get("blocking_findings"):
        details["blocking_findings"] = audit["blocking_findings"]
    # Общее для всех вердиктов: без pass список закрытых проблем всегда пуст.
    common = {"event": f"auditor_{audit['verdict']}", "details": details, "warning": _audit_warning(view, audit),
              "opened_issues": audit["critical"], "closed_issues": audit["resolved_issues"]}

    if audit["verdict"] == "pass":
        if record["number"] < record["total"]:
            return Transition(**common, stage=EXECUTOR, card_index=record["number"], attempt=1,
                              clarifications_used=0, minor_remarks=audit["remarks"])
        return Transition(**common, stage=FINAL, minor_remarks=audit["remarks"])

    if audit["verdict"] == "rework":
        if step["attempt"] >= MAX_ATTEMPTS:
            return Transition(**common, stage=STOPPED, stop_kind="attempts_exhausted",
                              stop_reason=f"Карточка {card['id']}: исчерпаны попытки ({MAX_ATTEMPTS}).")
        return Transition(**common, stage=EXECUTOR, attempt=step["attempt"] + 1)

    used = view["mission"]["clarifications_used"]
    if used >= MAX_CLARIFICATIONS:
        # D-7: исчерпание лимита вопросов — blocked, а не терминальный stop:
        # шаг Clarification открывается замороженным, после resume Reviewer
        # ответит на последний вопрос, счётчики сохранены.
        return Transition(**common, stage=CLARIFICATION, blocked=True,
                          audited_step_id=step["audited_step_id"],
                          stop_kind="clarifications_exhausted",
                          stop_reason=f"Карточка {card['id']}: исчерпаны разъяснения ({MAX_CLARIFICATIONS}); "
                                      "последний вопрос аудитора ждёт ответа после resume.")
    return Transition(**common, stage=CLARIFICATION, clarifications_used=used + 1,
                      audited_step_id=step["audited_step_id"])


def _decide_clarification(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    step, record = view["step"], view["current"]
    card = record["card"]
    resolved = answers.read_clarification_answer(
        payload, card, step["attempt"],
        spec_revisions_used=record.get("spec_revisions", record.get("revisions", 0)),
        scope_revisions_used=record.get("scope_revisions", 0),
        rejected_shas=[item["sha"] for item in rejected_commits(view)],
        **_coverage_context(view))
    details = {"card_id": card["id"], "attempt": step["attempt"],
               "audited_step_id": step["audited_step_id"], "sha": view["result"]["sha"],
               "resolution": resolved["resolution"]}
    if resolved["resolution"] == "physical_blocker":
        # D-6/D-7: blocked, и движок сам открывает шаг возобновления (Reviewer)
        # с вариантами resume. audited_step_id переносит прерванный шаг: после
        # resume «answer» аудитор проверяет тот же результат, попытка не тратится.
        details["resume"] = True
        return Transition(event="clarification_answer_applied", stage=FEEDBACK, details=details,
                          blocked=True, audited_step_id=step["audited_step_id"],
                          attempt=step["attempt"],
                          stop_kind="physical_blocker", stop_reason=resolved["answer"])
    if resolved["resolution"] == "revise_card":
        # Спека ревизится после результата: это процессный тупик, а не новая
        # попытка. Исполнитель продолжает с тем же номером попытки — так же,
        # как после своего blocking feedback: ревизия сама попытку не тратит.
        details["card"] = resolved["card"]
        details["revision_kind"] = resolved.get("revision_kind") or classify_revision(card, resolved["card"])
        return Transition(event="clarification_answer_applied", stage=EXECUTOR,
                          attempt=step["attempt"], details=details,
                          revised_card=resolved["card"],
                          revision_kind=details["revision_kind"])
    # Проверяется тот же результат, но это новый шаг: прежний pass к нему не подойдёт.
    return Transition(
        event="clarification_answer_applied", stage=AUDITOR,
        details=details,
        audited_step_id=step["audited_step_id"],
    )


# D-016: возвратов финально отклонённой миссии на доработку — не более трёх
# за всю жизнь миссии; счётчик (события final_return_applied) никогда не
# сбрасывается, успешный повторный финал его не обнуляет.
MAX_FINAL_RETURNS = 3


def _final_return_or_reject(view: dict[str, Any], final: dict[str, Any],
                            details: dict[str, Any], *, parallel: bool) -> Transition | None:
    """Возврат миссии на доработку (D-016) или None, если нужен обычный reject.

    Возврат возможен только с непустыми remarks и fix-карточками (проверено в
    answers.read_final_acceptance) и только пока счётчик final_returns_used
    не исчерпан: исчерпание превращает возврат в терминальный reject с
    эскалацией владельцу.
    """
    if not final.get("return_for_rework"):
        return None
    used = int(view.get("final_returns_used") or 0)
    card_count = len(view.get("cards") or [])
    if used >= MAX_FINAL_RETURNS:
        details.update({"return_for_rework": True, "final_returns_used": used,
                        "final_returns_exhausted": True, "remarks": final["remarks"]})
        warning = (
            f"Эскалация владельцу: лимит возвратов миссии на доработку исчерпан "
            f"(final_returns_used={used} из {MAX_FINAL_RETURNS}); миссия остановлена "
            "как final_rejected, новые fix-карточки не создаются.")
        typed = _type_warning(view, final["critical"])
        return Transition(event="final_acceptance_applied", stage=STOPPED, details=details,
                          opened_issues=final["critical"],
                          warning=" ".join(part for part in (warning, typed) if part),
                          stop_kind="final_rejected",
                          stop_reason=("Reviewer отклонил миссию при итоговой приёмке; "
                                       "возврат на доработку исчерпан (D-016)."))
    details.update({"decision": "reject", "return_for_rework": True,
                    "final_returns_used": used + 1, "remarks": final["remarks"],
                    "fix_cards": final["fix_cards"]})
    return Transition(event="final_return_applied",
                      stage=PARALLEL if parallel else EXECUTOR, details=details,
                      card_index=card_count, attempt=1, fix_cards=final["fix_cards"],
                      opened_issues=final["critical"])


def _decide_final(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    final = answers.read_final_acceptance(payload, card_ids=_card_ids(view),
                                          open_issue_ids=_ids(view["open_issues"]),
                                          concerns=possible_concerns(view),
                                          open_minor_ids=_ids(view.get("open_minors", [])),
                                          mission_criteria=view["mission"].get("criteria"),
                                          roles=view.get("roles"))
    details = {"decision": final["decision"], "sha": view["mission"]["result_sha"]}
    if "evidence" in final:
        details["evidence"] = final["evidence"]
    _minor_details(details, final)
    if final["decision"] == "accept":
        return Transition(event="final_acceptance_applied", stage=COMPLETED, details=details)
    returned = _final_return_or_reject(view, final, details, parallel=False)
    if returned is not None:
        return returned
    return Transition(event="final_acceptance_applied", stage=STOPPED, details=details,
                      opened_issues=final["critical"],
                      warning=_type_warning(view, final["critical"]),
                      stop_kind="final_rejected",
                      stop_reason="Reviewer отклонил миссию при итоговой приёмке.")


_DECISIONS: dict[str, Callable[[dict[str, Any], dict[str, Any]], Transition]] = {
    PROPOSAL: _decide_proposal,
    EXECUTOR: _decide_executor,
    AUDITOR: _decide_auditor,
    CLARIFICATION: _decide_clarification,
    FEEDBACK: _decide_feedback,
    FINAL: _decide_final,
}


# --- решения параллельного режима ---------------------------------------------------------
# card_index в этих переходах — карточка-субъект шага (куда открывать следующий
# шаг), а не «текущая карточка миссии»: в параллельном режиме такой одной нет.
# Счётчики миссии (attempt, clarifications_used) здесь не трогаются: у каждой
# карточки свои попытка и разъяснения, они выводятся из её шагов при replay.


def _subject(view: dict[str, Any]) -> int:
    return view["current"]["number"] - 1


def _decide_proposal_parallel(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    proposal = answers.read_proposal(payload, bootstrap=is_bootstrap(view),
                                     roles=view.get("roles"))
    # Ацикличность и покрытие критериев проверены внутри read_proposal; здесь —
    # непересечение allowed_paths одновременно готовых карточек (D-014).
    answers.require_disjoint_allowed_paths(proposal["cards"])
    deps = {card["id"]: list(card.get("depends_on") or []) for card in proposal["cards"]
            if card.get("depends_on")}
    details = {"goal": proposal["goal"], "cards": [card["id"] for card in proposal["cards"]],
               "execution_mode": PARALLEL_MODE}
    if proposal.get("criteria"):
        details["criteria"] = proposal["criteria"]
    if proposal.get("plan") is not None:
        details["plan"] = proposal["plan"]
    if deps:
        details["depends_on"] = deps
    return Transition(
        event="mission_proposal_applied", stage=EXECUTOR, details=details,
        proposal=proposal,
        warning=_plan_warning(proposal["cards"], view["open_issues"], parallel=True),
    )


def _decide_executor_parallel(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    step, record = view["step"], view["current"]
    card = record["card"]
    if payload.get("type") == "mission_proposal":
        _require_reproposal_allowed(view)
        return _decide_proposal_parallel(view, payload)
    if payload.get("type") == "executor_feedback":
        return _decide_executor_feedback(view, payload, parallel=True)
    require_rehearsal_for_start(view, card["id"])
    result = answers.read_executor_result(payload, card, step["attempt"])
    reject_executor_chat_question(payload)
    if card["code_change"]:
        _require_new_commit(view, result["sha"])
    return Transition(
        event="executor_result_applied", stage=AUDITOR,
        details={"card_id": card["id"], "attempt": step["attempt"], "base_sha": record["base_sha"], **result},
        card_index=_subject(view), audited_step_id=step["id"],
        warning=None if result["pushed"] is not False else (
            f"Исполнитель не отправил ветку {result['branch']}: аудитор не сможет получить коммит. "
            "Сначала отправьте её или попросите об этом исполнителя."),
    )


def _decide_auditor_parallel(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    _require_arbiter_routing(view, payload)
    if is_arbiter_step(view):
        return _decide_arbiter(view, payload, parallel=True)
    step, record, result = view["step"], view["current"], view["result"]
    card = record["card"]
    audit = answers.read_auditor_result(
        payload, card, step["attempt"], audited_sha=result["sha"], remark_ids=_ids(record["remarks"]),
        open_issues=view["open_issues"], concerns=possible_concerns(view),
        rejected_shas=[item["sha"] for item in commits_to_compare(view)],
        already_closed_issues=_shown_closed_issues(view),
        prompt_rejected_shas=view.get("prompt_rejected_shas"),
    )
    details = {"card_id": card["id"], "attempt": step["attempt"],
               "audited_step_id": step["audited_step_id"], "sha": result["sha"]}
    if audit["unavailable_commits"]:
        details["unavailable_commits"] = audit["unavailable_commits"]
    if audit.get("blocking_findings"):
        details["blocking_findings"] = audit["blocking_findings"]
    common = {"event": f"auditor_{audit['verdict']}", "details": details, "warning": _audit_warning(view, audit),
              "opened_issues": audit["critical"], "closed_issues": audit["resolved_issues"],
              "card_index": _subject(view)}

    if audit["verdict"] == "pass":
        others_done = all(item["accepted"] is not None
                          for item in view["cards"] if item is not record)
        if others_done:
            return Transition(**common, stage=FINAL, minor_remarks=audit["remarks"])
        # Следующие шаги Store откроет карточкам, чьи зависимости теперь выполнены.
        return Transition(**common, stage=EXECUTOR, minor_remarks=audit["remarks"])

    if audit["verdict"] == "rework":
        if step["attempt"] >= MAX_ATTEMPTS:
            return Transition(**common, stage=STOPPED, stop_kind="attempts_exhausted",
                              stop_reason=f"Карточка {card['id']}: исчерпаны попытки ({MAX_ATTEMPTS}).")
        return Transition(**common, stage=EXECUTOR, attempt=step["attempt"] + 1)

    used = len(record["clarifications"])
    if used >= MAX_CLARIFICATIONS:
        return Transition(**common, stage=CLARIFICATION, blocked=True,
                          audited_step_id=step["audited_step_id"],
                          stop_kind="clarifications_exhausted",
                          stop_reason=f"Карточка {card['id']}: исчерпаны разъяснения ({MAX_CLARIFICATIONS}); "
                                      "последний вопрос аудитора ждёт ответа после resume.")
    return Transition(**common, stage=CLARIFICATION, clarifications_used=used + 1,
                      audited_step_id=step["audited_step_id"])


def _decide_feedback_parallel(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    step, record = view["step"], view["current"]
    card = record["card"]
    pending = _pending_feedback(record)
    if pending is None:
        # Шаг возобновления после physical_blocker (см. _decide_resume).
        return _decide_resume(view, payload, parallel=True)
    resolved = answers.read_feedback_resolution(
        payload, card, step["attempt"],
        spec_revisions_used=record.get("spec_revisions", record.get("revisions", 0)),
        scope_revisions_used=record.get("scope_revisions", 0),
        pending_feedback=pending,
        rejected_shas=[item["sha"] for item in rejected_commits(view)],
        **_coverage_context(view))
    _require_physical_blocker_allowed(view, resolved, pending)
    return _feedback_resolution_transition(view, resolved, parallel=True)


def _decide_clarification_parallel(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    step, record = view["step"], view["current"]
    card = record["card"]
    resolved = answers.read_clarification_answer(
        payload, card, step["attempt"],
        spec_revisions_used=record.get("spec_revisions", record.get("revisions", 0)),
        scope_revisions_used=record.get("scope_revisions", 0),
        rejected_shas=[item["sha"] for item in rejected_commits(view)],
        **_coverage_context(view))
    details = {"card_id": card["id"], "attempt": step["attempt"],
               "audited_step_id": step["audited_step_id"], "sha": view["result"]["sha"],
               "resolution": resolved["resolution"]}
    if resolved["resolution"] == "physical_blocker":
        # Blocked и шаг возобновления Reviewer (варианты resume) — как в
        # последовательном режиме; audited_step_id переносит прерванную проверку.
        details["resume"] = True
        return Transition(event="clarification_answer_applied", stage=FEEDBACK, details=details,
                          card_index=_subject(view), blocked=True,
                          audited_step_id=step["audited_step_id"],
                          stop_kind="physical_blocker", stop_reason=resolved["answer"])
    if resolved["resolution"] == "revise_card":
        details["card"] = resolved["card"]
        details["revision_kind"] = resolved.get("revision_kind") or classify_revision(card, resolved["card"])
        # Процессный тупик попытку не тратит: исполнитель продолжает с тем же
        # номером попытки, что и после своего blocking feedback.
        return Transition(event="clarification_answer_applied", stage=EXECUTOR,
                          attempt=step["attempt"], details=details,
                          card_index=_subject(view), revised_card=resolved["card"],
                          revision_kind=details["revision_kind"])
    return Transition(
        event="clarification_answer_applied", stage=AUDITOR,
        details=details,
        card_index=_subject(view), audited_step_id=step["audited_step_id"],
    )


def _decide_final_parallel(view: dict[str, Any], payload: dict[str, Any]) -> Transition:
    accepted_code = [record["accepted"]["sha"] for record in view["cards"]
                     if record["card"]["code_change"] and record["accepted"]]
    final = answers.read_final_acceptance(
        payload, card_ids=_card_ids(view), open_issue_ids=_ids(view["open_issues"]),
        concerns=possible_concerns(view), parallel=True,
        has_code=any(record["card"]["code_change"] for record in view["cards"]),
        base_sha=view["mission"]["base_sha"], accepted_code_shas=accepted_code,
        rejected_code_shas=[item["sha"] for item in rejected_commits(view)],
        open_minor_ids=_ids(view.get("open_minors", [])),
        mission_criteria=view["mission"].get("criteria"), roles=view.get("roles"))
    details = {"decision": final["decision"], "sha": final.get("integrated_sha"),
               "integrated_sha": final.get("integrated_sha"),
               "integration_basis": final.get("integration_basis")}
    if "evidence" in final:
        details["evidence"] = final["evidence"]
    _minor_details(details, final)
    if final["decision"] == "accept":
        return Transition(event="final_acceptance_applied", stage=COMPLETED, details=details)
    returned = _final_return_or_reject(view, final, details, parallel=True)
    if returned is not None:
        return returned
    return Transition(event="final_acceptance_applied", stage=STOPPED, details=details,
                      opened_issues=final["critical"],
                      warning=_type_warning(view, final["critical"]),
                      stop_kind="final_rejected",
                      stop_reason="Reviewer отклонил миссию при итоговой приёмке.")


_PARALLEL_DECISIONS: dict[str, Callable[[dict[str, Any], dict[str, Any]], Transition]] = {
    PROPOSAL: _decide_proposal_parallel,
    EXECUTOR: _decide_executor_parallel,
    AUDITOR: _decide_auditor_parallel,
    CLARIFICATION: _decide_clarification_parallel,
    FEEDBACK: _decide_feedback_parallel,
    FINAL: _decide_final_parallel,
}


# --- критичные проблемы -------------------------------------------------------------------

_WHO_CLOSES = ("Проблему в коде и неясную закрывает только аудит карточки с кодом, проблему в тексте — аудит "
               "карточки с текстом.")


def possible_concerns(view: dict[str, Any]) -> tuple[str, ...]:
    """Чего может касаться новая проблема: текста — только если участнику показали текст исполнителя."""
    return answers.CONCERNS if _seen_texts(view) else (answers.CODE, answers.UNCLEAR)


def _visible_records(view: dict[str, Any]) -> list[dict[str, Any]]:
    """Карточки, чьи результаты видны участнику текущего шага.

    Последовательно это проверяемая и все принятые раньше. Параллельно — сама
    карточка и (транзитивно) её зависимости: независимые карточки друг друга не
    видят, иначе область «text» разрешилась бы там, где текста не показывали.
    """
    if view["current"] is None:
        return list(view["cards"])
    if not is_parallel(view):
        return view["cards"][:view["current"]["number"]]
    by_id = {record["card"]["id"]: record for record in view["cards"]}
    seen: list[dict[str, Any]] = []
    stack = [view["current"]]
    visited: set[str] = set()
    while stack:
        record = stack.pop()
        if record["card"]["id"] in visited:
            continue
        visited.add(record["card"]["id"])
        seen.append(record)
        stack.extend(by_id[dep] for dep in record["card"].get("depends_on") or [] if dep in by_id)
    return seen


def dependency_records(view: dict[str, Any]) -> list[dict[str, Any]]:
    """Прямые и транзитивные зависимости текущей карточки в порядке плана.

    Это ровно тот контекст, который промпт показывает участнику целиком и чьи
    тексты ``_seen_texts`` считает увиденными им: ни больше, ни меньше.
    Независимые (не предки) карточки сюда не попадают, даже если уже приняты.
    """
    if view["current"] is None or not is_parallel(view):
        return []
    visible_ids = {record["card"]["id"] for record in _visible_records(view)}
    visible_ids.discard(view["current"]["card"]["id"])
    return [record for record in view["cards"]
            if record["card"]["id"] in visible_ids]


def _shown_closed_issues(view: dict[str, Any]) -> list[dict[str, Any]]:
    """Проблемы, приближённо отнесённые программой к показанным этому шагу.

    Журнала выдачи или чтения промпта у программы нет, и она не знает, какая
    проблема была фактически показана или прочитана аудитором. Приближение
    строится только по времени: проблема открыта не позже открытия шага
    (``opened_at <= step.created_at``) и закрыта после него (``closed_at``
    позже). Только такие записи допустимы в ``resolved_security_issues``
    устаревшего ответа; уже закрытая до открытия шага запись подтверждением
    не становится.
    """
    created_at = view["step"].get("created_at")
    if not created_at:
        return []
    return [issue for issue in view["closed_issues"]
            if issue.get("opened_at") and issue.get("closed_at")
            and issue["opened_at"] <= created_at < issue["closed_at"]]


def _seen_texts(view: dict[str, Any]) -> list[str]:
    """Карточки, текст которых участнику показали: проверяемая и принятые зависимости (транзитивно)."""
    return [record["card"]["id"] for record in _visible_records(view) if not record["card"]["code_change"]]


def split_issues(view: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Открытые проблемы проекта: те, что проверяет аудит текущей карточки, и остальные."""
    others = _unchecked_by([view["current"]["card"]], view["open_issues"])
    return [issue for issue in view["open_issues"] if issue not in others], others


def _unchecked_by(cards: list[dict[str, Any]], issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [issue for issue in issues if _first_to_check(cards, issue) is None]


def _first_to_check(cards: list[dict[str, Any]], issue: dict[str, Any]) -> dict[str, Any] | None:
    """Первая карточка, аудит которой проверяет проблему. Закрыть её обязан он, о чём бы ни была карточка."""
    return next((card for card in cards if answers.audit_checks(card["code_change"], issue["concerns"])), None)


def _plan_warning(cards: list[dict[str, Any]], issues: list[dict[str, Any]], *,
                  parallel: bool = False) -> str | None:
    """О чём карточка, программа не понимает. Порядок карточек сверяет владелец, пока не потрачены попытки."""
    if not issues:
        return None
    stuck = _unchecked_by(cards, issues)
    duties = [f"{issue['id']} — {_first_to_check(cards, issue)['id']}" for issue in issues if issue not in stuck]
    parts = []
    if stuck:
        parts.append(f"В плане нет карточки, аудит которой закрыл бы {', '.join(_ids(stuck))}: принять такую миссию "
                     f"будет нельзя. {_WHO_CLOSES}")
    if duties:
        if parallel:
            # Какая из подходящих карточек пройдёт аудит первой, решает ход работы,
            # а не порядок в плане: pass обязан подтвердить закрытие каждой такой проблемы.
            duties_text = ", ".join(
                f"{issue['id']} — аудит первой прошедшей карточки с "
                f"{'текстом' if area(issue['concerns']) == answers.TEXT else 'кодом'}"
                for issue in issues if issue not in stuck)
            parts.append(f"Открытую проблему закроет pass той проверки, которая её видит: {duties_text}. Если "
                         "карточка её не устраняет, честно получить pass она не сможет.")
        else:
            parts.append(f"Открытую проблему обязан закрыть аудит первой подходящей карточки: {', '.join(duties)}. Если "
                         "карточка её не устраняет, честно получить pass она не сможет.")
    parts.append("Сверьте это с описаниями карточек. Если план не подходит, остановите миссию командой stop и "
                 "начните новую, попросив Reviewer добавить нужную карточку или поставить её раньше.")
    return " ".join(parts)


def _audit_warning(view: dict[str, Any], audit: dict[str, Any]) -> str | None:
    """Что владельцу важно узнать сразу: какие проблемы остались открытыми и чего аудитор не увидел."""
    card = view["current"]["card"]
    if is_parallel(view):
        later = [record["card"] for record in view["cards"]
                 if record["accepted"] is None and record is not view["current"]]
    else:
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
    parts += [_type_warning(view, audit["critical"]), _accepted_text_warning(view, audit["critical"]),
              _unseen_warning(view, audit["resolved_issues"])]
    if audit["unavailable_commits"]:
        parts.append(f"Аудитор не получил отклонённые коммиты {', '.join(audit['unavailable_commits'])}: не "
                     "вернулся ли тот же код, он не сравнил. Решите, достаточно ли вам этого.")
    return " ".join(part for part in parts if part) or None


def _accepted_text_warning(view: dict[str, Any], new_issues: list[dict[str, str]]) -> str | None:
    """Принятый текст уже не изменится: проблему в нём исправит только карточка, чей текст займёт его место."""
    if is_parallel(view):
        accepted = [record["card"]["id"] for record in view["cards"]
                    if record["accepted"] and not record["card"]["code_change"]
                    and record is not view["current"]]
        if not accepted or not any(issue["concerns"] == answers.TEXT for issue in new_issues):
            return None
        return (f"Если проблема в уже принятом тексте ({', '.join(accepted)}), закрытие запишет аудит "
                "текстовой карточки, чей результат тот текст заменит: сверьте, что основание аудита говорит "
                "именно об этом тексте, а не о другой карточке.")
    done, left = view["cards"][:view["current"]["number"] - 1], view["cards"][view["current"]["number"] - 1:]
    accepted = [record["card"]["id"] for record in done if not record["card"]["code_change"]]
    if not accepted or not any(issue["concerns"] == answers.TEXT for issue in new_issues):
        return None
    nearest = next((record["card"]["id"] for record in left if not record["card"]["code_change"]), None)
    return (f"Если проблема в уже принятом тексте ({', '.join(accepted)}), исправит её только карточка, чей текст "
            "целиком заменит тот. " + (
                "В новой миссии она должна идти первой среди карточек с текстом." if nearest is None else
                f"Закрыть проблему обязан аудит карточки {nearest}. Если её текст тот не заменит, остановите миссию "
                "командой stop и начните новую, где заменяющая карточка идёт первой среди карточек с текстом."))


def _type_warning(view: dict[str, Any], new_issues: list[dict[str, str]]) -> str | None:
    """Тип называет агент, а от него зависит, что увидит закрывающая проверка. Владелец узнаёт об этом сразу.

    Если агент сам записал проблему и для кода, и для текста, предупреждать не о чем.
    """
    in_code, in_text = ({issue["description"] for issue in new_issues if issue["concerns"] == concerns}
                        for concerns in (answers.CODE, answers.TEXT))
    parts = []
    if in_text - in_code:
        parts.append("Новая проблема отнесена только к тексту: её закроет проверка текста, а кода она не касается.")
    texts = _seen_texts(view)
    if in_code - in_text and texts:
        parts.append(f"Новая проблема отнесена только к коду, хотя нашедший видел и текст ({', '.join(texts)}): её "
                     "закроет проверка кода, а текста она не касается.")
    if not parts:
        return None
    parts.append("Тип назвал агент, программа его не проверяла: сверьте его с описанием в status. Исправляет его "
                 "команда issue-type: code — если проблема в коде, both — если она есть или может быть и в коде, и в "
                 "тексте.")
    return " ".join(parts)


def may_miss_other_area(view: dict[str, Any], issue: dict[str, Any]) -> bool:
    """Не останется ли часть проблемы вне проверки текущей карточки, когда об этом ещё никто не сказал.

    Если нашедший видел только код, проверка кода видит проблему целиком. Владелец мог решить, что она только
    здесь, а вторая запись — отдать другую область её собственной проверке. Пояснение владельца не решает ничего.
    """
    by_code = view["current"]["card"]["code_change"]
    if issue["concerns_reason"] or by_code and not issue["opened_text_steps"]:
        return False
    return not any(record["id"] in issue["same_as"] and area(record["concerns"]) != area(issue["concerns"])
                   for record in [*view["open_issues"], *view["closed_issues"]])


def _unseen_warning(view: dict[str, Any], closed: dict[str, str]) -> str | None:
    """Проверка видела только свою область: закрытие не должно пройти молча, если проблема могла быть и в другой."""
    names = [issue["id"] for issue in view["open_issues"] if issue["id"] in closed and may_miss_other_area(view, issue)]
    if not names:
        return None
    seen, unseen = (("кода", "в тексте, который видел нашедший её") if view["current"]["card"]["code_change"]
                    else ("текста", "в коде"))
    return (f"Проверка {seen} закрыла {', '.join(names)}, но нет ли проблемы и {unseen}, она не проверяла. Если есть "
            "или может быть, запишите это командой issue-type с --concerns both: откроется вторая запись.")


# --- решение владельца о типе --------------------------------------------------------------

# Область проблемы: где она, проверка чего её закрывает и с чем для этого нужна карточка.
_AREAS = {answers.CODE: ("коде", "кода", "кодом"), answers.TEXT: ("тексте ответа", "текста", "текстом")}


def area(concerns: str) -> str:
    """Какую область смотрит проверка, которая закроет проблему. Неясную закрывает проверка кода."""
    return answers.TEXT if concerns == answers.TEXT else answers.CODE


def other_area(concerns: str) -> str:
    return answers.CODE if area(concerns) == answers.TEXT else answers.TEXT


def type_meaning(concerns: str, others: list[dict[str, Any]]) -> str:
    """Что следует из типа: какая проверка закроет проблему и чего она не касается. ``others`` — её другие записи."""
    (place, check, _), (other_place, other_check, _) = _AREAS[area(concerns)], _AREAS[other_area(concerns)]
    elsewhere = [record["id"] for record in others if area(record["concerns"]) == other_area(concerns)]
    if elsewhere:
        return f"эта запись — о {place}, а о {other_place} — {', '.join(elsewhere)}. Каждую закрывает своя проверка"
    return f"проблема только в {place}. Её закрывает проверка {check}, а {other_check} эта проверка не касается"


def require_area_kept(issue: dict[str, Any], concerns: str, others: list[dict[str, Any]]) -> None:
    """Не дать записям одной проблемы сойтись в одной области: проверку другой тогда никто бы не потребовал."""
    before, after = area(issue["concerns"]), area(concerns)
    ids = {name: [record["id"] for record in others if area(record["concerns"]) == name] for name in _AREAS}
    if concerns == answers.BOTH or ids[before] or not ids[after]:
        return
    place, check, card = _AREAS[before]
    raise StateError(
        f"{issue['id']}: указать {concerns} нельзя. О {_AREAS[after][0]} уже есть запись {', '.join(ids[after])}, и "
        f"проверку {check} после этого никто бы не потребовал. Если в {place} проблемы нет, запись закроет аудит "
        f"карточки с {card}. Пояснение к ней записывает команда issue-explain.")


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
                f"{rejected['attempt']}) и в этой миссии больше не принимается. Сделайте новый коммит "
                "поверх (новый SHA; если правки не нужны — пустой коммит с тем же деревом); несогласие "
                "с замечанием можно подтвердить, например, новым тестом"
            )
    # Параллельно: SHA, уже сданный другой карточкой и ещё ожидающий аудита, тоже
    # не новый результат этой карточки. Иначе две независимые карточки приняли бы
    # один коммит двумя разными аудитами, а последовательный режим такой SHA не принял бы.
    for submitted in view.get("executor_results") or []:
        if submitted.get("sha") == sha:
            raise ValidationError(
                f"sha: {sha} уже сдан исполнителем карточки {submitted.get('card_id')} "
                f"(шаг {submitted.get('step_id')}, попытка {submitted.get('attempt')}) и в этой миссии "
                "не принимается повторно. Нужен собственный новый коммит этой карточки"
            )


def _ids(items: list[dict[str, Any]]) -> list[str]:
    return [item["id"] for item in items]


def _minor_details(details: dict[str, Any], final: dict[str, Any]) -> None:
    """Диспозиции миноров — в детали события; пустой список событие не меняет."""
    if final.get("minor_dispositions"):
        details["minor_dispositions"] = final["minor_dispositions"]


def _card_ids(view: dict[str, Any]) -> list[str]:
    return [record["card"]["id"] for record in view["cards"]]
