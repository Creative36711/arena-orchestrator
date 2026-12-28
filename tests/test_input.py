"""Внешний ввод: кодировки, повреждённый и слишком сложный JSON, строгие значения."""

from __future__ import annotations

import codecs
import json
import unittest

from arena_orchestrator.errors import ValidationError
from arena_orchestrator.validation import (
    MAX_INPUT_BYTES, check_payload, decode_text, parse_agent_answer, parse_json, placeholder, require_sha,
)
from support import BASE, REPO, StoreTestCase, card


class TestJson(unittest.TestCase):
    def test_text_encodings(self):
        text = '{"ответ": "żółć"}'
        for raw in (text.encode("utf-8"), text.encode("utf-8-sig"), codecs.BOM_UTF16_LE + text.encode("utf-16-le"),
                    codecs.BOM_UTF16_BE + text.encode("utf-16-be")):
            self.assertEqual(parse_json(decode_text(raw, "файл")), {"ответ": "żółć"})

    def test_undecodable_text_is_refused(self):
        text = '{"a": "ответ"}'
        for raw in (text.encode("cp1251"), text.encode("cp866"), text.encode("utf-16-le"), text.encode("utf-32"),
                    codecs.BOM_UTF16_LE + b"\x00", b"", b" \n", b"{}" + b" " * MAX_INPUT_BYTES):
            with self.subTest(raw=raw[:12]), self.assertRaises(ValidationError):
                decode_text(raw, "файл")

    def test_malformed_and_excessive_json_is_refused(self):
        for text in ("{не json", "{} {}", "```json\n{}\n```", '{"a": NaN}', '{"a": 1, "a": 2}',
                     '{"a": ' + "9" * 6000 + "}", "[" * 100_000):
            with self.subTest(text=text[:12]), self.assertRaises(ValidationError):
                parse_json(text)

    def test_deeply_nested_json_is_refused(self):
        # Осилит ли такое сам json.loads, зависит от версии Python и размера стека. Отказ не должен зависеть.
        for text in ("[" * 100_000 + "]" * 100_000, '{"a":' * 100_000 + "1" + "}" * 100_000):
            with self.subTest(text=text[:12]), self.assertRaisesRegex(ValidationError, "глубже"):
                check_payload(parse_json(text))


class TestValues(StoreTestCase):
    def test_sha_is_exactly_forty_hex_digits(self):
        self.assertEqual(require_sha("AB" * 20, "sha"), "ab" * 20)
        for value in (BASE + "\n", BASE + " ", BASE[:-1], BASE + "0", "g" * 40, "٠" * 40, "0" * 40, None, 1, [BASE]):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                require_sha(value, "sha")

    def test_every_id_is_checked_the_same_way(self):
        self.start()
        answer = self.answer()
        for value in ("a\n", "a b", "a/b", "ид", "-a", "", "a\x00", "a" * 101):
            with self.subTest(value=value):
                self.assert_refused(lambda: self.store.create_project("Имя", REPO, value), "id", ValidationError)
                self.assert_refused(lambda: self.store.new_mission("proj-a", "Цель", BASE, value), "id",
                                    ValidationError)
                self.assert_answer_refused({**answer, "step_id": value}, "step_id", ValidationError)
        self.store.create_project("Второй", REPO, "proj-b")
        self.store.new_mission("proj-b", "Цель", BASE)
        for value in ("card\n", "карточка", "", None, 1):
            with self.subTest(card_id=value):
                self.assert_answer_refused(self.answer("proj-b", cards=[card(value)]), "cards[0].id", ValidationError)
        self.assert_answer_refused(self.answer("proj-b", cards=[card(), card()]), "уникальными", ValidationError)

    def test_bad_characters_are_refused_everywhere(self):
        self.start()
        for text in ("\ud800", "a\x00b", "\x1b[2J", "\x9b"):
            with self.subTest(text=ascii(text)):
                self.assert_answer_refused(self.answer(summary=text), "недопустимый символ", ValidationError)
                self.assert_answer_refused({**self.answer(), text: 1}, "недопустимый символ", ValidationError)
                self.assert_refused(lambda: self.store.stop_mission("proj-a", text), "reason", ValidationError)

    def test_answer_must_be_an_object_with_known_fields_only(self):
        self.start()
        for payload in (["список"], "строка", None, 1, {}):
            self.assert_answer_refused(payload, error=ValidationError)
        self.assert_answer_refused({**self.answer(), "force": True}, "неизвестные поля: force", ValidationError)
        nested = self.answer()
        for _ in range(100):
            nested = {**self.answer(), "summary": nested}
        self.assert_answer_refused(nested, "глубже", ValidationError)

    def test_other_languages_are_kept_exactly(self):
        self.start()
        summary = "Zażółć gęślą jaźń — Привет, 世界 🙂\n\tстрока"
        self.apply(summary=summary)
        self.assertEqual(self.store.history("proj-a")[0]["answer"]["summary"], summary)

    def test_history_limit(self):
        self.start()
        self.assertEqual(len(self.store.history("proj-a", 1)), 1)
        for limit in (0, -1, 10**30, True, "5"):
            self.assert_refused(lambda: self.store.history("proj-a", limit), "limit", ValidationError)


class TestTolerantAnswerParsing(StoreTestCase):
    """T1.1: вход JSON-ответа терпим к обёртке ```json и короткому тексту вокруг,
    но не ослабляет проверки содержания (дубли ключей, схема, заглушки)."""

    def test_json_fence_is_accepted(self):
        # (a) ответ в блоке ```json принимается
        self.start()
        answer = self.answer()
        fenced = "```json\n" + json.dumps(answer, ensure_ascii=False) + "\n```"
        self.assertEqual(parse_agent_answer(fenced), answer)
        # и применяется сквозь apply целиком
        applied = self.store.apply_result(parse_agent_answer(fenced))
        self.assertTrue(applied.get("applied"))

    def test_short_text_around_object_is_accepted(self):
        # (b) ответ с коротким текстом вокруг объекта принимается
        self.start()
        answer = self.answer()
        text = "Вот ответ: " + json.dumps(answer, ensure_ascii=False)
        self.assertEqual(parse_agent_answer(text), answer)
        # текст и после объекта тоже игнорируется
        trailing = json.dumps(answer, ensure_ascii=False) + "\nСпасибо, готово."
        self.assertEqual(parse_agent_answer(trailing), answer)

    def test_two_objects_are_rejected(self):
        # (c) два объекта отклоняются — не угадываем нужный
        self.start()
        answer = self.answer()
        text = json.dumps(answer) + " " + json.dumps(answer)
        with self.assertRaises(ValidationError):
            parse_agent_answer(text)
        # массив рядом с объектом — тоже несколько значений, отклоняется
        with self.assertRaises(ValidationError):
            parse_agent_answer(json.dumps(answer) + " [1, 2, 3]")

    def test_malformed_json_is_rejected_with_line_and_column(self):
        # (d) битый JSON отклоняется со строкой и столбцом
        for text in ('{\n  "a": "незакрытая строка\n}', '{"a": '):
            with self.subTest(text=text.splitlines()[0]), self.assertRaisesRegex(
                ValidationError, r"строка \d+, столбец \d+"
            ):
                parse_agent_answer(text)
        # обёртка ```json с битым внутри тоже указывает строку/столбец
        with self.assertRaisesRegex(ValidationError, r"строка \d+, столбец \d+"):
            parse_agent_answer('```json\n{\n  "a":\n```')

    def test_typo_in_field_is_rejected_with_allowed_fields(self):
        # (e) опечатка в имени поля отклоняется со списком допустимых полей
        self.start()
        answer = self.answer()  # executor_result на этом шаге
        typo = {**answer, "sumary": "лишнее вместо summary"}
        with self.assertRaises(ValidationError) as caught:
            self.store.apply_result(typo)
        message = str(caught.exception)
        self.assertIn("Допустимые поля", message)
        self.assertIn("sumary", message)
        # звёздочка из условия: resolved*remarks вместо resolved_remarks
        self.apply()  # применяем executor_result — следующий шаг auditor_result
        auditor = self.answer()
        self.assertEqual(auditor.get("type"), "auditor_result")
        bad = {**auditor, "resolved*remarks": []}
        with self.assertRaises(ValidationError) as caught2:
            self.store.apply_result(bad)
        self.assertIn("Допустимые поля", str(caught2.exception))
        self.assertIn("resolved*remarks", str(caught2.exception))

    def test_duplicate_key_and_unfilled_placeholder_are_still_rejected(self):
        # (f) дубль ключа и незаполненная заглушка отклоняются (не ослаблено)
        with self.assertRaisesRegex(ValidationError, "повторяется"):
            parse_agent_answer('{"type": "executor_result", "type": "executor_result"}')
        self.start()
        answer = self.answer()
        with_placeholder = {**answer, "summary": placeholder("что было сделано")}
        self.assert_answer_refused(with_placeholder, "незаполненные заглушки", ValidationError)


if __name__ == "__main__":
    unittest.main()
