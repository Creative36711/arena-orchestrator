#!/usr/bin/env python3
# Сборка canonical executor_result для попытки 3.
# result_text — полный текст отчёта report-attempt3.md без markdown-ограждения.
import json, hashlib, pathlib

REPORT = pathlib.Path(__file__).resolve().parent / "report-attempt3.md"
OUT = pathlib.Path(__file__).resolve().parent / "executor-result-attempt3.json"

PROJECT_ID = "b0e180ca47d84696866cc3f7f6e14415"
MISSION_ID = "5ecb772260bd4556adf7131ab85684fd"
STEP_ID = "step-6-c1777c93205444f6"
CARD_ID = "research-windows-first-cycle"
ATTEMPT = 3

text = REPORT.read_text(encoding="utf-8")
assert text.strip(), "отчёт пуст"

summary = (
    "Попытка 3: отчёт попытки 2 исправлен по двум замечаниям аудитора; подтверждённые пробелы G1–G4 "
    "(§4–§7) и итоговая сверка §17 не менялись ни на слово. "
    "По замечанию 5 (критерий 7) добавлен §21 «Отдельная сессия Auditor: где именно это описано и "
    "насколько описания хватает»: точные места на базовом коммите 66b70f1c86840b21378b7be02b21c1fdcaa5fa5b — "
    "README раздел «Независимая проверка» строки 103–119, arena_orchestrator/process.py:41 "
    "(_NEXT_ACTION[AUDITOR] = «Откройте новую чистую сессию Auditor и передайте ей промпт из команды prompt.»), "
    "process.py:135–137 (предупреждение о неотправленной ветке), строки 13–14 промпта Auditor, README строки "
    "374–381 («Чего программа не проверяет»); оценка достаточности по всем семи элементам замечания — каждый "
    "покрыт README (достаточно); §21.4 — свип --help всех 16 команд на Linux и Windows: все exit 0, указаний "
    "про новую сессию Auditor нет (Linux: grep «сесси»/«чистую»/«Откройте»/«Auditor» → 0, «аудитор» → 2 "
    "вхождения в --help issue-type/issue-explain; Windows: KW[Откройте новую чистую сессию]=0, KW[Auditor]=0, "
    "KW[аудитор]=2; файлы совпадают побайтово с точностью до CRLF, 6396+118=6514); §21.3 — три подтверждения "
    "наблюдением, а не цитированием: next_action на стадии awaiting_auditor дословно равен process.py:41 "
    "(exit 0, Linux и Windows), в промпте Auditor нет summary исполнителя (grep → 0, PROMPT3_HAS_SUMMARY=False) "
    "но есть result_text (PROMPT3_HAS_RESULT_TEXT=True), а history --for-auditor помечает "
    "hidden_from_auditor: [summary, files_changed]; предупреждение о неотправленной ветке выдаётся дословно "
    "как в process.py:135–137 (карточка code_change: true, pushed: false — Linux и Windows, exit 0); полный "
    "обратный цикл clarification — awaiting_auditor → awaiting_clarification → awaiting_auditor (exit 0 на обеих "
    "платформах). Отдельная сессия Auditor не создавалась, Set-Clipboard/Get-Clipboard не вызывались. "
    "По замечанию 6 (критерий 10) из §8 удалено последнее предложение — предписывающее владельцу конкретное "
    "изменение README по G5 и утверждающее, что правки кода не нужны; наблюдения вынесены в новый "
    "§22 «Наблюдения вне объёма подтверждённых пробелов» — отдельный раздел вне объёма, не смешанный с "
    "подтверждёнными пробелами и без предрешения конкретных правок и карточек; исправлены две строки §20.1 "
    "(критерий 7 теперь ссылается на §21 с точными разделами и оценкой; критерий 10 теперь правдиво описывает "
    "состояние отчёта). Карточек на выполнение отчёт не содержит; предложений по архитектуре, интеграциям и новой "
    "функциональности в нём нет. "
    "Добавлен §23 с прогонами попытки 3: шесть задач на ПК владельца DESKTOP-FHOJ58S (PowerShell 5.1.19041.6456, "
    "Python 3.12.4, pwsh отсутствует) — шаги 725–734, все task ok, attempts 1; полный цикл init → project-create "
    "→ project-select → new-mission → prompt --out → apply --file → status → history с обратным циклом "
    "clarification, все 12 команд exit 0, FINAL_STAGE=awaiting_auditor; свип --help 16 команд (16 × exit 0), "
    "PROBE_DB_EXISTS=False; предупреждение о неотправленной ветке на Windows. Linux-песочница: /tmp/ao-a3w/db.sqlite "
    "и /tmp/ao-a3w4/db.sqlite, базовая копия /tmp/ao-a3-base на коммите 66b70f1…, README blob "
    "3ec70e58223c48dc62af667dce9dddd4c94b2b6c (идентичен blob на ПК). Все проверки — только на временных БД через "
    "--db, фиктивные id/названия/пути/SHA; ORCHESTRATOR_DB не задавался. Временные каталоги Windows удалены "
    "(TMP*_EXISTS_AFTER=False). Пилотная БД C:\\projects\\arena-orchestrator-pilot-data\\orchestrator.db в попытке 3 "
    "не изменялась: SHA-256 D8DE3CEBD8C937EED4B1DF2E9ECE1EC21CAEA55824CF75781A685B9456764B66, 249856 байт, "
    "LastWriteTimeUtc 2026-12-24T18:08:25Z (зафиксировано до прогонов попытки 3 и не изменилось после); "
    "расхождение с попыткой 2 (B9C36FDE…, 139264 байта) зафиксировано явно — изменение произошло между попытками. "
    "Репозиторий C:\\projects\\arena-orchestrator-pilot не изменён: HEAD 66b70f1…, git status --short пуст. "
    "Код продукта, корневой README.md, базы по умолчанию и чужие проекты не менялись; files_changed остаётся "
    "пустым — код не менялся и не требуется, все подтверждённые пробелы документационные."
)

result = {
    "type": "executor_result",
    "project_id": PROJECT_ID,
    "mission_id": MISSION_ID,
    "step_id": STEP_ID,
    "card_id": CARD_ID,
    "attempt": ATTEMPT,
    "summary": summary,
    "files_changed": [],
    "result_text": text,
}

payload = json.dumps(result, ensure_ascii=False, indent=2)
OUT.write_text(payload + "\n", encoding="utf-8")

print("WROTE", OUT, OUT.stat().st_size, "bytes")
print("sha256(result_text) =", hashlib.sha256(text.encode("utf-8")).hexdigest())
print("result_text chars =", len(text))
