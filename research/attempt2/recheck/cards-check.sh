#!/usr/bin/env bash
# Самодостаточный скрипт: пути считаются от каталога скрипта,
# поэтому он работает в любом клоне репозитория.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Отдельная проверка: apply ответа БЕЗ поля cards на СВЕЖЕМ (не закрытом) шаге.
# В предыдущих прогонах step уже был закрыт успешным apply, и срабатывала
# более ранняя проверка «ответ устарел», не доходя до валидации cards.
# Цель: доказать, что отсутствие cards отвергается именно валидатором ответа.
BASE=${AO_BASE:-$HERE/../base}
TMP=${AO_TMP:-$(mktemp -d /tmp/ao-cards-XXXXXX)}
PY=python3

if [ ! -d "$BASE/.git" ]; then
  echo "НЕТ БАЗОВОЙ КОПИИ: $BASE" >&2
  echo "Создайте её:" >&2
  echo "  git clone https://github.com/Creative36711/arena-orchestrator.git \"$BASE\"" >&2
  echo "  git -C \"$BASE\" checkout --detach 66b70f1c86840b21378b7be02b21c1fdcaa5fa5b" >&2
  echo "или передайте путь переменной AO_BASE." >&2
  exit 2
fi
rm -rf "$TMP"; mkdir -p "$TMP"
cd "$BASE" || exit 1

hr(){ echo; echo "===== $1 ====="; }
run(){ local label="$1"; shift; echo "--- $label"; echo "\$ $*"; "$@" 2>&1; echo "EXIT=$?"; }

DB="$TMP/db.sqlite"
hr "Подготовка: свежая миссия на новой временной БД"
run "init" $PY -m arena_orchestrator --db "$DB" init
run "project-create" $PY -m arena_orchestrator --db "$DB" project-create --id proj-cards-a2 --name "Фиктивный-пример-A2" --repo https://example.invalid/fictional-widget-a2
run "project-select" $PY -m arena_orchestrator --db "$DB" project-select proj-cards-a2
run "new-mission" $PY -m arena_orchestrator --db "$DB" new-mission --project proj-cards-a2 --goal "Добавить фиктивный виджет A2" --base-sha 0123456789abcdef0123456789abcdef01234567
run "prompt --out" $PY -m arena_orchestrator --db "$DB" prompt --out "$TMP/prompt-1.txt"

hr "Сборка ответа без поля cards"
$PY - "$TMP/prompt-1.txt" "$TMP/answer-missing.json" <<'PYEOF'
import json, sys
text = open(sys.argv[1], encoding="utf-8-sig").read()
block = text[text.index("{"):text.rindex("}") + 1]
tmpl = json.loads(block)
answer = {
    "type": "mission_proposal",
    "project_id": tmpl["project_id"],
    "mission_id": tmpl["mission_id"],
    "step_id": tmpl["step_id"],
    "goal": "Добавить фиктивный виджет A2",
}
json.dump(answer, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("answer-missing.json written; mission_id=%s step_id=%s" % (tmpl["mission_id"], tmpl["step_id"]))
print("HAS_CARDS_KEY=%s" % ("cards" in answer))
PYEOF
echo "--- содержимое answer-missing.json ---"
cat "$TMP/answer-missing.json"; echo

hr "apply без поля cards на СВЕЖЕМ шаге (ожидается отказ валидатора cards)"
run "apply без поля cards" $PY -m arena_orchestrator --db "$DB" apply --file "$TMP/answer-missing.json"

hr "apply с пустым cards[]"
$PY - "$TMP/answer-missing.json" "$TMP/answer-empty-cards.json" <<'PYEOF'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
d["cards"] = []
json.dump(d, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PYEOF
run "apply с пустым cards" $PY -m arena_orchestrator --db "$DB" apply --file "$TMP/answer-empty-cards.json"

hr "Контроль: тот же свежий шаг принимает корректный ответ (cards на месте)"
$PY - "$TMP/prompt-1.txt" "$TMP/answer-ok.json" <<'PYEOF'
import json, sys
text = open(sys.argv[1], encoding="utf-8-sig").read()
block = text[text.index("{"):text.rindex("}") + 1]
tmpl = json.loads(block)
answer = {
    "type": "mission_proposal",
    "project_id": tmpl["project_id"],
    "mission_id": tmpl["mission_id"],
    "step_id": tmpl["step_id"],
    "goal": "Добавить фиктивный виджет A2",
    "cards": [{
        "id": "card-1",
        "title": "Фиктивная карточка A2",
        "description": "Фиктивное описание карточки для проверки полного цикла.",
        "criteria": ["Фиктивный критерий 1.", "Фиктивный критерий 2."],
        "code_change": False,
    }],
}
json.dump(answer, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PYEOF
run "apply с корректным cards" $PY -m arena_orchestrator --db "$DB" apply --file "$TMP/answer-ok.json"

hr "Состояние по умолчанию и репозиторий"
echo "DEFAULT_DB_EXISTS=$( [ -e "$HOME/.local/share/arena-orchestrator/orchestrator.db" ] && echo true || echo false )"
echo "DEFAULT_DIR_EXISTS=$( [ -e "$HOME/.local/share/arena-orchestrator" ] && echo true || echo false )"
echo "ORCHESTRATOR_DB_SET=${ORCHESTRATOR_DB:-<unset>}"
echo "PWD=$(pwd)"
echo "HEAD=$(git rev-parse HEAD)"
echo "GIT_STATUS=[$(git status --short --untracked-files=all)]"
