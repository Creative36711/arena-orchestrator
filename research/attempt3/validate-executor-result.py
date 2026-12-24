#!/usr/bin/env python3
# Валидация canonical executor_result попытки 3: round-trip, точные ID, схема, отсутствие ограждения.
import json, hashlib, pathlib, sys

P = pathlib.Path(__file__).resolve().parent / "executor-result-attempt3.json"
REPORT = pathlib.Path(__file__).resolve().parent / "report-attempt3.md"

ok = True
def chk(label, cond, extra=""):
    global ok
    print(("OK   " if cond else "FAIL ") + label + ((" | " + extra) if extra else ""))
    if not cond:
        ok = False

raw = P.read_text(encoding="utf-8")

# 1. Файл — ровно один JSON-объект, без markdown-ограждения и без текста вокруг.
stripped = raw.strip()
chk("нет ограждения ``` вокруг объекта (файл не начинается с fence)",
    not stripped.startswith("```"))
chk("нет ограждения ``` вокруг объекта (файл не заканчивается на fence)",
    not stripped.endswith("```"))
chk("нет текста вокруг объекта: начинается с '{'", stripped.startswith("{"))
chk("нет текста вокруг объекта: заканчивается с '}'", stripped.endswith("}"))

obj = json.loads(raw)
chk("json.loads без ошибок", True)

dec = json.JSONDecoder()
obj_one, end = dec.raw_decode(stripped)
chk("raw_decode съедает строку целиком (нет текста вокруг)", end == len(stripped),
    f"end={end} len={len(stripped)}")
chk("raw_decode даёт тот же объект", obj_one == obj)

chk("верхний уровень — dict", isinstance(obj, dict))
chk("ровно один JSON-объект (нет массива)", isinstance(obj, dict) and not isinstance(obj, list))

# 2. Точные идентификаторы.
chk("type == executor_result", obj.get("type") == "executor_result", repr(obj.get("type")))
chk("project_id", obj.get("project_id") == "b0e180ca47d84696866cc3f7f6e14415", repr(obj.get("project_id")))
chk("mission_id", obj.get("mission_id") == "5ecb772260bd4556adf7131ab85684fd", repr(obj.get("mission_id")))
chk("step_id", obj.get("step_id") == "step-6-c1777c93205444f6", repr(obj.get("step_id")))
chk("card_id", obj.get("card_id") == "research-windows-first-cycle", repr(obj.get("card_id")))
chk("attempt == 3 (int, не строка)",
    obj.get("attempt") == 3 and isinstance(obj.get("attempt"), int), repr(obj.get("attempt")))
chk("files_changed == []", obj.get("files_changed") == [], repr(obj.get("files_changed")))

# 3. Набор и порядок ключей совпадает с требуемым шаблоном.
expected_keys = ["type", "project_id", "mission_id", "step_id", "card_id",
                 "attempt", "summary", "files_changed", "result_text"]
chk("ключи и их порядок == шаблону", list(obj.keys()) == expected_keys, repr(list(obj.keys())))

# 4. Карточка не меняет код -> поля sha/branch/pushed должны отсутствовать.
chk("поля sha/branch/pushed отсутствуют (карточка не меняет код)",
    not any(k in obj for k in ("sha", "branch", "pushed")))

# 5. result_text совпадает с файлом отчёта побайтово.
report_text = REPORT.read_text(encoding="utf-8")
chk("result_text == report-attempt3.md (побайтово)", obj["result_text"] == report_text)
chk("sha256(result_text) совпадает с отчётом",
    hashlib.sha256(obj["result_text"].encode("utf-8")).hexdigest()
    == hashlib.sha256(report_text.encode("utf-8")).hexdigest(),
    hashlib.sha256(report_text.encode("utf-8")).hexdigest())

# 6. summary непустой и без markdown-ограждения.
chk("summary непустой", bool(obj["summary"].strip()))
chk("summary без ограждения ```", "```" not in obj["summary"])

# 7. Отчёт не содержит предрешающего предписания по G5 (замечание 6).
chk("в отчёте нет предписания «достаточно добавить в README короткий пример отказа»",
    "достаточно добавить в README короткий пример отказа" not in report_text)
chk("в отчёте нет утверждения «правка кода для этого не требуется»",
    "правка кода для этого не требуется" not in report_text)
chk("в отчёте есть §22 «Наблюления вне объёма подтверждённых пробелов»",
    "## 22. Наблюдения вне объёма подтверждённых пробелов" in report_text)
chk("в отчёте есть §21 про отдельную сессию Auditor",
    "## 21. Отдельная сессия Auditor" in report_text)
chk("в summary нет предписания по G5",
    "достаточно добавить в README" not in obj["summary"]
    and "правка кода для этого не требуется" not in obj["summary"])
# 7b. Отчёт ссылается на точные места README и исходника (критерий 7, замечание 5).
for needle in ["103\u2013119", "process.py:41", "\u041d\u0435\u0437\u0430\u0432\u0438\u0441\u0438\u043c\u0430\u044f \u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0430",
               "\u043e\u0442\u043a\u0440\u044b\u0432\u0430\u0439\u0442\u0435 **\u043d\u043e\u0432\u0443\u044e** \u0441\u0435\u0441\u0441\u0438\u044e Auditor",
               "\u041d\u0435\u0437\u0430\u0432\u0438\u0441\u0438\u043c\u043e\u0441\u0442\u044c:",
               "hidden_from_auditor"]:
    chk(f"\u0432 \u043e\u0442\u0447\u0451\u0442\u0435 \u0435\u0441\u0442\u044c \u0442\u043e\u0447\u043d\u0430\u044f \u043e\u043f\u043e\u0440\u0430: {needle!r}", needle in report_text)

# 8. Подтверждённые пробелы G1–G4 (§4–§7) и §17 не изменены против попытки 2.
A2 = pathlib.Path(__file__).resolve().parent.parent / "attempt2" / "report-attempt2.md"
if A2.exists():
    import re
    def sections(p):
        t = p.read_text(encoding="utf-8")
        parts = re.split(r"(?m)^(## .*)$", t)
        out = {}
        for i in range(1, len(parts), 2):
            out[parts[i].strip()] = parts[i + 1]
        return out
    a2 = sections(A2)
    a3 = sections(REPORT)
    for sec in ["## 4. G1 — `status`: нет примера вызова и нет раздела",
                "## 5. G2 — повторное имя файла",
                "## 6. G3 — требование «ровно один JSON-объект без ограждения из трёх обратных кавычек» в README отсутствует",
                "## 7. G4 — prerequisites: раздел отсутствует; DNS отделён",
                "## 17. Финальная сверка: каждая команда отчёта — с ожидаемым кодом"]:
        chk(f"раздел не изменён против попытки 2: {sec[:48]}",
            sec in a2 and sec in a3 and a2[sec] == a3[sec])
else:
    print("SKIP  сверка с попыткой 2 (файл попытки 2 не найден)")

print()
print("RESULT:", "ALL OK" if ok else "FAILURES PRESENT")
sys.exit(0 if ok else 1)
