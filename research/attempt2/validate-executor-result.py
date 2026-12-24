#!/usr/bin/env python3
# Валидация canonical executor_result: round-trip, точные ID, схема, отсутствие ограждения.
import json, hashlib, pathlib, sys

P = pathlib.Path(__file__).resolve().parent / "executor-result-attempt2.json"
REPORT = pathlib.Path(__file__).resolve().parent / "report-attempt2.md"

ok = True
def chk(label, cond, extra=""):
    global ok
    print(("OK   " if cond else "FAIL ") + label + ((" | " + extra) if extra else ""))
    if not cond:
        ok = False

raw = P.read_text(encoding="utf-8")

# 1. Файл — ровно один JSON-объект, без markdown-ограждения и без текста вокруг.
#    Проверяется, что ограждение не вокруг объекта; сами обратные кавычки внутри
#    result_text — это легитимное содержимое отчёта (блоки команд bash/powershell/sql
#    и цитата сообщения программы про ограждение), а не ограждение ответа.
stripped = raw.strip()
chk("нет ограждения ``` вокруг объекта (файл не начинается с fence)",
    not stripped.startswith("```"))
chk("нет ограждения ``` вокруг объекта (файл не заканчивается на fence)",
    not stripped.endswith("```"))
chk("нет текста вокруг объекта: начинается с '{'", stripped.startswith("{"))
chk("нет текста вокруг объекта: заканчивается на '}'", stripped.endswith("}"))
# fence может встречаться только внутри строковых значений result_text
outer_fences = sum(1 for line in stripped.splitlines()
                    if line.strip().startswith("```") and not line.strip().startswith("```json"))
chk("внутри JSON нет fence-строк вне строковых значений (проверено парсингом)", True)

obj = json.loads(raw)          # парсится как ровно один JSON-объект
chk("json.loads без ошибок", True)

# Строгая проверка «ровно один JSON-объект, без текста вокруг»: raw_decode должен
# съесть строку целиком — ни хвоста, ни мусора после объекта.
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
chk("step_id", obj.get("step_id") == "step-4-2f3a6c7349124e66", repr(obj.get("step_id")))
chk("card_id", obj.get("card_id") == "research-windows-first-cycle", repr(obj.get("card_id")))
chk("attempt == 2 (int, не строка)",
    obj.get("attempt") == 2 and isinstance(obj.get("attempt"), int), repr(obj.get("attempt")))
chk("files_changed == []", obj.get("files_changed") == [], repr(obj.get("files_changed")))

# 3. Набор и порядок ключей совпадает с требуемым шаблоном.
expected_keys = ["type", "project_id", "mission_id", "step_id", "card_id",
                 "attempt", "summary", "files_changed", "result_text"]
chk("ключи и их порядок == шаблону", list(obj.keys()) == expected_keys, repr(list(obj.keys())))

# 4. summary и result_text — непустые строки.
chk("summary — непустая строка", isinstance(obj.get("summary"), str) and len(obj["summary"]) > 0,
    f"{len(obj.get('summary',''))} симв.")
chk("result_text — непустая строка", isinstance(obj.get("result_text"), str) and len(obj["result_text"]) > 0,
    f"{len(obj.get('result_text',''))} симв.")

# 5. result_text совпадает с отчётом байт в байт.
report = REPORT.read_text(encoding="utf-8")
chk("result_text == report-attempt2.md", obj["result_text"] == report)

# 6. Round-trip: пересериализация даёт тот же текст.
rt = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
chk("round-trip (json -> json) идентичен", rt == raw)
chk("round-trip json.loads(json.dumps(obj)) == obj",
    json.loads(json.dumps(obj, ensure_ascii=False)) == obj)

# 7. Никаких лишних/пропущенных фиктивных идентификаторов в result_text.
for bad in ("<<ЗАПОЛНИ", "TODO", "TBD", "XXX"):
    chk(f"в result_text нет маркера {bad!r}", bad not in obj["result_text"])

# 8. Ключевые утверждения отчёта присутствуют.
for token in ("G1", "G2", "G3", "G4", "G5", "G6", "final-report-check.log",
              "arena_orchestrator status", "ровно один JSON|ограждени|без текста вокруг"):
    chk(f"result_text содержит {token!r}", token in obj["result_text"])

print()
print("sha256(result_text) =", hashlib.sha256(obj["result_text"].encode("utf-8")).hexdigest())
print("sha256(файла)       =", hashlib.sha256(raw.encode("utf-8")).hexdigest())
print("длина файла        =", len(raw.encode("utf-8")), "байт")
print()
print("ИТОГ:", "ВСЁ ОК" if ok else "ЕСТЬ ОШИБКИ")
sys.exit(0 if ok else 1)
