#!/usr/bin/env bash
# Самодостаточный скрипт: пути считаются от каталога скрипта,
# поэтому он работает в любом клоне репозитория.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Повторная проверка grep-команд из отчёта по ТОЧНОМУ blob README базового коммита
# (blob 3ec70e58223c48dc62af667dce9dddd4c94b2b6c, извлечён из локального git-объектного
# хранилища; /tmp/ao-base уже удалён после уборки).
cd "$HERE" || exit 1
echo "README=$(pwd)/README.md"
echo "README_SHA256=$(sha256sum README.md | cut -d' ' -f1)"
echo "README_BYTES=$(wc -c < README.md)"
echo "README_LINES=$(wc -l < README.md)"
echo "GREP=$(grep --version | head -1)"

# Печать команды в кавычках, читаемых человеком: обычные аргументы — как есть,
# содержащие пробелы или спецсимволы — в одинарных кавычках.
show(){ local a; for a in "$@"; do
  if [ -z "$a" ] || printf '%s' "$a" | grep -q '[^A-Za-z0-9_./=:,@%+^-]'; then
    printf "'%s' " "$(printf '%s' "$a" | sed "s/'/'\\\\''/g")"
  else
    printf '%s ' "$a"
  fi
done; printf '\n'; }

run(){ local label="$1"; shift; echo "--- $label";
  printf '$ '; show "$@"; "$@" 2>&1; echo "EXIT=$?"; }

echo "===== G1 ====="
run "G1a" grep -n "arena_orchestrator status" README.md
run "G1b" grep -n "arena_orchestrator history" README.md
run "G1c" grep -n -i -E "^#+ .*status" README.md
run "G1d" grep -c -E "status" README.md
echo "===== G2 ====="
run "G2a" grep -n -E "не будет перезаписан|никогда не заменяет" README.md
run "G2b" bash -c "sed -n '39,80p' README.md | grep -n -E 'не будет перезаписан|никогда не заменяет'"
echo "===== G3 ====="
run "G3a" grep -n -E "ровно один JSON|ограждени|без текста вокруг" README.md
echo "===== G4 ====="
run "G4a" grep -n -i -E "git clone|clone" README.md
run "G4b" grep -n -i -E "python\.org|pip install|venv|virtualenv|winget|choco" README.md
run "G4c" grep -n -i -E "PATH" README.md
run "G4d" grep -n -i -E "Python \(3\.10" README.md
run "G4e (BRE, команда попытки 1)" grep -n -i "clone|установ|install|python.org|pip|venv|PATH" README.md
run "G4f (ERE)" grep -n -i -E "clone|установ|install|python.org|pip|venv|PATH" README.md
echo "===== G1 та же команда в §14 отчёта (кавычки сохранены) ====="
run "G1a' (кавычки)" grep -n "arena_orchestrator status" README.md
run "G1b' (кавычки)" grep -n "arena_orchestrator history" README.md
