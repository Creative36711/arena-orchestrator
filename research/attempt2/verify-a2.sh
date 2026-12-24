#!/usr/bin/env bash
# Самодостаточный скрипт: пути считаются от каталога скрипта,
# поэтому он работает в любом клоне репозитория.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Проверки попытки 2 карточки research-windows-first-cycle.
# Рабочий каталог для grep — корень БАЗОВОГО репозитория (переменная AO_BASE).
# Временная БД — только через явный --db в /tmp. Команды без --db НЕ выполняются.

BASE=${AO_BASE:-$HERE/base}
TMP=${AO_TMP:-$(mktemp -d /tmp/ao-a2w-XXXXXX)}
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
echo "GIT_STATUS=[$(git status --short --untracked-files=all)]"
echo "GREP=$(grep --version | head -1)"
echo "PYTHON=$($PY -V 2>&1)"
echo "OS=$(uname -srm)"

hr "1. G4 — команды из корня базового репозитория"
run "G4a clone (ожидается exit 1, пусто)" grep -n -i -E "git clone|clone" README.md
run "G4b установка Python/venv (ожидается exit 1, пусто)" grep -n -i -E "python\.org|pip install|venv|virtualenv|winget|choco" README.md
run "G4c PATH (ожидается exit 1, пусто)" grep -n -i -E "PATH" README.md
run "G4d единственное упоминание требований к Python (ожидается exit 0, строка 7)" grep -n -i -E "Python \(3\.10" README.md
run "G4e команда попытки 1 в BRE: | литерал (ожидается exit 1, пусто)" grep -n -i "clone|установ|install|python.org|pip|venv|PATH" README.md
run "G4f та же в ERE (ожидается exit 0)" grep -n -i -E "clone|установ|install|python.org|pip|venv|PATH" README.md

hr "2. G1 — status/history в README не показаны"
run "G1a arena_orchestrator status (ожидается exit 1, пусто)" grep -n "arena_orchestrator status" README.md
run "G1b arena_orchestrator history (ожидается exit 1, пусто)" grep -n "arena_orchestrator history" README.md
run "G1c раздел про status (ожидается exit 1, пусто)" grep -n -i -E "^#+ .*status" README.md
run "G1d где README ссылается на status (ожидается exit 0)" grep -c -E "status" README.md

hr "3. G2 — правило не перезаписывать файл"
run "G2a где правило (ожидается exit 0)" grep -n -E "не будет перезаписан|никогда не заменяет" README.md
run "G2b в Быстром старте (строки 39-80) правила нет (ожидается exit 1, пусто)" \
    bash -c "sed -n '39,80p' README.md | grep -n -E 'не будет перезаписан|никогда не заменяет'"

hr "4. G3 — требование ровно один JSON-объект"
run "G3a (ожидается exit 1, пусто)" grep -n -E "ровно один JSON|ограждени|без текста вокруг" README.md

hr "5. Временная БД: полный цикл, явный --db, фиктивные данные"
DB="$TMP/db.sqlite"
run "init" $PY -m arena_orchestrator --db "$DB" init
run "project-create" $PY -m arena_orchestrator --db "$DB" project-create --id proj-example-a2 --name "Фиктивный-пример-A2" --repo "https://example.invalid/fictional-widget-a2"
run "project-select" $PY -m arena_orchestrator --db "$DB" project-select proj-example-a2
run "new-mission" $PY -m arena_orchestrator --db "$DB" new-mission --project proj-example-a2 --goal "Добавить фиктивный виджет A2" --base-sha 0123456789abcdef0123456789abcdef01234567
run "prompt --out" $PY -m arena_orchestrator --db "$DB" prompt --out "$TMP/prompt-1.txt"
echo "PROMPT_SIZE=$(wc -c < "$TMP/prompt-1.txt")"

run "собрать ответ по шаблону из промпта" python3 "$HERE/build-answer.py" "$TMP/prompt-1.txt" "$TMP/answer-1.json"
run "apply --file (ожидается exit 0, applied=true)" $PY -m arena_orchestrator --db "$DB" apply --file "$TMP/answer-1.json"
run "status после apply" $PY -m arena_orchestrator --db "$DB" status
run "history --limit 3" $PY -m arena_orchestrator --db "$DB" history --limit 3

hr "6. Критерий 5 — отказ на ЯВНО несуществующем временном --db"
MISS="$TMP/does-not-exist/db.sqlite"
run "status на несуществующем --db (ожидается exit 2)" $PY -m arena_orchestrator --db "$MISS" status
echo "FILE_EXISTS=$( [ -e "$MISS" ] && echo true || echo false )"
echo "DIR_EXISTS=$( [ -e "$TMP/does-not-exist" ] && echo true || echo false )"
run "project-list на несуществующем --db (ожидается exit 2)" $PY -m arena_orchestrator --db "$MISS" project-list
echo "FILE_EXISTS_AFTER=$( [ -e "$MISS" ] && echo true || echo false )"

hr "7. init — единственная команда, создающая БД"
run "init в новом каталоге (ожидается exit 0, created=true)" $PY -m arena_orchestrator --db "$TMP/never/db.sqlite" init
echo "FILE_EXISTS=$( [ -e "$TMP/never/db.sqlite" ] && echo true || echo false )"
run "init повторно (ожидается exit 0, created=false)" $PY -m arena_orchestrator --db "$DB" init

hr "8. Отказы цикла"
run "повторный prompt --out в тот же файл (ожидается exit 2)" $PY -m arena_orchestrator --db "$DB" prompt --out "$TMP/prompt-1.txt"
echo "PROMPT_SIZE_STILL=$(wc -c < "$TMP/prompt-1.txt")"
python3 - "$TMP/answer-1.json" "$TMP/answer-fenced.json" <<'PY'
import sys
s=open(sys.argv[1],encoding='utf-8').read()
open(sys.argv[2],'w',encoding='utf-8').write('```json\n'+s+'\n```\n')
PY
run "apply с ограждением (ожидается exit 2)" $PY -m arena_orchestrator --db "$DB" apply --file "$TMP/answer-fenced.json"
python3 - "$TMP/answer-1.json" "$TMP/answer-missing.json" <<'PY'
import json,sys
d=json.load(open(sys.argv[1],encoding='utf-8'))
d.pop('cards',None)
json.dump(d,open(sys.argv[2],'w',encoding='utf-8'),ensure_ascii=False)
PY
run "apply без поля cards (ожидается exit 2)" $PY -m arena_orchestrator --db "$DB" apply --file "$TMP/answer-missing.json"

hr "9. База по умолчанию не затрагивается (только чтение пути, программа без --db не запускалась)"
echo "DEFAULT_DB_EXISTS=$( [ -e "$HOME/.local/share/arena-orchestrator/orchestrator.db" ] && echo true || echo false )"
echo "DEFAULT_DIR_EXISTS=$( [ -e "$HOME/.local/share/arena-orchestrator" ] && echo true || echo false )"

hr "10. Репозиторий после всех проверок"
echo "PWD=$(pwd)"
echo "HEAD=$(git rev-parse HEAD)"
echo "GIT_STATUS=[$(git status --short --untracked-files=all)]"

echo; echo "TMP_DIR=$TMP"; echo "DB=$DB"; echo "PROMPT=$TMP/prompt-1.txt"
echo "PROMPT_SHA256=$(sha256sum "$TMP/prompt-1.txt" | cut -d' ' -f1)"
echo "ANSWER=$TMP/answer-1.json"
