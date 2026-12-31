"""Файлы и инструменты: раздел промпта у каждой роли и отказ от файла внутри ответа."""

from __future__ import annotations

import json
import unittest

from arena_orchestrator.errors import ValidationError
from arena_orchestrator.files import PROMPT_PART_CHARS, split_prompt
from arena_orchestrator.validation import MAX_INLINE_BASE64, check_payload
from support import BASE, StoreTestCase, card, new_issue, template_of

AUDITS = (
    {"verdict": "clarification", "clarification_question": "Вопрос?"},
    {"verdict": "rework", "remarks": ["Замечание"], "critical_security_issues": [new_issue("Утечка")]},
    {},
)

# Формулировки, которые обязана нести каждая роль. Список повторён здесь намеренно:
# пропажа правила из текста промпта не должна проходить молча.
RULES = (
    "which file tools exist in this very environment",
    "instructions of the channel you are going to use — before transferring",
    "Do not rely on a particular service",
    "no such channel is mandatory",
    "https://github.com/Creative36711/supabase-local-bridge",
    "it is optional",
    "Do not carry file bytes through the model's chat text, answer fields, logs or file names",
    "Move a file through a documented channel",
    "take that channel's size limit and integrity checks from its own instructions",
    "A channel may store blobs in a database or other SQL storage and stay legitimate",
    "what matters is that it is documented, that access is restricted, and that its result is checked",
    "The program neither provides such a channel nor forbids it as a class",
    "no service is the expected one",
    "Full test runs only in CI (GitHub Actions)",
    "targeted checks on the PC are allowed only when the card explicitly permits them",
    "compare size and SHA-256 on the sending and the receiving side",
    "If they differ, stop and tell the owner",
    "first check the actual state: the job, the file, the log",
    "Repeat only once the outcome is established",
    "Do not open public access to move a file",
    "keep access limited to those who need it",
    "never put secrets into task data, file names, logs or answers",
    "If there is no safe channel, stop and say so",
    "The answer is limited to 1 MiB",
    "rejects a continuous base64-like run of 8192 characters",
)

# Канал, который хранит вложения в базе или другом SQL-хранилище, не запрещён как класс:
# сохраняются только настоящие ограничения (доступ, целостность, проверка исхода).
NOT_FORBIDDEN = (
    "A channel may store blobs in a database or other SQL storage and stay legitimate",
    "The program neither provides such a channel nor forbids it as a class",
)


def flat(text):
    """Текст без переносов и лишних пробелов: проверяем смысл правила, а не его вёрстку."""
    return " ".join(text.split())


def blob(size=MAX_INLINE_BASE64):
    """Непрерывная base64-строка: так выглядит файл, вставленный в текст ответа."""
    return "QUJD" * (size // 4)


class TestPromptRules(StoreTestCase):
    def walk(self):
        """Пройти все стадии, отдавая промпт каждой до ответа на него."""
        self.store.create_project("Проект", "https://example.invalid/r", "proj-a")
        self.store.new_mission("proj-a", "Добавить приветствие", BASE, "mission-a")
        audits = iter(AUDITS)
        while self.store.status("proj-a")["mission"]["status"] == "active":
            prompt = self.store.next_prompt("proj-a")
            kind = template_of(prompt)["type"]
            yield kind, prompt
            self.apply(**(next(audits) if kind == "auditor_result" else {}))

    def test_every_stage_carries_every_rule_exactly_once(self):
        seen = set()
        for kind, prompt in self.walk():
            seen.add(kind)
            text = flat(prompt)
            with self.subTest(kind=kind):
                for rule in RULES:
                    self.assertEqual(text.count(rule), 1, rule)
        self.assertEqual(len(seen), 5)

    def test_one_rule_block_for_all_roles_and_only_in_the_rules_text(self):
        blocks = set()
        for kind, prompt in self.walk():
            parts = prompt.split("\n\n")
            with self.subTest(kind=kind):
                blocks.update(part for part in parts if part.startswith("Files and tools:"))
                self.assertEqual(sum(part.startswith("Files and tools:") for part in parts), 1)
                # Чужой текст выводится строками «| »: правила не должны смешиваться с данными.
                self.assertNotIn("| Files and tools:", prompt)
                # Правила идут до шаблона ответа: агент читает их раньше, чем отвечает.
                self.assertLess(prompt.index("Files and tools:"), prompt.index("\n{\n"))
        self.assertEqual(len(blocks), 1)

    def test_database_or_sql_channel_is_described_not_condemned(self):
        """Канал поверх базы или SQL не запрещён: правила говорят об ограничениях, а не о сервисе."""
        for kind, prompt in self.walk():
            text = flat(prompt)
            with self.subTest(kind=kind):
                for rule in NOT_FORBIDDEN:
                    self.assertIn(rule, text)
                # Ни один сервис не назван обязательным или единственно верным.
                for service in ("Google", "Drive", "Supabase", "relay", "VPN"):
                    self.assertNotIn(service, prompt)

    def test_no_service_is_named_as_the_expected_channel(self):
        for kind, prompt in self.walk():
            with self.subTest(kind=kind):
                for service in ("Google", "Drive", "Supabase", "relay", "VPN"):
                    self.assertNotIn(service, prompt)


class TestInlineFilePolicy(StoreTestCase):
    def test_text_below_the_threshold_is_not_a_file(self):
        check_payload({"summary": "A" * (MAX_INLINE_BASE64 - 1), "sha": "a" * 64,
                       "result_text": "Обычный текст с пробелами, знаками . , ; : и переносами\nвторая строка"})

    def test_base64_run_from_the_threshold_is_refused(self):
        for text in ("A" * MAX_INLINE_BASE64, blob(MAX_INLINE_BASE64 * 2),
                     "data:image/png;base64," + blob(), "x" + blob() + "y"):
            with self.subTest(text=text[:16]):
                with self.assertRaisesRegex(ValidationError, "base64"):
                    check_payload({"result_text": text})

    def test_refusal_does_not_claim_a_file_for_certain(self):
        """Проверка грубая: текст отказа говорит «возможно» и предлагает выход без файла."""
        with self.assertRaises(ValidationError) as caught:
            check_payload({"summary": blob()})
        message = str(caught.exception)
        self.assertIn("возможно, в ответ вложен файл", message)
        self.assertIn("Если это обычный текст, сократите или разбейте", message)

    def test_answer_with_an_attached_file_is_refused_at_every_stage(self):
        """Каждая стадия отвечает своим полем: отказ есть везде, и база после него та же."""
        self.store.create_project("Проект", "https://example.invalid/r", "proj-a")
        self.store.new_mission("proj-a", "Добавить приветствие", BASE, "mission-a")

        def refused(kind, stage, field, payload):
            # assert_answer_refused сравнивает дамп базы до и после: состояние не меняется.
            with self.subTest(kind=kind, stage=stage, field=field):
                self.assertEqual(self.stage(), stage)
                self.assert_answer_refused(payload, "base64", ValidationError)
                self.assertEqual(self.stage(), stage)

        refused("mission_proposal", "mission_proposal", "goal", {**self.answer(), "goal": blob()})
        self.apply()
        refused("executor_result", "awaiting_executor", "summary", {**self.answer(), "summary": blob()})
        self.apply()
        refused("auditor_result", "awaiting_auditor", "remarks",
                self.answer(verdict="rework", remarks=[blob()]))
        self.apply(verdict="clarification", clarification_question="Передан ли файл каналом?")
        refused("clarification_answer", "awaiting_clarification", "answer",
                {**self.answer(), "answer": blob()})
        self.apply(answer="Файл передаётся каналом, в ответе его нет.")
        self.apply()  # pass аудитора
        refused("final_acceptance", "awaiting_final_acceptance", "remarks",
                {**self.answer(), "remarks": [blob()]})

    def test_a_plain_answer_still_goes_through(self):
        self.start([card(code_change=False)])
        self.assertTrue(self.apply(result_text="Отчёт без файлов: 1) собрано, 2) проверено.")["applied"])


def transport_chars(text):
    """Размер текста после JSON-экранирования коннектора (кириллица — \\uXXXX)."""
    return len(json.dumps(text, ensure_ascii=True))


class TestSplitPromptTransport(unittest.TestCase):
    """Части длинного промпта обязаны читаться одним ответом коннектора (D-013, D-020).

    Репетиция на живом мосту (recovery v4): кириллическая часть в 3500 символов
    пришла одним ответом обрезанной (середина пропущена), в 1200 символов —
    целиком. Поэтому порог части держится не по символам файла, а по
    транспортному размеру: худший случай — сплошная кириллица.
    """

    # Верхняя граница, которая с запасом помещается в один надёжный ответ
    # коннектора; сплошная кириллица в 1200 символов даёт 7202 с обёрткой.
    TRANSPORT_LIMIT = 10_000

    def test_part_limit_stays_within_3500(self):
        self.assertLessEqual(PROMPT_PART_CHARS, 3500)

    def test_pure_cyrillic_parts_fit_one_connector_response(self):
        text = "Ж" * 5000  # худший случай экранирования: каждый символ — \uXXXX
        parts = split_prompt(text)
        self.assertEqual("".join(parts), text)
        self.assertGreaterEqual(len(parts), 4)
        for part in parts:
            self.assertLessEqual(len(part), PROMPT_PART_CHARS)
            self.assertLessEqual(transport_chars(part), self.TRANSPORT_LIMIT)

    def test_realistic_cyrillic_prompt_parts_fit_and_reassemble(self):
        text = ("Раздел «Проверка»: скажем \"привет\" и укажем путь C:\\\\temp\\out.txt.\n"
                "Кириллический текст промпта с пунктуацией, кавычками и переносами. ") * 120
        parts = split_prompt(text)
        self.assertEqual("".join(parts), text)
        for part in parts:
            self.assertLessEqual(len(part), PROMPT_PART_CHARS)
            self.assertLessEqual(transport_chars(part), self.TRANSPORT_LIMIT)


if __name__ == "__main__":
    unittest.main()
