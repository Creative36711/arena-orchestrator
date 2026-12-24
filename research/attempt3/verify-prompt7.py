#!/usr/bin/env python3
"""Побайтовая сверка промпта аудитора шага 7 с каноническим источником.

Файл `next-prompt-step7.txt` — это ровно тот промпт, который программа выдала
владельцу на ПК после применения canonical `executor_result` попытки 3. Скрипт
доказывает, что локальная копия совпадает с ним побайтово, и что промпт
пригоден для передачи в отдельную сессию Auditor.

Скрипт самодостаточен: читает файлы из этого каталога и работает в любом клоне
репозитория. Ничего не пишет на диск, кроме stdout.

Запуск:

    cd research/attempt3
    python3 verify-prompt7.py      # exit 0 — все проверки OK
"""

import hashlib
import os
import re
import sys

PROMPT = "next-prompt-step7.txt"

# Канонические значения: сняты тремя независимыми способами (см. README,
# раздел «Промпт шага 7») — файл на ПК владельца, метаданные Google Drive и
# тело `relay_uploads` id 34 на сервере.
EXPECTED_BYTES = 149542
EXPECTED_SHA256 = "f439e87435ac58888f3e180e6cc315f8ee99a91b469c66cededbd9a3e9a62a17"
EXPECTED_MD5 = "d0dcf882ea8b36a9136416c1c97db292"

# Идентификаторы, которые обязаны присутствовать в промпте.
EXPECTED_IDS = {
    "project_id": "b0e180ca47d84696866cc3f7f6e14415",
    "mission_id": "5ecb772260bd4556adf7131ab85684fd",
    "step_id": "step-7-71984ca722474c6b",
    "card_id": "research-windows-first-cycle",
}

ok = True


def check(label, passed, detail=""):
    global ok
    if not passed:
        ok = False
    print("%-46s %s%s" % (label, "OK" if passed else "FAIL", ("  " + detail) if detail else ""))


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(here, PROMPT)

    if not os.path.exists(path):
        print("FAIL: нет файла %s" % path)
        return 1

    raw = open(path, "rb").read()
    text = raw.decode("utf-8-sig")

    # 1. Размер и хеши — главное доказательство побайтового совпадения.
    check("PROMPT_BYTES", len(raw) == EXPECTED_BYTES, "%d" % len(raw))
    check(
        "PROMPT_SHA256",
        hashlib.sha256(raw).hexdigest() == EXPECTED_SHA256,
        hashlib.sha256(raw).hexdigest(),
    )
    check(
        "PROMPT_MD5",
        hashlib.md5(raw).hexdigest() == EXPECTED_MD5,
        hashlib.md5(raw).hexdigest(),
    )

    # 2. Формат файла: BOM, только CRLF, ровно 1169 переводов строки.
    check("HAS_BOM", raw[:3] == b"\xef\xbb\xbf")
    check("CR_COUNT", raw.count(b"\r") == 1169, "%d" % raw.count(b"\r"))
    check("LF_COUNT", raw.count(b"\n") == 1169, "%d" % raw.count(b"\n"))
    check("NO_LONE_LF", raw.count(b"\r\n") == raw.count(b"\n"), "CRLF-only")
    check("DECODED_CHARS", len(text) == 105193, "%d" % len(text))

    # 3. Роль и режим: промпт предназначен независимому Auditor, только чтение.
    check("HAS_ROLE", "Роль: независимый Auditor" in text)
    check("HAS_READONLY", "Режим: ТОЛЬКО ЧТЕНИЕ" in text)
    check("HAS_INDEPENDENCE", "Независимость:" in text)

    # 4. Идентификаторы шага и миссии.
    for label, value in EXPECTED_IDS.items():
        check("ID_%s" % label.upper(), value in text)
    check("ATTEMPT_3_OF_3", "Попытка: 3 из 3" in text)
    check("AUDITED_STEP", "Проверяется результат шага: step-6-c1777c93205444f6" in text)

    # 5. Ответ ожидается строго в формате auditor_result.
    check("ANSWER_TYPE", '"type": "auditor_result"' in text)

    # 6. Поле `summary` исполнителя не передаётся — по README «Независимая
    #    проверка»: аудитор получает только промпт, без объяснений исполнителя.
    template = text[text.rfind("\r\n{\r\n  \"type\""):] if "\r\n{\r\n  \"type\"" in text else ""
    check("TEMPLATE_FOUND", bool(template))
    check("TEMPLATE_NO_SUMMARY", '"summary"' not in template)
    check("TEMPLATE_NO_RESULT_TEXT", '"result_text"' not in template)
    check("TEMPLATE_NO_FILES_CHANGED", '"files_changed"' not in template)

    # 7. Полный шаблон ответа: 10 критериев, замечания, уточнения, безопасность.
    check("TEMPLATE_10_CRITERIA", template.count('"criterion"') == 10, "%d" % template.count('"criterion"'))
    for key in ('"remarks"', '"resolved_remarks"', '"clarification_question"',
                '"critical_security_issues"', '"resolved_security_issues"'):
        check("TEMPLATE_HAS_%s" % key.strip('"').upper(), key in template)

    # 8. Данные процесса присутствуют (замечания для перепроверки уже в промпте).
    process_lines = [l for l in text.split("\r\n") if l.startswith("| ")]
    check("PROCESS_DATA_PRESENT", len(process_lines) > 0, "%d строк" % len(process_lines))

    # 9. Промпт не должен содержать ответ исполнителя как поле — только как
    #    цитируемый текст в данных процесса.
    check("NO_EXECUTOR_ANSWER_BLOCK", '"answer": {' not in text)

    print()
    print("RESULT: %s" % ("ALL CHECKS OK" if ok else "CHECKS FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
