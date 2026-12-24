#!/usr/bin/env bash
# Самодостаточный скрипт: пути считаются от каталога скрипта,
# поэтому он работает в любом клоне репозитория.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Финальная сверка: каждая команда, процитированная в report-attempt2.md,
# запускается на базовой копии README и её код вывода сверяется с отчётом.
# Ожидаемые коды зашиты в таблицу EXPECT; расхождение -> FAIL.
set -uo pipefail

cd "$HERE" || exit 99

pass=0; fail=0
chk() { # chk <описание> <ожидаемый exit> <команда...>
  local desc="$1" want="$2"; shift 2
  local out rc
  out="$("$@" 2>&1)"; rc=$?
  if [ "$rc" = "$want" ]; then
    printf 'OK   %-58s exit=%s\n' "$desc" "$rc"
    [ -n "$out" ] && printf '     вывод: %s\n' "$(printf '%s' "$out" | head -2 | tr '\n' '~')"
    pass=$((pass+1))
  else
    printf 'FAIL %-58s ожидался exit=%s, получен exit=%s\n' "$desc" "$want" "$rc"
    printf '     вывод: %s\n' "$(printf '%s' "$out" | head -3 | tr '\n' '~')"
    fail=$((fail+1))
  fi
}

echo "=== §4 G1 ==="
chk 'G1a grep -n "arena_orchestrator status"'        1 grep -n "arena_orchestrator status" README.md
chk 'G1b grep -n "arena_orchestrator history"'       1 grep -n "arena_orchestrator history" README.md
chk 'G1c grep -n -i -E "^#+ .*status"'                1 grep -n -i -E "^#+ .*status" README.md
chk 'G1d grep -c -E "status"'                        0 grep -c -E "status" README.md

echo "=== §5 G2 ==="
chk "G2a grep -n -E 'не будет перезаписан|никогда не заменяет'" 0 \
    grep -n -E 'не будет перезаписан|никогда не заменяет' README.md
chk "G2b sed 39..80 | grep -E 'не будет...|никогда...'" 1 \
    bash -c "sed -n '39,80p' README.md | grep -n -E 'не будет перезаписан|никогда не заменяет'"

echo "=== §6 G3 ==="
chk "G3a grep -n -E 'ровно один JSON|ограждени|без текста вокруг'" 1 \
    grep -n -E 'ровно один JSON|ограждени|без текста вокруг' README.md

echo "=== §7 G4 ==="
chk 'G4a grep -n -i -E "git clone|clone"'             1 grep -n -i -E 'git clone|clone' README.md
chk 'G4b grep -n -i -E "python.org|pip install|venv..."' 1 \
    grep -n -i -E 'python\.org|pip install|venv|virtualenv|winget|choco' README.md
chk 'G4c grep -n -i -E "PATH"'                        1 grep -n -i -E 'PATH' README.md
chk 'G4d grep -n -i -E "Python \(3\.10"'              0 grep -n -i -E 'Python \(3\.10' README.md
chk 'G4e BRE без -E, неэкранированный | (попытка 1)'  1 \
    grep -n -i 'clone|установ|install|python.org|pip|venv|PATH' README.md
chk 'G4f ERE, неэкранированный |'                     0 \
    grep -n -i -E 'clone|установ|install|python.org|pip|venv|PATH' README.md

echo "=== контроль: формы, которые НЕ воспроизводят заявленный результат ==="
chk 'BRE с экранированным \| (GNU-альтернатива)'      0 \
    grep -n -i 'clone\|установ\|install\|python.org\|pip\|venv\|PATH' README.md
chk 'ERE с экранированным \| (литерал)'               1 \
    grep -n -i -E 'clone\|установ\|install\|python.org\|pip\|venv\|PATH' README.md
chk 'G3 с экранированным \| (ERE, литерал)'           1 \
    grep -n -E 'ровно один JSON\|ограждени\|без текста вокруг' README.md
chk 'G1 без кавычек (grep трактует status как файл)'   2 \
    grep -n arena_orchestrator status README.md
chk 'G2 с экранированным \| (ERE, литерал)'           1 \
    grep -n -E 'не будет перезаписан\|никогда не заменяет' README.md

echo
echo "ИТОГО: OK=$pass FAIL=$fail"
[ "$fail" = 0 ] || exit 1
