"""Файлы и инструменты: раздел промпта у каждой роли и отказ от файла внутри ответа."""

from __future__ import annotations

import unittest

from arena_orchestrator.errors import ValidationError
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
    "какие файловые инструменты есть именно в этой среде",
    "прочитай инструкции канала, которым будешь пользоваться, — до передачи",
    "Не рассчитывай на конкретный сервис",
    "обязательным такой канал не считается",
    "не переноси через текст модели, SQL, журналы, имена файлов или собранный руками base64",
    "предел размера и способ проверки бери из инструкций канала",
    "сверь размер и SHA-256 на отправляющей и принимающей сторонах",
    "Не совпало — остановись и сообщи владельцу",
    "сначала проверь состояние: задание, файл, журнал",
    "Повторяй, только когда исход закрыт",
    "Не открывай публичный доступ ради передачи",
    "не помещай секреты в данные задачи, имена файлов, журналы и ответы",
    "Если безопасного канала нет — остановись и скажи об этом",
    "Ответ ограничен 1 МиБ",
    "непрерывную base64-подобную строку от 8192 символов программа отклонит",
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
                blocks.update(part for part in parts if part.startswith("Файлы и инструменты:"))
                self.assertEqual(sum(part.startswith("Файлы и инструменты:") for part in parts), 1)
                # Чужой текст выводится строками «| »: правила не должны смешиваться с данными.
                self.assertNotIn("| Файлы и инструменты:", prompt)
                # Правила идут до шаблона ответа: агент читает их раньше, чем отвечает.
                self.assertLess(prompt.index("Файлы и инструменты:"), prompt.index("\n{\n"))
        self.assertEqual(len(blocks), 1)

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


if __name__ == "__main__":
    unittest.main()
