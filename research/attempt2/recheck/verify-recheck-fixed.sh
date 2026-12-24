#!/usr/bin/env bash
# Самодостаточный скрипт: пути считаются от каталога скрипта,
# поэтому он работает в любом клоне репозитория.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Контрольный повтор attempt 2: полный цикл CLI на новой временной БД,
# только явный --db, фиктивные данные. Ни одной команды без --db.
# Базовый репозиторий — clone базового коммита 66b70f1c (переменная AO_BASE).
BASE=${AO_BASE:-$HERE/../base}
TMP=${AO_TMP:-$(mktemp -d /tmp/ao-recheck-XXXXXX)}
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

hr(){ echo; echo "===== $1 ====="; }
run(){ local label="$1"; shift; echo "--- $label"; echo "\$ $*"; "$@" 2>&1; echo "EXIT=$?"; }

cd "$BASE" || exit 1
hr "0. Контекст"
echo "PWD=$(pwd)"
echo "HEAD=$(git rev-parse HEAD)"
echo "README_BLOB=$(git rev-parse HEAD:README.md)"
echo "README_BYTES=$(wc -c < README.md)"
echo "README_LINES=$(wc -l < README.md)"
echo "GIT_STATUS=[$(git status --short --untracked-files=all)]"
echo "GREP=$(grep --version | head -1)"
echo "PYTHON=$($PY -V 2>&1)"
echo "OS=$(uname -srm)"

hr "1. Полный цикл на временной БД (явный --db)"
DB="$TMP/db.sqlite"
run "init" $PY -m arena_orchestrator --db "$DB" init
run "project-create" $PY -m arena_orchestrator --db "$DB" project-create --id proj-example-a2 --name "Фиктивный-пример-A2" --repo https://example.invalid/fictional-widget-a2
run "project-select" $PY -m arena_orchestrator --db "$DB" project-select proj-example-a2
run "new-mission" $PY -m arena_orchestrator --db "$DB" new-mission --project proj-example-a2 --goal "Добавить фиктивный виджет A2" --base-sha 0123456789abcdef0123456789abcdef01234567
run "prompt --out" $PY -m arena_orchestrator --db "$DB" prompt --out "$TMP/prompt-1.txt"
echo "PROMPT_SIZE=$(wc -c < "$TMP/prompt-1.txt")"
echo "PROMPT_SHA256=$(sha256sum "$TMP/prompt-1.txt" | cut -d' ' -f1)"
run "собрать ответ по шаблону из промпта" python3 "$HERE/../build-answer.py" "$TMP/prompt-1.txt" "$TMP/answer-1.json"
run "apply --file" $PY -m arena_orchestrator --db "$DB" apply --file "$TMP/answer-1.json"
run "status" $PY -m arena_orchestrator --db "$DB" status
run "history --limit 3" $PY -m arena_orchestrator --db "$DB" history --limit 3

hr "2. Отрицательные тесты — только явный несуществующий временный --db"
MISS="$TMP/does-not-exist/db.sqlite"
run "status на несуществующем --db" $PY -m arena_orchestrator --db "$MISS" status
echo "FILE_EXISTS=$( [ -e "$MISS" ] && echo true || echo false )"
echo "DIR_EXISTS=$( [ -e "$TMP/does-not-exist" ] && echo true || echo false )"
run "project-list на несуществующем --db" $PY -m arena_orchestrator --db "$MISS" project-list
echo "FILE_EXISTS_AFTER=$( [ -e "$MISS" ] && echo true || echo false )"

hr "3. init — единственная команда, создающая БД"
run "init в новом каталоге" $PY -m arena_orchestrator --db "$TMP/never/db.sqlite" init
echo "FILE_EXISTS=$( [ -e "$TMP/never/db.sqlite" ] && echo true || echo false )"
run "init повторно на готовой БД" $PY -m arena_orchestrator --db "$DB" init

hr "4. Отказы цикла"
run "повторный prompt --out в тот же файл" $PY -m arena_orchestrator --db "$DB" prompt --out "$TMP/prompt-1.txt"
echo "PROMPT_SIZE_STILL=$(wc -c < "$TMP/prompt-1.txt")"
python3 - "$TMP/answer-1.json" "$TMP/answer-fenced.json" <<'PY'
import sys
s=open(sys.argv[1],encoding='utf-8').read()
open(sys.argv[2],'w',encoding='utf-8').write('```json\n'+s+'\n```\n')
PY
run "apply с ограждением (fenced)" $PY -m arena_orchestrator --db "$DB" apply --file "$TMP/answer-fenced.json"
python3 - "$TMP/answer-1.json" "$TMP/answer-missing.json" <<'PY'
import json,sys
d=json.load(open(sys.argv[1],encoding='utf-8'))
d.pop('cards',None)
json.dump(d,open(sys.argv[2],'w',encoding='utf-8'),ensure_ascii=False)
PY
run "apply без поля cards" $PY -m arena_orchestrator --db "$DB" apply --file "$TMP/answer-missing.json"

hr "5. База по умолчанию — только чтение пути, программа без --db не запускалась"
echo "DEFAULT_DB_EXISTS=$( [ -e "$HOME/.local/share/arena-orchestrator/orchestrator.db" ] && echo true || echo false )"
echo "DEFAULT_DIR_EXISTS=$( [ -e "$HOME/.local/share/arena-orchestrator" ] && echo true || echo false )"
echo "ORCHESTRATOR_DB_SET=${ORCHESTRATOR_DB:-<unset>}"

hr "6. Репозиторий после всех проверок"
echo "PWD=$(pwd)"
echo "HEAD=$(git rev-parse HEAD)"
echo "GIT_STATUS=[$(git status --short --untracked-files=all)]"
