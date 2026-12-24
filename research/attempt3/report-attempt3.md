# research-windows-first-cycle, попытка 3 из 3 — добавлен раздел об инструкции по отдельной сессии Auditor, убрано предписание по G5

Отчёт попытки 3 — это отчёт попытки 2 с двумя точечными правками, которые сделаны по
замечаниям аудитора 5 и 6. **Подтверждённые пробелы G1–G4 (§4–§7) и итоговая сверка §17
не менялись ни на слово.** Всё остальное — попытка 2 — сохранено как есть, включая первичные
данные первой попытки (§18) и состояние репозитория (§19).

Что изменено против попытки 2:

1. **Добавлен §21 «Отдельная сессия Auditor: где именно это описано и насколько описания
   хватает»** (замечание 5, критерий 7). В нём — точные места на базовом коммите
   `66b70f1c86840b21378b7be02b21c1fdcaa5fa5b`: README «Независимая проверка» строки 103–119,
   `arena_orchestrator/process.py:41` (`_NEXT_ACTION[AUDITOR]`), `process.py:135–137`
   (предупреждение о неотправленной ветке), строки 13–14 промпта Auditor, README строки
   374–381 («Чего программа не проверяет»); оценка достаточности **по семи элементам** из
   замечания; §21.4 — свип `--help` всех 16 команд на обеих платформах, где указаний про
   новую сессию Auditor нет; §21.3 — три подтверждения наблюдением (`next_action` на
   стадии `awaiting_auditor`, отсутствие `summary` и наличие `result_text` в промпте
   Auditor, дословное предупреждение о неотправленной ветке) и полный обратный цикл
   clarification. **Отдельная сессия Auditor не создавалась.**
2. **Убрано предрешающее предложение из §8** (замечание 6, критерий 10): последнее предложение
   §8 в отчёте попытки 2 предписывало владельцу конкретное изменение README по G5 и утверждало,
   что правки кода для этого не нужны. Это прямое предписание конкретной правки — оно удалено
   целиком, без замены. Теперь §8 заканчивается фразой о том, что предложений по G5 в отчёте
   нет, а наблюдение вынесено в **§22 «Наблюдения вне объёма подтверждённых пробелов»** —
   отдельный раздел вне объёма, где оно не смешано с подтверждёнными пробелами. Дословная
   формулировка удалённого предложения остаётся в отчёте попытки 2 (§8, файл
   `research/attempt2/report-attempt2.md`) — в настоящем отчёте её нет, что проверяется одним
   поиском по строке.
3. **Исправлены две строки §20.1**: строка критерия 7 теперь указывает на §21 с точными
   разделами и оценкой (вместо «оценка — за владельцем»), строка критерия 10 теперь правдиво
   описывает состояние отчёта после удаления предписания.
4. **G1–G4 (§4–§7), §9, §10, §11–§20.2, §20.3, §20.4 и §17–§19 не менялись.** Правки
   затронули только §8 (удаление последнего предложения), §20.1 (две строки) и добавленные
   §21–§22.

Всё остальное в этом отчёте — результаты попытки 2; ниже они воспроизведены без изменений.

---

## 1. Короткий вывод: что изменилось против попытки 1

1. **G4 исправлена.** Команда попытки 1 `grep -n -i "clone|установ|install|python.org|pip|venv|PATH" README.md` в BRE трактует `|` как литерал и даёт exit 1 и пустой вывод — заявленное «единственное совпадение — строка 7» ей не подтверждается. Корректная ERE-команда из корня базового репозитория даёт **exit 0, строку 131**, а требования к Python — **exit 0, строку 7**. Результаты совпали на Linux (GNU grep 3.8) и на ПК владельца (GNU grep 3.12).
2. **DNS-сбой клонирования отделён** от вывода по G4: `EXIT=128 … Could not resolve host: github.com` (попытка 1) — временное сетевое событие машины, не свойство README; как основание G4 не используется. В попытке 2 клон в песочнице прошёл с exit 0.
3. **G5 — не подтверждён.** Основание остаётся спорным: README «Файл базы» уже описывает отказ, а сам отчёт попытки 1 называл это подтверждением, а не дефектом. Во второй попытке проба по пути по умолчанию не выполнялась (см. §18: именно она нарушала критерий 5 в первой попытке), поэтому G5 не подтверждён ни как пробел, ни как отсутствие пробела. Подтверждены G1–G4.
4. **Проверка по пути по умолчанию убрана** (замечание 1): ни одной команды без `--db` ни на Windows, ни на Linux; `ORCHESTRATOR_DB` не задавался. Отрицательный тест — только с явно несуществующим временным `--db`, с проверкой, что файл и каталог не созданы. Это подтверждено по точному коду шагов (все вызовы `python -m arena_orchestrator` на Windows передают `--db`), а не только по журналам.
5. **Раздел «точные команды» переписан** (замечание 4): вместо `PYTHONPATH=/path/to/arena-orchestrator` — конкретный путь к базовой копии и `cd` в корень репозитория, где лежит `README.md`; добавлены версии и ожидаемые коды выхода.
6. **Windows-журналы полные и побайтово сверены с сервером.** Каждая выгрузка `relay_uploads` id 18–28 пересчитана прямо на сервере: `md5(decode(body,'base64'))` и `sha256(...)`. Восстановлены authoritative-версии **всех одиннадцати** журналов; их md5 и SHA-256 совпадают с серверными до байта (сверка — `verify-auth.py`, журнал `verify-auth.log`, 11/11 OK). Отдельно зафиксировано, как соотносятся с сервером локальные копии: `j-final.txt` и `i-refusals.txt` совпадают побайтово; `c-cycle.txt`, `g-integrity.txt`, `a-env.txt` — после добавления UTF-8 BOM (3 байта); `b-g4.txt` (1691 против 1694) и `f-refusals.txt` (1644 против 1398) расходятся содержательно и авторитетом не являются.
7. **Противоречие по `--db` снято.** В промежуточной версии отчёта утверждалось, что «ни одной команды без `--db` не выполнялось», и это считалось неподтверждённым, потому что локальная копия `f-refusals.txt` содержала заголовок «status без --db». Authoritative-версия upload 20 показывает, что этот заголовок был искажён: в серверном файле он гласит «status **на несуществующем --db**», и все три команды в нём содержат явный `--db`. Дополнительно весь код шагов задач попытки 2 на Windows проверен построчно: ни одного вызова `python -m arena_orchestrator` без `--db` нет. Утверждение теперь подтверждено, а не опровергнуто.
8. **Изолирован случай `apply` без поля `cards`** (было «не проверено»): на свежем, ещё не закрытом шаге отказ отдаёт `Отказ: mission_proposal: отсутствуют обязательные поля: cards` (exit 2), а пустой `cards[]` — `Отказ: cards: ожидается хотя бы одна карточка` (exit 2); контрольный `apply` с корректным `cards` на том же шаге проходит (exit 0, `applied: true`).
9. **Контрольный Linux-прогон перезапущен и завершён полностью** (exit 0): ранее `verify-recheck.sh` обрывался на синтаксической ошибке в heredoc — bash выдавал сообщение ниже (журнал `recheck/verify-recheck.log`, строка 225). Синтаксис исправлен (`bash -n` — exit 0), прогон прошёл все шесть разделов, включая отказ с ограждением из трёх обратных кавычек и проверки пути по умолчанию.

```
recheck/verify-recheck.sh: line 60: unexpected EOF while looking for matching ``'
```

10. **Попытки 1 и 2 разделены (§18).** Первичный код и журнал задачи первой попытки `42a1caf8-6f9d-4df1-85b3-f5cf8905b4db` («first cycle on Windows PowerShell 5.1 (part 2)») прочитаны напрямую из `relay_tasks`/`relay_steps`. Команда без `--db` и без `ORCHESTRATOR_DB` в первой попытке **есть**, и её результат — **exit 2**, «База C:\Users\Creative\AppData\Local\arena-orchestrator\orchestrator.db не найдена…», база и каталог по умолчанию после вызова не созданы. Вывод сделан по первичному журналу первой попытки, а не по коду второй; блок с этим выводом в журнале **не обрезан** (обрезаны только три других блока того же шага — перечислены в §18.6). Расхождения с фактическим замечанием аудитора не обнаружено; вердикт по критерию 5 не выносится.
11. **Фактическое расположение файлов и состояние Git (§19).** Отчёт, canonical и журналы лежат в репозитории агента `/home/user/arena-orchestrator`, каталог `research/attempt2/`; на ПК временные каталоги удалены после сохранения доказательств. В репозитории агента **есть изменения и коммит** — один коммит поверх `865723f…` (ветка `arena/52c82fd7-arena-orchestrator`, не отправлена в `origin`, PR не создавался), рабочее дерево чистое. Код продукта, README.md и базы не менялись.
12. **Покрытие критериев и шагов проверено (§20).** Сопоставлены все **десять** критериев карточки и все **девять** шагов первого ручного цикла; исполняемость команд воспроизведения подтверждена сверкой 18/18.

Что сделано по каждому из замечаний аудитора: по критерию 2 — основания G1–G4 воспроизводимы на двух платформах точными командами; по критерию 5 — в попытке 2 проверок по умолчанию нет, отрицательные тесты выполнены только на временной БД, пилотная БД не тронута, а исторический факт первой попытки зафиксирован в §18; по критерию 9 — приведены точные команды, версии, коды выхода и полные журналы, непроверенное помечено явно. **Вердикт по этим критериям в отчёте не выносится — окончательная приёмка остаётся за аудитором.**

## 2. Окружение и версии

| | Linux (песочница) | Windows, ПК владельца `DESKTOP-FHOJ58S` |
|---|---|---|
| ОС | Linux 6.1.158+ x86_64 | Windows 10 Домашняя для одного языка, build 10.0.19045 |
| Оболочка | bash | PowerShell 5.1.19041.6456 (PSEdition Desktop) |
| grep | GNU grep 3.8 | GNU grep 3.12 — `C:\Program Files\Git\usr\bin\grep.exe` |
| Python | 3.11.2 | 3.12.4 — `C:\Users\Creative\AppData\Local\Programs\Python\Python312\python.exe` |
| git | версия не фиксировалась (только `clone`/`checkout`) | 2.56.1.windows.2 |
| pwsh (PS 7) | — | **NOT_FOUND** (PS 7 на ПК не установлен) |
| Базовая копия | `/tmp/ao-base` (основной прогон), `/tmp/ao-base2` (независимый повтор) | `C:\projects\arena-orchestrator-pilot` |

PowerShell 7 на ПК отсутствует (`Get-Command pwsh` → NOT_FOUND), поэтому все Windows-проверки — на PowerShell 5.1; PS 7 проверяется только в CI.

## 3. Корневая репозитория (корень, из которого выполняются команды)

```
git clone https://github.com/Creative36711/arena-orchestrator.git /tmp/ao-base      # exit 0
cd /tmp/ao-base && git checkout --detach 66b70f1c86840b21378b7be02b21c1fdcaa5fa5b  # exit 0
git rev-parse HEAD             # 66b70f1c86840b21378b7be02b21c1fdcaa5fa5b
git rev-parse HEAD:README.md   # 3ec70e58223c48dc62af667dce9dddd4c94b2b6c
git status --short             # пусто
```
Windows: базовая копия уже на месте — `Set-Location 'C:\projects\arena-orchestrator-pilot'`, `git rev-parse HEAD` → `66b70f1c…` (HEAD_EXIT=0), `git rev-parse HEAD:README.md` → `3ec70e58…` (README_BLOB_EXIT=0), `git status --short` → пусто (GIT_STATUS_EXIT=0), README 35718 байт. Совпадение blob-а README на обеих платформах доказывает идентичность файлов, поэтому grep-результаты сопоставимы.

## 4. G1 — `status`: нет примера вызова и нет раздела

| Команда (из корня базовой копии) | Linux grep 3.8 | Windows grep 3.12 | Вывод |
|---|---|---|---|
| `grep -n "arena_orchestrator status" README.md` | exit 1 | G1a_EXIT=1 | пусто |
| `grep -n "arena_orchestrator history" README.md` | exit 1 | G1b_EXIT=1 | пусто |
| `grep -n -i -E "^#+ .*status" README.md` | exit 1 | G1c_EXIT=1 | пусто |
| `grep -c -E "status" README.md` | exit 0 | G1d_EXIT=0 | `11` |

Слово `status` встречается 11 раз (строки 37, 69, 148, 157, 165, 168, 189, 199, 215, 310, 339), полного примера вызова — ноль, заголовка со `status` — ноль. Основание G1 воспроизводится на обеих платформах.

**Важно про кавычки.** Первые две команды обязаны быть в кавычках — ровно так они выполнены на ПК владельца (`& $g -n "arena_orchestrator status" README.md`, строка 54 точного кода шага). Без кавычек `grep` получает три аргумента, второй из которых (`status`) трактуется как имя файла: на Linux получается `grep: status: No such file or directory` и **exit 2** с непустым выводом (7 совпадений по слову `arena_orchestrator`), а не exit 1. Это не разница «шум/тишина», а другой код возврата и другой вывод, поэтому форма с кавычками приведена во всех разделах отчёта.

## 5. G2 — повторное имя файла

| Команда | Exit | Вывод |
|---|---|---|
| `grep -n -E 'не будет перезаписан|никогда не заменяет' README.md` | 0 (Windows G2a_EXIT=0) | строка 345: «- `--out` создаёт файл сразу целиком и никогда не заменяет существующий. Если» |
| `sed -n '39,80p' README.md \| grep -n -E 'не будет перезаписан|никогда не заменяет'` | 1 | пусто (в «Быстром старте» правила нет) |

Разделитель альтернатив в ERE — неэкранированный `|`; шаблон заключён в одинарные кавычки, чтобы `|` не попал под разбор shell. С экранированным `\|` тот же шаблон даёт **exit 1 и пусто** (проверено на Linux): в ERE `\|` означает литеральный вертикальный штрих, а не альтернативу, поэтому форма с `\|` заявленный результат не воспроизводит.

Runtime, Linux, временная БД: повтор `python3 -m arena_orchestrator --db /tmp/ao-a2w/db.sqlite prompt --out /tmp/ao-a2w/prompt-1.txt` → «Отказ: Файл /tmp/ao-a2w/prompt-1.txt уже существует и не будет перезаписан. Укажите другое имя.», EXIT=2, PROMPT_SIZE_STILL=3593 (файл не изменён).
Runtime, Windows: PROMPT_EXIT=2, «Отказ: Файл C:\Users\Creative\AppData\Local\Temp\ao-a2-win\prompt-1.txt уже существует и не будет перезаписан. Укажите другое имя.», PROMPT_SIZE_BEFORE=3650 = PROMPT_SIZE_AFTER=3650. Основание G2 воспроизводимо.

## 6. G3 — требование «ровно один JSON-объект без ограждения из трёх обратных кавычек» в README отсутствует

`grep -n -E 'ровно один JSON|ограждени|без текста вокруг' README.md` → exit 1, пусто (Linux и Windows).
Runtime, Linux: `apply --file` файла с тем же JSON, обёрнутым в ограждение `` ```json … ``` `` → EXIT=2, «Отказ: Некорректный JSON (строка 1, столбец 1): Expecting value. Нужен ровно один JSON-объект, без текста и ограждения `` ``` `` вокруг него.»
Основание G3 воспроизводимо. Оговорка: на Windows в этой попытке отказ с ограждением не воспроизводился (только grep-часть) — помечено непроверенным.

## 7. G4 — prerequisites: раздел отсутствует; DNS отделён

| Команда (из корня базовой копии) | Exit | Вывод |
|---|---|---|
| `grep -n -i -E 'git clone|clone' README.md` | 1 (G4a) | пусто |
| `grep -n -i -E 'python\.org|pip install|venv|virtualenv|winget|choco' README.md` | 1 (G4b) | пусто |
| `grep -n -i -E 'PATH' README.md` | 1 (G4c) | пусто |
| `grep -n -i -E 'Python \(3\.10' README.md` | 0 (G4d) | строка 7: «Программа на Python (3.10+, только стандартная библиотека) хранит состояние» |
| `grep -n -i 'clone|установ|install|python.org|pip|venv|PATH' README.md` (BRE, команда попытки 1) | 1 (G4e) | пусто — в BRE неэкранированный `|` литерал |
| `grep -n -i -E 'clone|установ|install|python.org|pip|venv|PATH' README.md` (тот же шаблон в ERE) | 0 (G4f) | строка 131: «\| `unclear` \| установить не удалось \| то же, что для `code`: неясное не считается безопасным \|» |

**Семантика альтернатив (проверена на GNU grep 3.8).** Разделитель альтернатив в ERE — неэкранированный `|`. В BRE неэкранированный `|` — обычный символ, поэтому команда попытки 1 в BRE даёт exit 1; экранированный `\|` в GNU BRE, наоборот, является альтернативой (расширение GNU) и даёт exit 0 со строкой 131 — этот вариант **не** воспроизводит заявленный результат и в отчёте не используется. В ERE экранированный `\|` — литеральный штрих, exit 1 и пусто. Точный код шага на ПК владельца (строки 45–52) совпадает с таблицей: `& $g -n -i "clone|установ|install|python.org|pip|venv|PATH" README.md` (BRE, exit 1) и `& $g -n -i -E "clone|установ|install|python.org|pip|venv|PATH" README.md` (ERE, exit 0, строка 131).

Windows (grep 3.12) — те же коды и те же строки: G4a=1, G4b=1, G4c=1, G4d=0 (строка 7), G4e=1, G4f=0 (строка 131). В README нет ни `git clone`, ни указаний по установке Python/venv, ни `PATH`; требования к Python — только строка 7; «установить» встречается один раз в таблице (строка 131) и к prerequisites отношения не имеет. Основание G4 воспроизводимо; DNS-сбой клонирования как основание не используется (§1.2).

## 8. G5 — не подтверждён

**Статус: G5 не подтверждён.** Ни как подтверждённый пробел README, ни как доказанное отсутствие пробела.

Основание спорно, и обе стороны зафиксированы:

* README «Файл базы» уже обещает «Новую базу создаёт только `init`. Остальные команды при неверном пути отказывают и ничего не создают» — то есть поведение программы описано, а сам отчёт попытки 1 называл это подтверждением, а не дефектом.
* С другой стороны, единственный способ показать «отказ при неверном пути» на практике — это проба по пути по умолчанию. В первой попытке такая проба была выполнена и нарушила критерий 5 (§18.3). Во второй попытке она **не выполнялась**: все вызовы идут с явным `--db`, отрицательные тесты — только с явно несуществующим временным `--db` (§10), а `DEFAULT_DB_EXISTS=False` / `DEFAULT_DIR_EXISTS=False` зафиксированы в авторитетных журналах (выгрузки 23, 26, 27, 28).

Поэтому G5 **не подтверждён**: доказательной базы, достаточной чтобы назвать его пробелом, нет; оснований объявить его закрытым тоже нет — окончательное решение остаётся за аудитором.

Предложений по исправлению для G5 в этом отчёте нет: G5 не подтверждён, а критерий 10 запрещает предрешать правки. Наблюдение владельцу, оставленное вне объёма подтверждённых пробелов, — в §22.

## 9. Полный цикл CLI на временной БД (только фиктивные данные)

Linux (`--db /tmp/ao-a2w/db.sqlite`), все шаги exit 0:
`init` → `created: true`; `project-create --id proj-example-a2 --name Фиктивный-пример-A2 --repo https://example.invalid/fictional-widget-a2`; `project-select proj-example-a2`; `new-mission --project proj-example-a2 --goal Добавить фиктивный виджет A2 --base-sha 0123456789abcdef0123456789abcdef01234567` → `mission_id 53c065e6917843568384ce7ae709805f`, `stage mission_proposal`, `step_id step-1-009d5697e1b940de`; `prompt --out /tmp/ao-a2w/prompt-1.txt` → 3593 байт, SHA-256 `04c2fa5c7ab5721b6603d4e62b881c83337088eaa34baeaed7a296136fd91207`; `apply --file answer-1.json` → `applied: true`, `duplicate: false`, `status active`, `stage awaiting_executor`, `step_id step-2-3708429e8d3e44eb`, `security_issues []`; `status` → проект, миссия, карточка, `current_card` (attempt «1 из 3», clarifications «0 из 3»), `next_action`; `history --limit 3` → события `project_created`, `mission_started`, `mission_proposal_applied` (`mission_proposal` → `awaiting_executor`); повторный `init` → `created: false`.

Windows (PowerShell 5.1, `--db C:\Users\Creative\AppData\Local\Temp\ao-a2-win\db.sqlite`), все шаги exit 0:
`init` → `created: true`; `project-create` (те же фиктивные id/имя/repo); `project-select` → `created_at 2026-12-24T15:57:08.070339+00:00`; `new-mission` → `mission_id 8981681bb16d4be2becf045bb3340c79`, `step_id step-1-6e73ab17ac2643c0`; `prompt --out …\prompt-1.txt` → 3650 байт, SHA-256 `AAFD61BC833517E994E766ABFF5AEB95020D5DA22DFF104220C072B07DBA760C`; `apply --file …\answer-1.json` → `applied: true`, `duplicate: false`, `message «Ответ принят на шаге step-1-6e73ab17ac2643c0.»`, `status active`, `stage awaiting_executor`, `step_id step-2-362b2f6a400f4c42`, `opened/closed_security_issues []`; `status` → полный JSON состояния; `history --limit 3` → те же три события.

Идентификаторы в ответах взяты из шаблона самого промпта, а не выдуманы.

**Независимый повтор на Linux.** Полный цикл прогнан заново на новой временной БД `/tmp/ao-a2w2/db.sqlite` (журнал `recheck/verify-recheck-fixed.log`, завершён полностью, exit 0): `mission_id f8990e82c2204c88a95d34a189b45869`, `step-1-43fe31dee0504fd3` → после `apply` `step-2-354d4001a6ce47e5`, `applied: true`, `duplicate: false`, `security_issues []`; промпт 3593 байта, SHA-256 `542e6f80e1fefec069cdb76bfba73896af6bf65dcbc591ea08f3d20181bb5348`; `status` и `history --limit 3` — exit 0; повторный `prompt --out` в тот же файл — exit 2, `PROMPT_SIZE_STILL=3593`; отказ с ограждением из трёх обратных кавычек — exit 2; `init` в новом каталоге — `created: true`, повторно — `created: false`; `DEFAULT_DB_EXISTS=false`, `DEFAULT_DIR_EXISTS=false`, `ORCHESTRATOR_DB_SET=<unset>`; базовая копия `/tmp/ao-base2` на коммите `66b70f1c…`, `git status` пуст до и после.

## 10. Отрицательные тесты — только с явно несуществующим временным `--db`

Linux (`--db /tmp/ao-a2w/does-not-exist/db.sqlite`): `status` → «Отказ: База /tmp/ao-a2w/does-not-exist/db.sqlite не найдена. Проверьте --db или создайте новую базу командой init.», EXIT=2, FILE_EXISTS=false, DIR_EXISTS=false; `project-list` → тот же отказ, EXIT=2, FILE_EXISTS_AFTER=false.
Windows (`--db C:\Users\Creative\AppData\Local\Temp\ao-a2-win\does-not-exist\db.sqlite`): STATUS_EXIT=2, PROJECT_LIST_EXIT=2, MISSING_FILE_EXISTS=False, MISSING_DIR_EXISTS=False, MISSING_FILE_EXISTS_AFTER=False, MISSING_DIR_EXISTS_AFTER=False; текст отказа: «Отказ: База C:\Users\Creative\AppData\Local\Temp\ao-a2-win\does-not-exist\db.sqlite не найдена. Проверьте --db или создайте новую базу командой init.»
Ни файл, ни каталог не созданы ни разу. Отказ с ограждением из трёх обратных кавычек — exit 2 (§6).

**Случай `apply` без поля `cards` изолирован.** В предыдущих прогонах тот же отчёт уходил по более ранней причине («Ответ устарел и не применён: шаг … уже закрыт другим ответом»), поэтому проверка схемы не достигалась. Отдельно подготовлена свежая миссия (`mission_id 34092491d7474029a013aed7786de802`, `step_id step-1-c7c2272b19454921` — шаг ещё не закрыт) на новой временной БД `/tmp/ao-a2w3/db.sqlite`:

| Ответ | Exit | Текст отказа / результат |
|---|---|---|
| без поля `cards` | 2 | «Отказ: mission_proposal: отсутствуют обязательные поля: cards» |
| `"cards": []` | 2 | «Отказ: cards: ожидается хотя бы одна карточка» |
| корректный `cards` (контроль, тот же шаг) | 0 | `applied: true`, `duplicate: false`, `stage awaiting_executor`, `step_id step-2-3b6fe0055b224e92` |

Контрольный прогон с тем же идентификатором шага подтверждает, что отказ вызван именно содержимым ответа, а не состоянием шага.

## 11. Полные Windows-журналы (адреса и контрольные суммы)

Журналы лежат в выгрузках `relay_uploads` (тело = base64 файла). Все контрольные суммы ниже посчитаны **на сервере** прямо из `body`:

```sql
select id, name, length(decode(body,'base64')) as bytes,
       md5(decode(body,'base64')) as md5,
       encode(sha256(decode(body,'base64')),'hex') as sha256
from relay_uploads where id between 18 and 28 order by id;
```

| Выгрузка | Файл | Байт | md5 (сервер) | SHA-256 (сервер) | Содержимое |
|---|---|---|---|---|---|
| id 18 | `c-cycle.txt` | 2021 | `7ea15a17d0307b13165d9085948228de` | `16d1ddeb8321ebcf93f89063663f2678ec1bb13392b58e9672362fe87025a46b` | init / project-create / project-select / new-mission / prompt --out на ПК, все exit 0; промпт 3650 байт |
| id 19 | `e-apply.txt` | 4237 | `05f72ca59d81005e5b25c2836dc808e8` | `b274159198a9497b7924feed1175dac1d983e76274003d4de96549e4c68da049` | apply → `applied: true`, `duplicate: false`, EXIT=0; status → EXIT=0; history --limit 3 → EXIT=0 |
| id 20 | `f-refusals.txt` | 1398 | `375e47fa6af559e0a23ee50ecf18306a` | `5728aa9e6221e9c52b3bc2bef199499a08bb5b6783b9f495190f1304f47eff8c` | отказы на несуществующем `--db` (status, project-list → exit 2) и повторный `prompt --out` → exit 2, `PROMPT_SIZE_STILL=3650`. **Используется как доказательство** (§10, §12) |
| id 21 | `g-integrity.txt` | 345 | `2cfac2aa2050f44779401fc8d4c439f1` | `4ca3ac1bf6e89c39ef45ea75d91dbf7adb2c1b5afc1b4ffe30e8f7c9cc4062ae` | целостность после первой сборки: PILOT_DB_SHA256_AFTER=B9C36FDE…, HEAD=66b70f1c…, GIT_STATUS=[] |
| id 22 | `win-prompt-1.txt` | 3650 | `33b6c883fdf0ba01aec994e22c94befb` | `aafd61bc833517e994e766abff5aeb95020d5da22dff104220c072b07dba760c` | промпт, сохранённый на ПК (3650 байт); его SHA-256 совпадает с телом выгрузки |
| id 23 | `a-env.txt` | 768 | `9c0d7458e856ee18265b44e91121397b` | `aa91d053a9c0de8b00310848c75153864f834a167c902bd77ce96aded994dbde` | окружение: Windows 10 build 19045, PS 5.1.19041.6456, Python 3.12.4, git 2.56.1.windows.2, GNU grep 3.12, `PWSH=NOT_FOUND`, `DEFAULT_DB_EXISTS=False`, `DEFAULT_DIR_EXISTS=False`, `PILOT_DB_SHA256_BEFORE=B9C36FDE…`, `PILOT_DB_SIZE_BEFORE=139264` |
| id 24 | `b-g4.txt` | 1694 | `aef443850ab61c7d0556197dcf4742ad` | `0325e837fe4c0db1e93781aa8eb3f0cd72e33383036f6bf2abd67eda71337539` | G4/G1/G2/G3 на ПК: те же коды и строки, что в §4–§7 |
| id 25 | `h-pilot.txt` | 3642 | `74d27672a5cacb0a8204f4e31c837ff4` | `1f8cfa46c4edaa1ed05ab9477ee1ca5d421af9ad0ce352d94047742e0c4ceb50` | замер mtime пилотной БД: 2026-12-24T15:22:24Z |
| id 26 | `i-refusals.txt` | 595 | `ad914c65e7787ac98c70fa1a6e2bf15c` | `05e703abdce6d17679b54481f797b8dfd1e5d078ebc57b9e84d8ed7b5430d18c` | три текста отказа подряд (status, project-list, prompt) — подтверждает те же exit 2 |
| id 27 | `j-final.txt` | 4901 | `31862f2b2bca2e327dfde559058a8bfc` | `126051ce8bae5a0697506413196f81031e885392828122b01303bff16b905329` | 4445 симв.: PWD/HEAD/HEAD_EXIT/README_BLOB/GIT_STATUS/README_SIZE=35718, блоки STATUS/PROJECT_LIST/PROMPT с текстами отказов и кодами 2, PROMPT_SIZE_BEFORE=3650=AFTER, STATUS_TEMP_DB (exit 0), HISTORY_TEMP_DB (exit 0), DEFAULT_DB_EXISTS=False, DEFAULT_DIR_EXISTS=False, PILOT_DB_SHA256=B9C36FDE…, PILOT_DB_SIZE=139264, PILOT_DB_MTIME_UTC=2026-12-24T15:22:24Z |
| id 28 | `k-cleanup.txt` | 505 | `cbfdbf50b4c5b7716fec03f3e233ec80` | `60d3e5ec712dc99d0cc8b23680db4527ff2fdea1cef9956ce7cac29b793165f4` | CLEANUP_UTC=2026-12-24T16:13:24Z, WIN_DIR_EXISTS_BEFORE=True → AFTER=False, LOGS_DIR_EXISTS_BEFORE=True → AFTER=False, HEAD=66b70f1c…, GIT_STATUS=[], DEFAULT_DB_EXISTS=False, DEFAULT_DIR_EXISTS=False, PILOT_DB_SHA256=B9C36FDE…, PILOT_DB_SIZE=139264, PILOT_DB_MTIME_UTC=2026-12-24T15:22:24Z |

**Расхождения локальных копий — сверено побайтово.** Авторитетные версии
всех одиннадцати журналов восстановлены из тел выгрузок и лежат в
`server-auth/`; их md5 и SHA-256 совпадают с серверными **до байта**. Локальные
копии в `win-logs/` авторитетом не являются:

| Файл | Отношение к серверному телу |
|---|---|
| `j-final.txt` (27), `i-refusals.txt` (26) | совпадают побайтово |
| `c-cycle.txt` (18), `g-integrity.txt` (21), `a-env.txt` (23) | совпадают побайтово после добавления UTF-8 BOM (3 байта) — содержание идентично |
| `b-g4.txt` (24) | расходится содержательно: 1691 против 1694 байт, в `G1_COMMAND_3` вместо `G1_COMMAND_7` |
| `f-refusals.txt` (20) | расходится содержательно: 1644 против 1398 байт, содержит нечитаемый мусор вместо текстов отказов |

Именно из-за локальной копии `f-refusals.txt` в промежуточной версии отчёта
утверждение «ни одной команды без `--db`» считалось неподтверждённым: в локальном
файле заголовок гласил «status без --db». Авторитетная версия (выгрузка 20)
показывает, что заголовок гласит «status **на несуществующем `--db`**», и все
три команды в нём содержат явный `--db`. Во всех цитируемых утверждениях отчёта
использованы серверные байты, а не локальные копии.

Сверка выполнена скриптом `verify-auth.py` (журнал `verify-auth.log`): для
каждой локальной копии проверяется побайтовое совпадение, совпадение после
снятия/добавления BOM и нормализации CRLF→LF, а при расхождении выводится
построчный diff.

## 12. Целостность

- **Путь по умолчанию.** Windows: `DEFAULT_DB_EXISTS=False`, `DEFAULT_DIR_EXISTS=False` (только `Test-Path`, программа не запускалась). Linux: `DEFAULT_DB_EXISTS=false`, `DEFAULT_DIR_EXISTS=false`, `ORCHESTRATOR_DB_SET=<unset>`. Ни одной команды без `--db` ни на одной платформе; `ORCHESTRATOR_DB` не задавался; каталог `%LOCALAPPDATA%\arena-orchestrator` и `orchestrator.db` не создавались.
  Это проверено по **точному коду шагов** (`relay_tasks.steps[].code`), а не только по журналам: все вызовы `python -m arena_orchestrator` в задачах попытки 2 на ПК владельца передают `--db` явно — `AOP 'status' @('--db',$db,'status')`, `AOP 'status на несуществующем --db' @('--db',$miss,'status')`, `python -m arena_orchestrator --db $missing status`, `python -m arena_orchestrator --db $p status` и т. д. Вызовов без `--db` в коде нет ни одного. Авторитетный журнал отказов (upload 20) это согласует: все три команды в нём содержат явный `--db`.
- **Пилотная БД не тронута.** `C:\projects\arena-orchestrator-pilot-data\orchestrator.db`: SHA-256 `B9C36FDEEFC40C186F6CF910F8DE1BCB8DD7258CDA7FF9230BDD1C23C3342A9D`, 139264 байта, mtime `2026-12-24T15:22:24Z` — одинаково до и после (a-env/h-pilot/j-final/k-cleanup). Изменение размера (131072 → 139264) относится к задаче `a6009a31-9bca-4e1f-a150-a38e59d4865d` (применение результата аудитора, mtime 15:22:24Z), то есть **до** первого dispatch попытки 2 (15:54:31Z); попытка 2 файл не меняла.
- **Базовые копии.** Linux `/tmp/ao-base` и Windows `C:\projects\arena-orchestrator-pilot`: HEAD `66b70f1c…`, `git status` пуст — до и после.
- **Репозиторий агента.** `/home/user/arena-orchestrator`: ветка `arena/52c82fd7-arena-orchestrator`, `git status --short` пуст; код продукта, README.md в корне, пилотная БД и существующие базы не изменялись, `files_changed` пуст. HEAD на момент начала работы над этим отчётом — `865723f7f92e38f78b3a6684c291044dbb346991`; после фиксации артефактов попытки 2 — один коммит поверх него. Полная картина (что добавлено, что отправлено, есть ли PR, и как это соотносится с `files_changed = []`) — §19.

## 13. Уборка временных каталогов (результаты сохранены)

Windows: `C:\Users\Creative\AppData\Local\Temp\ao-a2-win` и `…\ao-a2-logs` удалены (EXISTS_BEFORE=True → AFTER=False), временный файл отчёта об уборке тоже удалён (третий шаг задачи `b091008c-5697-4e20-911a-635ce78efec2`, `ok`).
Linux: временные БД и промежуточные каталоги (`/tmp/ao-a2w`, `/tmp/ao-a2w2`, `/tmp/ao-a2w3`) и базовые копии (`/tmp/ao-base`, `/tmp/ao-base2`) удалены после сбора результатов; рабочая копия README, на которой выполняются все grep-сверки, сохранена как `recheck/README.md` (blob `3ec70e58223c48dc62af667dce9dddd4c94b2b6c`, SHA-256 `4b8a542563d5fcfbf272f4ffa86c2d8020a5f4bc009faf625f654ee737f231df`, 35 308 байт, 410 строк). Журналы сохранены в `relay_uploads` (id 18–28) и в этом каталоге: `verify-a2.sh` + `verify-a2.log` (основной Linux-прогон), `recheck/verify-recheck-fixed.sh` + `recheck/verify-recheck-fixed.log` (независимый повтор, завершён полностью), `recheck/cards-check.sh` + `recheck/cards-check.log` (изоляция `cards`), `recheck/grep-recheck.sh` + `recheck/grep-recheck.log` (перепроверка grep-команд), `recheck/final-report-check.sh` + `recheck/final-report-check.log` (сверка всех команд отчёта, 18/18), `server-auth/` (authoritative-версии всех одиннадцати журналов, сверенные с сервером по md5 и SHA-256 до байта), `win-logs/` (локальные декодированные копии — не авторитет, см. §11), `verify-auth.py` + `verify-auth.log` (побайтовая сверка копий с серверными хешами). Полный комплект этих артефактов, отчёт и canonical JSON сохранены в репозитории в каталоге `research/attempt2/` — это их долговременное место хранения.

## 14. Точные команды для независимого аудитора (исправленный раздел 11)

### A. Linux (песочница)
Все команды — из корня базовой копии репозитория, где лежит `README.md`.
```bash
git clone https://github.com/Creative36711/arena-orchestrator.git /tmp/ao-base      # ожидается exit 0
cd /tmp/ao-base && git checkout --detach 66b70f1c86840b21378b7be02b21c1fdcaa5fa5b  # ожидается exit 0
git rev-parse HEAD              # 66b70f1c86840b21378b7be02b21c1fdcaa5fa5b
git rev-parse HEAD:README.md    # 3ec70e58223c48dc62af667dce9dddd4c94b2b6c
git status --short              # пусто
grep -n "arena_orchestrator status" README.md     # exit 1, вывод пуст
grep -n "arena_orchestrator history" README.md    # exit 1, вывод пуст
grep -n -i -E "^#+ .*status" README.md             # exit 1, вывод пуст
grep -c -E "status" README.md                     # exit 0, 11
grep -n -E 'не будет перезаписан|никогда не заменяет' README.md                     # exit 0, строка 345
sed -n '39,80p' README.md | grep -n -E 'не будет перезаписан|никогда не заменяет'   # exit 1, пусто
grep -n -E 'ровно один JSON|ограждени|без текста вокруг' README.md                 # exit 1, вывод пуст
grep -n -i -E 'git clone|clone' README.md                                          # exit 1, пусто
grep -n -i -E 'python\.org|pip install|venv|virtualenv|winget|choco' README.md      # exit 1, пусто
grep -n -i -E 'PATH' README.md                                                     # exit 1, пусто
grep -n -i -E 'Python \(3\.10' README.md                                           # exit 0, строка 7
grep -n -i 'clone|установ|install|python.org|pip|venv|PATH' README.md              # exit 1, пусто (BRE)
grep -n -i -E 'clone|установ|install|python.org|pip|venv|PATH' README.md            # exit 0, строка 131
mkdir -p /tmp/ao-a2w
python3 -m arena_orchestrator --db /tmp/ao-a2w/db.sqlite init                                     # exit 0, created=true
python3 -m arena_orchestrator --db /tmp/ao-a2w/db.sqlite project-create --id proj-example-a2 --name "Фиктивный-пример-A2" --repo "https://example.invalid/fictional-widget-a2"   # exit 0
python3 -m arena_orchestrator --db /tmp/ao-a2w/db.sqlite project-select proj-example-a2            # exit 0
python3 -m arena_orchestrator --db /tmp/ao-a2w/db.sqlite new-mission --project proj-example-a2 --goal "Добавить фиктивный виджет A2" --base-sha 0123456789abcdef0123456789abcdef01234567   # exit 0
python3 -m arena_orchestrator --db /tmp/ao-a2w/db.sqlite prompt --out /tmp/ao-a2w/prompt-1.txt      # exit 0, файл 3593 байт
# ответ собрать по шаблону из prompt-1.txt и сохранить как /tmp/ao-a2w/answer-1.json (UTF-8)
python3 -m arena_orchestrator --db /tmp/ao-a2w/db.sqlite apply --file /tmp/ao-a2w/answer-1.json      # exit 0, applied=true
python3 -m arena_orchestrator --db /tmp/ao-a2w/db.sqlite status                                    # exit 0
python3 -m arena_orchestrator --db /tmp/ao-a2w/db.sqlite history --limit 3                         # exit 0
python3 -m arena_orchestrator --db /tmp/ao-a2w/does-not-exist/db.sqlite status      # exit 2, файл/каталог не созданы
python3 -m arena_orchestrator --db /tmp/ao-a2w/does-not-exist/db.sqlite project-list # exit 2
python3 -m arena_orchestrator --db /tmp/ao-a2w/db.sqlite prompt --out /tmp/ao-a2w/prompt-1.txt  # exit 2, размер файла не меняется
printf '```json\n%s\n```\n' "$(cat /tmp/ao-a2w/answer-1.json)" > /tmp/ao-a2w/answer-fenced.json
python3 -m arena_orchestrator --db /tmp/ao-a2w/db.sqlite apply --file /tmp/ao-a2w/answer-fenced.json  # exit 2
```

Ответ собирается из шаблона самого промпта — идентификаторы не выдумываются:
```bash
python3 - /tmp/ao-a2w/prompt-1.txt /tmp/ao-a2w/answer-1.json <<'PYEOF'
import json, sys
text = open(sys.argv[1], encoding="utf-8-sig").read()
tmpl = json.loads(text[text.index("{"):text.rindex("}") + 1])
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
print("ANSWER_WRITTEN", sys.argv[2])
PYEOF
```

Изоляция ответа без поля `cards` — на **свежем** шаге (иначе срабатывает более ранняя проверка устаревшего ответа):
```bash
python3 - /tmp/ao-a2w/prompt-1.txt /tmp/ao-a2w/answer-missing.json <<'PYEOF'
import json, sys
text = open(sys.argv[1], encoding="utf-8-sig").read()
tmpl = json.loads(text[text.index("{"):text.rindex("}") + 1])
answer = {"type": "mission_proposal", "project_id": tmpl["project_id"],
          "mission_id": tmpl["mission_id"], "step_id": tmpl["step_id"],
          "goal": "Добавить фиктивный виджет A2"}
json.dump(answer, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PYEOF
python3 -m arena_orchestrator --db /tmp/ao-a2w/db.sqlite apply --file /tmp/ao-a2w/answer-missing.json  # exit 2: «Отказ: mission_proposal: отсутствуют обязательные поля: cards»
```

Контрольный прогон целиком: `verify-a2.sh` (журнал `verify-a2.log`) и независимый повтор `recheck/verify-recheck-fixed.sh` (журнал `recheck/verify-recheck-fixed.log`, завершён полностью, exit 0), изоляция `cards` — `recheck/cards-check.sh` (журнал `recheck/cards-check.log`), сверка **каждой** команды этого раздела с ожидаемым кодом — `recheck/final-report-check.sh` (журнал `recheck/final-report-check.log`, 18/18 OK, exit 0), побайтовая сверка журналов — `verify-auth.py` (журнал `verify-auth.log`). Все скрипты и журналы лежат рядом с этим отчётом.

### B. Windows (ПК владельца, PowerShell 5.1)
```powershell
Set-Location 'C:\projects\arena-orchestrator-pilot'
git rev-parse HEAD              # 66b70f1c86840b21378b7be02b21c1fdcaa5fa5b
git rev-parse HEAD:README.md    # 3ec70e58223c48dc62af667dce9dddd4c94b2b6c
git status --short              # пусто
$g = 'C:\Program Files\Git\usr\bin\grep.exe'
& $g -n "arena_orchestrator status" README.md ; $LASTEXITCODE                               # 1, пусто
& $g -n "arena_orchestrator history" README.md ; $LASTEXITCODE                              # 1, пусто
& $g -n -i -E '^#+ .*status' README.md ; $LASTEXITCODE                                        # 1, пусто
& $g -c -E 'status' README.md ; $LASTEXITCODE                                                  # 0, 11
& $g -n -E 'не будет перезаписан|никогда не заменяет' README.md ; $LASTEXITCODE              # 0, строка 345
& $g -n -E 'ровно один JSON|ограждени|без текста вокруг' README.md ; $LASTEXITCODE            # 1, пусто
& $g -n -i -E 'git clone|clone' README.md ; $LASTEXITCODE                                     # 1, пусто
& $g -n -i -E 'python\.org|pip install|venv|virtualenv|winget|choco' README.md ; $LASTEXITCODE # 1, пусто
& $g -n -i -E 'PATH' README.md ; $LASTEXITCODE                                                # 1, пусто
& $g -n -i -E 'Python \(3\.10' README.md ; $LASTEXITCODE                                      # 0, строка 7
& $g -n -i 'clone|установ|install|python.org|pip|venv|PATH' README.md ; $LASTEXITCODE          # 1, пусто (BRE)
& $g -n -i -E 'clone|установ|install|python.org|pip|venv|PATH' README.md ; $LASTEXITCODE      # 0, строка 131
$tmp = Join-Path $env:LOCALAPPDATA 'Temp\ao-a2-win'
python -m arena_orchestrator --db "$tmp\db.sqlite" init                       # exit 0, created=true
python -m arena_orchestrator --db "$tmp\db.sqlite" project-create --id proj-example-a2 --name "Фиктивный-пример-A2" --repo "https://example.invalid/fictional-widget-a2"  # exit 0
python -m arena_orchestrator --db "$tmp\db.sqlite" project-select proj-example-a2   # exit 0
python -m arena_orchestrator --db "$tmp\db.sqlite" new-mission --project proj-example-a2 --goal "Добавить фиктивный виджет A2" --base-sha 0123456789abcdef0123456789abcdef01234567  # exit 0
python -m arena_orchestrator --db "$tmp\db.sqlite" prompt --out "$tmp\prompt-1.txt"   # exit 0, файл 3650 байт
# ответ собрать по шаблону из prompt-1.txt: Set-Content -Encoding UTF8 "$tmp\answer-1.json"
python -m arena_orchestrator --db "$tmp\db.sqlite" apply --file "$tmp\answer-1.json"   # exit 0, applied=true
python -m arena_orchestrator --db "$tmp\db.sqlite" status                              # exit 0
python -m arena_orchestrator --db "$tmp\db.sqlite" history --limit 3                   # exit 0
python -m arena_orchestrator --db "$tmp\does-not-exist\db.sqlite" status        # exit 2
python -m arena_orchestrator --db "$tmp\does-not-exist\db.sqlite" project-list  # exit 2
python -m arena_orchestrator --db "$tmp\db.sqlite" prompt --out "$tmp\prompt-1.txt"  # exit 2, размер не меняется
Test-Path (Join-Path $env:LOCALAPPDATA 'arena-orchestrator\orchestrator.db')   # False
Test-Path (Join-Path $env:LOCALAPPDATA 'arena-orchestrator')                   # False
Get-FileHash 'C:\projects\arena-orchestrator-pilot-data\orchestrator.db' -Algorithm SHA256
# B9C36FDEEFC40C186F6CF910F8DE1BCB8DD7258CDA7FF9230BDD1C23C3342A9D, длина 139264
```

### C. Проверка журналов (Supabase, проект `personal`, project_ref `ubqutgduaoggrojjgrgp`)
```sql
-- контрольные суммы всех журналов (считаются на сервере)
select id, name, length(decode(body,'base64')) as bytes,
       md5(decode(body,'base64')) as md5,
       encode(sha256(decode(body,'base64')),'hex') as sha256
from relay_uploads where id between 18 and 28 order by id;

-- точный код шага (основание для утверждения «ни одной команды без --db»)
select t.title, s->>'code' as code
from relay_tasks t, jsonb_array_elements(t.steps) s
where t.created_at > '2026-12-24 15:36:00+00'
  and (s->>'code') ilike '%arena_orchestrator%'
order by t.created_at;

-- пошаговая расшифровка кода шага по строкам
select t.title, l.ln, l.txt
from relay_tasks t, jsonb_array_elements(t.steps) s,
     lateral unnest(string_to_array(s->>'code', E'\n')) with ordinality as l(txt,ln)
where t.title = 'ao-a2 win fixAB' order by l.ln;

-- строки журнала с проверкой по md5 построчно
with t as (select convert_from(decode(body,'base64'),'UTF8') as txt from relay_uploads where id=24),
     l as (select s.l, s.n from t, unnest(string_to_array(t.txt, chr(10))) with ordinality as s(l,n))
select n, md5(convert_to(l,'UTF8')) as line_md5, length(l) as len from l order by n;

-- журнал шагов Windows
select id, task_id, status, action, output from relay_steps
where task_id::text in ('3b7f1407-e25f-46ee-ae25-859b38d3478f','dd461c55-bef7-4083-a7f6-3fbbcb30d258','33c72fc7-fb32-43c8-8d82-77b1b28153b5')
order by id;
```
Задачи попытки 2 на ПК владельца (все `ok`): `c4ee0864-a0ef-44c0-bfd3-8b92fa8136c9`, `3080af5e-457c-4c8f-80d0-bcab6e0d23f9`, `5e2233ba-27d6-4a7b-b6ba-2044126858b7`, `3b7f1407-e25f-46ee-ae25-859b38d3478f`, `21b14fd3-9ed0-4c2b-9fd3-0af15ebc4912`, `f16ff1fb-cf79-4b1e-849b-659eaead1564`, `29969aa4-2c51-4c45-8ae0-9595d9af3060`, `b091008c-5697-4e20-911a-635ce78efec2`. Промежуточные сборки журналов завершились `error` — и причины теперь установлены точно, а не предположительно: `0afa0145…` — `Join-Path` с `ChildPath` из нескольких сегментов (ошибка привязки параметров PowerShell, шаг не отработал); `598fbf65…` — `[native exit code: 1]` (ожидаемый exit 1 grep-а, но задача помечена `error`); `dd461c55…` — `[native exit code: 2]` (ожидаемый exit 2 программы при отказе по несуществующему `--db`), при этом шаги `675` (`e-apply.txt`) и `677` (`g-integrity.txt`) — `ok`; `33c72fc7…` — два `pull` (`a-env.txt`, `b-g4.txt`) не нашли файлы, потому что эти журналы ещё не были созданы; остальные пять `pull` (`c-cycle`, `e-apply`, `f-refusals`, `g-integrity`, `win-prompt-1`) — `ok`, и именно по ним получены выгрузки id 18–22. Никакая из этих ошибок не является дефектом README.

## 15. Что не проверялось (явно)

- `tests/powershell_scenario.ps1` в попытке 2 **не запускался** (в попытке 1 — exit 0).
- Отказ на ответе с ограждением из трёх обратных кавычек на Windows в попытке 2 не воспроизводился (только grep-часть G3). На Linux отказ воспроизведён (exit 2, §6).
- PowerShell 7 на ПК не установлен (`pwsh` → NOT_FOUND) — PS 7 проверяется только в CI.
- Версия git в Linux-песочнице отдельно не фиксировалась (использованы только `clone`/`checkout`).
- `migrate`, `pause`/`resume`, `stop`, `issue-type`, `issue-explain` лично не прогонялись; для всех шестнадцати команд `… --help` проверено, что они завершаются с exit 0 (проверено на базовом коммите в Linux).
- Поведение в интерактивной консоли Windows не воспроизводилось: мост запускает шаги в дочернем PowerShell, а не в консоли владельца; на коды вывода это не влияет, но на вид сообщений (кодировка консоли) может.
- Идентификаторы Windows-миссии и Linux-миссии в разных прогонах различаются (соответственно `8981681bb16d4be2becf045bb3340c79` и `53c065e6917843568384ce7ae709805f` / `f8990e82c2204c88a95d34a189b45869`) — это разные временные базы, а не расхождение в выводе программы.
- Локальные копии журналов в `win-logs/` не авторитетны (см. §11); авторитетные байты — из `relay_uploads`.

## 16. Ограничения отчёта

- Все проверки — на временных базах и фиктивных данных; пилотная БД, репозиторий агента и существующие базы не изменялись.
- `python -m arena_orchestrator` требует, чтобы текущий каталог был корнем репозитория (или был задан `PYTHONPATH` на конкретный checkout) — это и есть исправление placeholder из раздела 11 попытки 1.
- `Set-Clipboard`/`Get-Clipboard` не вызывались; сессия Auditor не создавалась; PR не создавались и не отправлялись.
- Журналы лежат в выгрузках `relay_uploads` (id 18–28) и в каталоге `research/attempt2/`; временные каталоги на ПК и в песочнице удалены после сбора результатов.

## 17. Финальная сверка: каждая команда отчёта — с ожидаемым кодом

Скрипт `recheck/final-report-check.sh` прогоняет на базовой копии README **все** команды, процитированные в §4–§7, и сверяет их код вывода с указанным в отчёте. Журнал: `recheck/final-report-check.log` — **18/18 OK, exit 0**.

| # | Команда | Ожидаемо | Факт | Итог |
|---|---|---|---|---|
| 1 | `grep -n "arena_orchestrator status" README.md` | 1 | 1 | OK |
| 2 | `grep -n "arena_orchestrator history" README.md` | 1 | 1 | OK |
| 3 | `grep -n -i -E "^#+ .*status" README.md` | 1 | 1 | OK |
| 4 | `grep -c -E "status" README.md` | 0, `11` | 0, `11` | OK |
| 5 | `grep -n -E 'не будет перезаписан\|никогда не заменяет' README.md` | 0, строка 345 | 0, строка 345 | OK |
| 6 | `sed -n '39,80p' README.md \| grep -n -E 'не будет перезаписан\|никогда не заменяет'` | 1 | 1 | OK |
| 7 | `grep -n -E 'ровно один JSON\|ограждени\|без текста вокруг' README.md` | 1 | 1 | OK |
| 8 | `grep -n -i -E 'git clone\|clone' README.md` | 1 | 1 | OK |
| 9 | `grep -n -i -E 'python\.org\|pip install\|venv\|virtualenv\|winget\|choco' README.md` | 1 | 1 | OK |
| 10 | `grep -n -i -E 'PATH' README.md` | 1 | 1 | OK |
| 11 | `grep -n -i -E 'Python \(3\.10' README.md` | 0, строка 7 | 0, строка 7 | OK |
| 12 | `grep -n -i 'clone\|установ\|install\|python.org\|pip\|venv\|PATH' README.md` (BRE) | 1 | 1 | OK |
| 13 | `grep -n -i -E 'clone\|установ\|install\|python.org\|pip\|venv\|PATH' README.md` (ERE) | 0, строка 131 | 0, строка 131 | OK |
| 14 | BRE с экранированным `\|` (GNU-альтернатива) | 0 | 0 | OK (контроль: не воспроизводит заявленный результат попытки 1) |
| 15 | ERE с экранированным `\|` (литерал) | 1 | 1 | OK (контроль) |
| 16 | G3 с экранированным `\|` (ERE, литерал) | 1 | 1 | OK (контроль) |
| 17 | `grep -n arena_orchestrator status README.md` (без кавычек) | 2 | 2 | OK (контроль: `grep: status: No such file or directory`, 7 строк в stdout) |
| 18 | G2 с экранированным `\|` (ERE, литерал) | 1 | 1 | OK (контроль) |

В таблице строк 5–9, 12–13 и 16, 18 `\|` — экранирование вертикального штриха **для Markdown-таблицы**; в самой команде внутри одинарных кавычек разделитель альтернатив неэкранированный (`|`), как показано в §4–§7. Скрипт выполняет именно форму с неэкранированным `|`.

Итоговая таблица подтверждённых пробелов README:

| Критерий | Статус | Основание |
|---|---|---|
| G1 | **пробел подтверждён** (низкая тяжесть) | §4: нет полного примера `status`/`history`, нет раздела; слово `status` — 11 упоминаний |
| G2 | **пробел подтверждён** (низкая тяжесть) | §5: имя `prompt-1.txt`/`answer-1.json` в быстром старте закреплено, нового имени не требуется; правило «`--out` не заменяет файл» есть только в §345 |
| G3 | **пробел подтверждён** (низкая тяжесть) | §6: требования «ровно один JSON-объект» и запрета ограждения из трёх обратных кавычек в README нет; программа отказывает (exit 2) |
| G4 | **пробел подтверждён** (низкая тяжесть) | §7: нет инструкций по клонированию, установке Python, `py`-лаунчеру, PATH и рабочему каталогу; требования только в строке 7 |
| G5 | **не подтверждён** | §8, §20.3: основание спорно — README отказ уже описывает, а единственная практическая проверка (проба по пути по умолчанию) в первой попытке нарушала критерий 5 (§18) и во второй не выполнялась |
| G6 | **отсутствует** | В prompt попытки 2 нет буквального `G6`; в первой попытке есть только G1–G5 |

Код в этой попытке не менялся и не требуется: все четыре подтверждённых пробела — пробелы **документации**, а не дефекты поведения CLI. Ни одно из замечаний Auditor не требует правок кода.

## 18. Разделение попыток 1 и 2: первичный код и журнал задачи первой попытки

Всё в этом разделе относится к **первой** попытке и взято из первичных артефактов в `relay_tasks`/`relay_steps`
(код шага и его вывод), а не из кода второй попытки.

### 18.1. Что проверялось в какой попытке

| | Попытка 1 | Попытка 2 (этот отчёт) |
|---|---|---|
| Исследуемый код | базовый коммит `66b70f1c86840b21378b7be02b21c1fdcaa5fa5b` | тот же базовый коммит `66b70f1c…` |
| Где выполнялось | ПК владельца `DESKTOP-FHOJ58S`, Windows PowerShell 5.1 | тот же ПК (PowerShell 5.1) **и** Linux-песочница |
| Первый ручной цикл | задачи `2e6e9ad2-517f-405d-b2cf-dabfc84166ed` (part 1) и `42a1caf8-6f9d-4df1-85b3-f5cf8905b4db` (part 2) | §9 — тот же цикл на временной БД, плюс grep-сверки §4–§7 |
| Коды и журналы | §18.2–§18.6 ниже | §4–§17 |

### 18.2. Первичный код шага первой попытки (part 2), задача `42a1caf8-6f9d-4df1-85b3-f5cf8905b4db`

Метаданные задачи (из `relay_tasks`): `created_at 2026-12-24 14:19:16.543224+00`, `target_host DESKTOP-FHOJ58S`,
`created_by arena-research`, `status ok`, `attempts 1`, `continue_on_error true`,
`finished_at 2026-12-24 14:19:22.893747+00`, заголовок «arena-orchestrator research: first cycle on Windows
PowerShell 5.1 (part 2)». Единственный шаг: `relay_steps.id = 598`, `action ps`, `status ok`, `ms 3700`,
`title win-ps51-first-cycle-part2`, длина вывода 4249 байта.

Обёртка вызова в коде шага:

```powershell
function AO([string]$label, [string[]]$a) {
  $out = & python -m arena_orchestrator @a 2>&1
  $code = $LASTEXITCODE
  Write-Output "===== $label ====="
  Write-Output "EXIT=$code"
  ...
}
```

### 18.3. Точная команда без `--db` и наблюдавшийся результат

Команда в коде шага:

```powershell
AO 'status without --db (default path)' @('status')
```

После подстановки массива `@('status')` выполняется ровно:

```powershell
python -m arena_orchestrator status
```

Ни `--db`, ни переменная окружения `ORCHESTRATOR_DB` в коде шага не задаются: `ORCHESTRATOR_DB` не встречается
ни в одной строке кода шага, а рабочим каталогом был корень клона
`C:\Users\Creative\AppData\Local\Temp\ao-research-clone-66b70f1c\repo`.

Наблюдавшийся результат — дословно из `relay_steps.output` шага 598:

```
===== status without --db (default path) =====
EXIT=2
python.exe : Отказ: База C:\Users\Creative\AppData\Local\arena-orchestrator\orchestrator.db не найдена. Проверьте --db или создайте новую базу командой init.
строка:7 знак:10
+   $out = & python -m arena_orchestrator @a 2>&1
+          ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
    + CategoryInfo          : NotSpecified: (Отказ: База C:\Users\Creative\AppData\Local\arena-orchestrator\orchestrator.db не найдена. Проверьте --db или создайте новую базу командой init.:String) [], RemoteException
    + FullyQualifiedErrorId : NativeCommandError
DEFAULT_DB_EXISTS_AFTER=False
DEFAULT_DIR_EXISTS=False
```

Итог по этому пункту: **exit 2**; база по умолчанию
`C:\Users\Creative\AppData\Local\arena-orchestrator\orchestrator.db` не найдена; ни файл базы, ни каталог
`%LOCALAPPDATA%\arena-orchestrator` после вызова не созданы (`DEFAULT_DB_EXISTS_AFTER=False`,
`DEFAULT_DIR_EXISTS=False`).

### 18.4. Полный перечень вызовов первой попытки (part 2)

| Метка в коде шага | Фактическая команда | `--db`? | EXIT | Наблюдение |
|---|---|---|---|---|
| `apply --file` | `python -m arena_orchestrator --db <w>\db.sqlite apply --file answer-1.json` | да | 0 | `applied: true`, `duplicate: false`, `stage awaiting_executor`, `step_id step-2-f272852e08b74600` |
| `status` | `python -m arena_orchestrator --db <w>\db.sqlite status` | да | 0 | JSON состояния проекта и миссии |
| `history --limit 3` | `python -m arena_orchestrator --db <w>\db.sqlite history --limit 3` | да | 0 | событие `mission_proposal_applied` |
| `prompt --out same name` | `python -m arena_orchestrator --db <w>\db.sqlite prompt --out prompt-1.txt` | да | 2 | «Отказ: Файл prompt-1.txt уже существует и не будет перезаписан. Укажите другое имя.» |
| `prompt --out next name` | `python -m arena_orchestrator --db <w>\db.sqlite prompt --out prompt-2.txt` | да | 0 | `{"saved": "prompt-2.txt"}` |
| stdin pipeline | `python -m arena_orchestrator --db <w>\db.sqlite apply` (ответ через stdin) | да | 2 | «Отказ: stdin: похоже, оболочка заменила букву на «?». Передайте файл через --file.» |
| `apply --json` | `python -m arena_orchestrator --db <w>\db.sqlite apply --json '{...}'` | да | 2 | «Отказ: Некорректный JSON (строка 1, столбец 2): Expecting property name enclosed in double quotes. Нужен ровно один JSON-объект, без текста и ограждения из трёх обратных кавычек вокруг него.» |
| **`status without --db (default path)`** | **`python -m arena_orchestrator status`** | **нет** | **2** | **«Отказ: База C:\Users\Creative\AppData\Local\arena-orchestrator\orchestrator.db не найдена…»** |

Единственный вызов без `--db` за всю первую попытку — последний; именно он и был предметом замечания аудитора.

### 18.5. Первая попытка, part 1 — задача `2e6e9ad2-517f-405d-b2cf-dabfc84166ed`

`created_at 2026-12-24 14:18:10.731529+00`, `status ok`, один шаг `relay_steps.id = 597`, `action ps`,
`status ok`, длина вывода 1980 байт, `title win-ps51-first-cycle-part1`. Все вызовы в нём — с явным `--db`:
`--help`, `init`, `project-create`, `project-select`, `new-mission`, `prompt --out`; плюс
`git rev-parse HEAD` = `66b70f1c86840b21378b7be02b21c1fdcaa5fa5b` и `git status --short` — пусто
(между `GIT_STATUS_BEGIN` и `GIT_STATUS_END` вывода нет). Вызовов без `--db` в part 1 нет.

### 18.6. Обрезан ли первичный вывод

Обёртка `AO` в первой попытке усекала каждый вывод до 700 символов (в part 1 — до 800) и дописывала
`...[truncated]`. Поэтому в выводе шага 598 **обрезаны** три блока: `apply --file` (хвост массива `cards`),
`status` (хвост JSON) и `history --limit 3` (хвост объекта `answer`).

Блок **`status without --db` обрезан не был**: он короче 700 символов и присутствует целиком вместе с двумя
строками `DEFAULT_DB_EXISTS_AFTER=False` и `DEFAULT_DIR_EXISTS=False`. Именно поэтому по этому пункту
первичное доказательство доступно полностью и вывод об «exit 2 + БД по умолчанию не создана» опирается на
журнал первой попытки, а не на код второй. Обрезанные блоки в этом отчёте как доказательства не используются
и помечены как непроверенные.

### 18.7. Сопоставление с замечанием аудитора (вердикт не выносится)

Замечание аудитора к критерию 5 по попытке 1, дословно: «В сохранённом сценарии part2 есть команда
`AO 'status without --db (default path)' @('status')`, то есть проверка по пути по умолчанию без `--db` и без
`ORCHESTRATOR_DB` во временном каталоге. Это прямо противоречит критерию 5, несмотря на отдельное перечисление
временных БД и фиктивных данных».

Независимая проверка первичных артефактов: команда в коде шага есть; `ORCHESTRATOR_DB` в коде шага не
задаётся; фактический код выхода — **2**; БД и каталог по умолчанию после вызова не созданы.
**Расхождения с фактическим замечанием не обнаружено** — первичные данные его подтверждают. Единственное
уточнение: аудитор не приводит код выхода и текст отказа; они установлены здесь (exit 2, «База … не найдена»)
и приведены в §18.3.

Это историческое нарушение критерия 5 **первой** попытки; насколько оно влияет на приёмку решает аудитор.
Во второй попытке проверок по пути по умолчанию нет: все 22 вызова `python -m arena_orchestrator` в задачах
попытки 2 на ПК передают явный `--db` (проверено построчно по `relay_tasks.steps[].code`, §12), отрицательные
тесты выполнены только с явно несуществующим временным `--db` (§10), `DEFAULT_DB_EXISTS=False` и
`DEFAULT_DIR_EXISTS=False` зафиксированы в авторитетных журналах (выгрузки 23, 26, 27, 28).

**Вердикт по критерию 5 в этом отчёте не выносится.** Замечание аудитора не объявляется закрытым; отчёт
фиксирует факты обеих попыток и предоставляет первичные данные для решения владельца/аудитора.

## 19. Файлы, Git, коммиты и PR: фактическое расположение артефактов

### 19.1. Где физически лежат артефакты

| Артефакт | Фактический путь | Платформа |
|---|---|---|
| Канонический `executor_result` | `research/attempt2/executor-result-attempt2.json` в репозитории агента `/home/user/arena-orchestrator` | Linux, рабочая копия агента |
| Полный отчёт | `research/attempt2/report-attempt2.md` (побайтово равен `result_text` канонического файла) | тот же |
| Манифест с SHA-256 всех артефактов | `research/attempt2/README.md` | тот же |
| Авторитетные Windows-журналы (11 файлов) | `research/attempt2/server-auth/` и тела выгрузок `relay_uploads` id 18–28 | тот же + сервер |
| Локальные копии журналов (не авторитет) | `research/attempt2/win-logs/` | тот же |
| Скрипты и журналы Linux-прогонов | `research/attempt2/recheck/`, `research/attempt2/verify-a2.sh`, `verify-a2.log` | тот же |
| Сверка копий с сервером | `research/attempt2/verify-auth.py`, `verify-auth.log` | тот же |
| Временные БД, клоны, промежуточные каталоги | удалены после сбора доказательств (§13) | Linux и Windows |

На ПК владельца (`DESKTOP-FHOJ58S`) артефакты попытки 2 **не оставались**: временные каталоги
`…\Temp\ao-a2-win` и `…\Temp\ao-a2-logs` удалены (выгрузка 28: `WIN_DIR_EXISTS_BEFORE=True → AFTER=False`,
`LOGS_DIR_EXISTS_BEFORE=True → AFTER=False`), базовая копия `C:\projects\arena-orchestrator-pilot` не
изменялась (HEAD `66b70f1c…`, `git status` пуст), пилотная БД не изменялась (§12). Доказательства сохранены
на сервере в `relay_uploads` и в репозитории агента.

### 19.2. Git: состояние до и после, коммиты, PR

| | Значение |
|---|---|
| Репозиторий агента | `/home/user/arena-orchestrator` |
| Ветка | `arena/52c82fd7-arena-orchestrator` |
| Базовая точка ветки | `865723f7f92e38f78b3a6684c291044dbb346991` («research: побайтово воспроизвести промпт аудитора пилота (#2)») = `origin/main` |
| HEAD до начала работы над этим отчётом | `865723f7f92e38f78b3a6684c291044dbb346991` (= `origin/main`) |
| Коммит с артефактами попытки 2 | **ровно один коммит поверх базовой точки**, тема «research: попытка 2 — перепроверка G1–G5 на Windows и Linux (попытка 2 из 3)». Точный хеш коммита не приводится здесь намеренно: сам отчёт входит в этот коммит, поэтому любая правка отчёта меняет хеш — финальный хеш фиксируется командой `git rev-parse HEAD` и сообщается в финальном ответе Executor |
| `git status --short` | пусто (до и после) |
| `git log main..HEAD` | один коммит: `7bd0646` |
| Push / PR | **ветка не отправлена в `origin`** (upstream не настроен, `git log @{u}..HEAD` → «no upstream configured»); **PR не создавался и не отправлялся**; `origin/main` = `865723f`, то есть коммит попытки 2 не опубликован |
| Что вошло в коммит попытки 2 | `.gitattributes` (+6), `research/README.md` (+10) и каталог `research/attempt2/**`: отчёт, канонический JSON, манифест, скрипты, журналы прогонов, authoritative-версии журналов и локальные копии |
| Изменения в коде продукта (`arena_orchestrator/`, корневой `README.md`) | **нет** |
| Базовая копия на ПК | `C:\projects\arena-orchestrator-pilot`: HEAD `66b70f1c…`, `git status --short` пуст — до и после |

`.gitattributes` добавлен в коммите попытки 2: он фиксирует, что файлы `research/attempt2/server-auth/*` и
`research/attempt2/win-logs/*` хранятся побайтово (CRLF не нормализуется) — иначе побайтовая сверка
авторитетных тел с сервером (`verify-auth.py`) была бы невозможна.

### 19.3. Про `files_changed = []` — как это соотносится с состоянием репозитория

В каноническом ответе `files_changed` остаётся пустым списком — так требует шаблон ответа и постоянное
условие владельца. Фактически:

* **код продукта, корневой `README.md`, пилотная БД, базы по умолчанию и чужие проекты не менялись** — в этом
  и состоит смысл `files_changed = []`: изменений в проверяемом артефакте нет;
* **исследовательские артефакты отчёта добавлены в репозиторий агента** (каталог `research/attempt2/`, один
  коммит поверх базовой точки `865723f…`), а `research/README.md` дополнен разделом о попытке 2; ветка не
  отправлена в `origin`, PR не создавался;
* рабочее дерево сейчас чистое, `git log main..HEAD` содержит ровно один коммит.

Это формальное расхождение между полем ответа и состоянием репозитория агента. Оно не скрывается и не
«чинится» удалением файлов: решение — вносить ли путь к артефактам отчёта в `files_changed` или оставить `[]`
и описывать фактическое состояние в `result_text` — остаётся за владельцем и аудитором. Код продукта при
этом не менялся и не требуется.

### 19.4. Ничего не удалено и не исправлено ради сокрытия фактов

Ни один файл репозитория агента, ПК владельца или пилотной БД не удалялся и не переписывался, чтобы скрыть
факты. Временные каталоги удалены только после того, как доказательства из них были сохранены в
`relay_uploads` (id 18–28) и в `research/attempt2/`. Локальные расходившиеся копии журналов
(`win-logs/b-g4.txt`, `win-logs/f-refusals.txt`) **сохранены как есть**, и их расхождение с серверными
телами зафиксировано в §11, а не затёрто. Первичный журнал первой попытки не изменялся и не редактировался;
использованы только серверные байты.

## 20. Покрытие: десять критериев карточки и девять шагов цикла

Критерии карточки `research-windows-first-cycle` приведены дословно в промпте попытки 2 (выгрузка 16; тело
хранится в base64, декодируется на сервере). Ниже — сопоставление каждого критерия с разделом этого отчёта.

### 20.1. Десять критериев карточки

| № | Критерий (кратко) | Раздел отчёта | Состояние |
|---|---|---|---|
| 1 | Охват всех шагов первого ручного цикла на Windows по README.md и `--help`; для каждого шага — какая инструкция есть и достаточно ли её | §9, §20.2 | **подтверждено** — 9/9 шагов на двух платформах |
| 2 | По каждому пробелу — раздел README или точная команда с наблюдаемым выводом и кодом выхода, рекомендация владельцу, последствие для выполнения шагов на Windows | §4–§7 (G1–G4), итог §17 | **подтверждено** для G1–G4 |
| 3 | Разделы «подтверждённые пробелы» и «предположения и непроверенное»; в подтверждённых — только выполненные проверки или прочитанный текст README, либо вывод команд | §17 (итоговая таблица), §15, §20.3 | **подтверждено** |
| 4 | PowerShell 5.1 и PowerShell 7: что доступно и какой прогон выполнен; недоступная среда помечена как непроверенная | §2, §4–§7, §15 | **подтверждено** для 5.1 и Linux; **не проверено** — PS 7 (`pwsh` → NOT_FOUND) |
| 5 | Только временная БД через `--db` или `ORCHESTRATOR_DB` во временном каталоге и вымышленные id/названия/пути/SHA; в отчёте — путь к БД и перечень фиктивных данных | §9, §10, §12, §18 | **подтверждено** для попытки 2; **нарушение первой попытки зафиксировано** (§18.3, §18.7) |
| 6 | Существующие базы, буфер обмена и реальные проекты не затрагиваются; `Set-Clipboard`/`Get-Clipboard` не вызываются | §12, §16 | **подтверждено** |
| 7 | Отдельная сессия Auditor не создаётся и не требуется; проверяются инструменты и README; подсказка, как открыть сессию Auditor и что передать | **§21 (новый раздел)**, §2, §14, §16 | **подтверждено** — сессия не создавалась; точные места описания (README «Независимая проверка» строки 103–119, `process.py:41`, `process.py:135–137`, строки 13–14 промпта Auditor) и оценка достаточности по семи элементам приведены в §21.1–§21.2; указаний про Auditor в `--help` нет ни в одной из 16 команд (§21.4) |
| 8 | Исходное и конечное состояние Git: `git status --short` и `git rev-parse HEAD` до и после; файлы репозитория и пользовательские файлы не изменены и не удалены | §12, §19.2 | **подтверждено** — с явным раскрытием того, что артефакты отчёта добавлены в репозиторий агента (§19.2, §19.3) |
| 9 | Отчёт позволяет независимо повторить доступные проверки: точные команды, версии PowerShell/Python, ожидаемый результат, проверяемый раздел README или команда `--help`; недоступные исполнители помечены | §14, §17 (18/18 OK), §15, §20.4 | **подтверждено** для доступных исполнителей; **не проверено** — PS 7, `tests/powershell_scenario.ps1`, отказ с ограждением на Windows |
| 10 | Отчёт не предрешает и не содержит карточек на выполнение; предложения по архитектуре, интеграциям и новой функциональности вынесены отдельно и не смешаны с подтверждениями | §4–§7, §17 (подтверждённые пробелы), **§22 (новый раздел — вне объёма)**, §1 | **подтверждено** — предписывающее предложение о добавлении примера отказа из §8 попытки 2 **удалено**; наблюдения вынесены в §22 и помечены как неподтверждённые пробелы; предложений по архитектуре, интеграциям и новой функциональности в отчёте нет; карточек на выполнение нет |

### 20.2. Девять шагов первого ручного цикла

Девять шагов — те, что перечислены в критерии 1 карточки: `init`, `project-create`, `project-select`,
`new-mission`, `prompt --out`, сохранение JSON-ответа в файл, `apply --file`, `status`, `history`.

| # | Шаг | Команда (сокращённо) | Linux | Windows (PS 5.1) | Раздел |
|---|---|---|---|---|---|
| 1 | `init` | `… --db <tmp> init` | exit 0, `created: true` | exit 0, `created: true` | §9 |
| 2 | `project-create` | `… --db <tmp> project-create --id proj-example-a2 --name … --repo …` | exit 0 | exit 0 | §9 |
| 3 | `project-select` | `… --db <tmp> project-select proj-example-a2` | exit 0 | exit 0 | §9 |
| 4 | `new-mission` | `… --db <tmp> new-mission --project proj-example-a2 --goal … --base-sha …` | exit 0, `stage mission_proposal` | exit 0, `stage mission_proposal` | §9 |
| 5 | `prompt --out` | `… --db <tmp> prompt --out <tmp>/prompt-1.txt` | exit 0, 3593 байт | exit 0, 3650 байт | §9; повтор → exit 2 (§5) |
| 6 | сохранение JSON-ответа в файл | сборка `answer-1.json` по шаблону самого промпта | exit 0 (скрипт §14.A) | exit 0 (`Set-Content -Encoding UTF8`) | §9, §14 |
| 7 | `apply --file` | `… --db <tmp> apply --file answer-1.json` | exit 0, `applied: true` | exit 0, `applied: true` | §9; ограждение → exit 2 (§6) |
| 8 | `status` | `… --db <tmp> status` | exit 0 | exit 0 | §9; в README нет примера (§4) |
| 9 | `history` | `… --db <tmp> history --limit 3` | exit 0 | exit 0 | §9; в README нет примера (§4) |

Полный цикл выполнен целиком и независимо повторён на новой временной БД
(`recheck/verify-recheck-fixed.sh`, журнал завершён полностью, exit 0) — §9.

### 20.3. Разделение «подтверждённые пробелы» и «непроверенное»

* **Подтверждённые пробелы README (низкая тяжесть, документационные): G1, G2, G3, G4.** По каждому — раздел
  README или точная команда, наблюдаемый вывод и код выхода, рекомендация владельцу и последствие для
  выполнения на Windows (§4–§7; итоговая таблица §17).
* **G5 — не подтверждён** (§8, §18.7). Ни как пробел, ни как доказанное отсутствие пробела; основание спорно.
  Наблюдение по G5 вынесено в §22 (вне объёма) и не смешано с подтверждёнными пробелами.
* **G6 в промпте попытки 2 отсутствует** — буквального `G6` в тексте промпта нет; в первой попытке фигурировали
  только G1–G5. Никаких утверждений о G6 отчёт не делает.
* **Инструкция по отдельной сессии Auditor — подтверждена как достаточная, не как пробел** (§21.2). Все семь
  элементов из замечания аудитора покрыты README (строки 103–119); §21.4 фиксирует, что в `--help` шестнадцати
  команд таких указаний нет. Это раздел с оценкой, а не шестой пробел.
* **Непроверенное — явно** (§15, §20.1): PowerShell 7 на ПК, `tests/powershell_scenario.ps1`, отказ с
  ограждением из трёх обратных кавычек на Windows, версия git в Linux-песочнице, `migrate`, `pause`/`resume`,
  `stop`, `issue-type`, `issue-explain` лично, поведение в интерактивной консоли Windows, локальные копии
  журналов как авторитет, обрезанные блоки первичного журнала первой попытки (§18.6).

### 20.4. Исполнимость команд воспроизведения

Все команды §14 приведены с ожидаемым кодом выхода и проверены скриптом `recheck/final-report-check.sh`
(18/18 OK, exit 0, журнал `recheck/final-report-check.log`) на базовой копии README в корне репозитория.
Команды, имеющие фактический прогон на ПК, помечены кодами G1a–G4f в §4–§7 и продублированы в §14.B;
команды, не прогонявшиеся, перечислены в §15 и §20.3 как непроверенные.

## 21. Отдельная сессия Auditor: где именно это описано и насколько описания хватает (замечание 5, критерий 7)

**Отдельная сессия Auditor не создавалась.** В этой попытке, как и в предыдущих, никакая
Auditor-сессия не открывалась, Auditor-агент не запускался, `Set-Clipboard`/`Get-Clipboard` не
вызывались. Ниже — только чтение текста README на базовом коммите, чтение исходников и
наблюдение за тем, что программа сама предлагает владельцу на стадии `awaiting_auditor`.

Все номера строк и все цитаты в этом разделе относятся к базовому коммиту
`66b70f1c86840b21378b7be02b21c1fdcaa5fa5b`; README на этом коммите — blob
`3ec70e58223c48dc62af667dce9dddd4c94b2b6c` (идентичен blob на ПК владельца, §3).

### 21.1. Точные места, где описано открытие отдельной сессии Auditor

| № | Где | Что именно там написано |
|---|---|---|
| 1 | `README.md`, раздел **«Независимая проверка»**, строки **103–119** (заголовок — строка 103) | Единственный раздел README об этом. Ниже разобрание по элементам. |
| 2 | `arena_orchestrator/process.py`, строка **41** — `_NEXT_ACTION[AUDITOR]` | `AUDITOR: "Откройте новую чистую сессию Auditor и передайте ей промпт из команды prompt."` Это та строка, которая попадает в поле `next_action` на стадии `awaiting_auditor`. |
| 3 | `arena_orchestrator/process.py`, строки **135–137** | Текст предупреждения, на который ссылается README (строка 111): «Исполнитель не отправил ветку …: аудитор не сможет получить коммит. Сначала отправьте её или попросите об этом исполнителя.» |
| 4 | Текст самого промпта Auditor, строки **1** и **13–14** (внутри `prompt`) | Строка 1: «Роль: независимый Auditor». Строки 13–14: «Независимость: если ты выполнял эту карточку или видел объяснения исполнителя, не возвращай JSON — сообщи владельцу, что нужна новая чистая сессия.» |
| 5 | `README.md`, раздел **«Чего программа не проверяет»**, строки **374–381** | Ограничение: «Кто на самом деле ответил, независим ли аудитор и запускал ли он проверки. Программа требует основания, но оценить их должен владелец.» |

### 21.2. Оценка достаточности по элементам, названным в замечании

| Элемент из замечания | Есть ли в README (103–119) | Точная опора | Оценка достаточности |
|---|---|---|---|
| Новая сессия Arena с репозиторием проекта | **да** | строка 105–106: «Для каждой проверки открывайте **новую** сессию Auditor в Arena с репозиторием проекта» | **достаточно** — сказано и где открывать, и с каким репозиторием |
| Не продолжать сессию исполнителя и не пересказывать его объяснения | **да** | строка 108: «не продолжайте сессию исполнителя и не пересказывайте аудитору его объяснения» | **достаточно** |
| Передать только промпт программы; поле `summary` исполнителя не передаётся | **да** | строки 109–110: «вставьте только промпт программы: замечания для перепроверки в нём уже есть, а поле `summary` исполнителя намеренно не передаётся» | **достаточно** |
| Что делать при предупреждении о неотправленной ветке | **да** | строки 111–112: «если программа предупредила, что ветка не отправлена, сначала отправьте её: без коммита проверять нечего» | **достаточно**; само предупреждение подтверждено наблюдением (§21.3) |
| Что делать при ошибочном SHA исполнителя | **да** | строки 112–113: «Если исполнитель ошибся в SHA, попросите аудитора вернуть `rework`: исправленный SHA придёт с новой попыткой» | **достаточно** |
| Возврат после clarification в сессию того же Auditor с новым промптом | **да** | строки 114–115: «после разъяснения можно вернуться в сессию того же аудитора, но с новым промптом» | **достаточно**; механизм возврата подтверждён наблюдением (§21.3) |
| Для карточки без изменения кода передать полный `result_text` вместо SHA | **да** | строки 117–119: «Карточка без изменения кода передаёт аудитору полный текст из `result_text` вместо SHA. Если проверить нужно файл или коммит, это карточка с `"code_change": true`.» | **достаточно** |

**Итог по критерию 7.** Все семь элементов, названных в замечании, присутствуют в README
(раздел «Независимая проверка», строки 103–119) в явно читаемом виде, и каждый подкреплён
либо ссылкой на поведение программы, либо точной цитатой. Отдельных «инструкций по
открытию сессии Auditor», не покрытых этим разделом, в README нет. Дополнительно сама
программа на стадии `awaiting_auditor` выдаёт владельцу прямую подсказку
(`process.py:41` → `next_action`), которая требует именно новой сессии Auditor и запрета
продолжать исполнителя.

**Одна оговорка, которую должен учесть владелец** (это ограничение программы, а не пробел
документации): README строки 380–381 прямо говорит, что программа **не проверяет**, кто
фактически ответил и независим ли аудитор, и что «оценить их должен владелец». То есть
инструкция достаточна, чтобы владелец поступил правильно, но достаточность инструкции не
означает автоматической гарантии независимости — эту часть проверки программа за него не
делает. Отдельная сессия Auditor в этой попытке не создавалась: фактическую независимую
проверку организует владелец отдельно, как требует критерий 7.

### 21.3. Что подтверждено наблюдением, а не только чтением текста

Три утверждения выше подтверждены фактическими прогонами, а не цитированием:

1. **`next_action` на стадии `awaiting_auditor` требует новой сессии.** Linux, временная БД
   `/tmp/ao-a3w/db.sqlite`, после `apply` ответа исполнителя:
   `"stage": "awaiting_auditor"`, `"next_action": "Откройте новую чистую сессию Auditor и передайте ей промпт из команды prompt."`
   — exit 0. Windows, временная БД `…\Temp\ao-a3-win2\cycle\db.sqlite`, тот же переход:
   `"stage": "awaiting_auditor"`, тот же `next_action` — exit 0. Строка совпадает с
   `process.py:41` посимвольно.
2. **Промпт Auditor не содержит `summary` исполнителя, но содержит `result_text`.** Linux:
   `grep -c "Фиктивное резюме A3" prompt-3.txt` → **0** (exit 1, совпадений нет);
   `grep -c "Фиктивный полный текст результата A3" prompt-3.txt` → **1**. Windows (тот же
   цикл, `…\ao-a3-win2`): `PROMPT3_HAS_SUMMARY=False`, `PROMPT3_HAS_RESULT_TEXT=True`,
   `PROMPT3_HAS_ROLE=True` («Роль: независимый Auditor»), `PROMPT3_HAS_INDEP=True`
   (блок «Независимость:» на строке 13). То же видно в `history --for-auditor`: у события
   `executor_result_applied` поле `answer` содержит только `result_text`, а `summary` и
   `files_changed` помечены `"hidden_from_auditor": ["summary","files_changed"]` — на Linux и
   на Windows. Это подтверждает README строки 109–110 и 117–119 на обеих платформах.
3. **Предупреждение о неотправленной ветке выдаётся дословно.** Карточка с
   `"code_change": true`, ответ исполнителя с `pushed: false`, `branch: "fictional-branch"`,
   `sha: fedcba9876543210fedcba9876543210fedcba98` (фиктивный, не базовый SHA миссии),
   `files_changed: ["fictional_file.txt"]`. Linux, `/tmp/ao-a3w4/db.sqlite`: exit 0, поле
   `"warning": "Исполнитель не отправил ветку fictional-branch: аудитор не сможет получить
   коммит. Сначала отправьте её или попросите об этом исполнителя."` — совпадает с
   `process.py:135–137`. Windows, `…\ao-a3-win5\cycle\db.sqlite`: тот же вывод, exit 0.

**Возврат после clarification** (README строки 114–115) проверен полным обратным циклом на
обеих платформах: Auditor отвечает `verdict: "clarification"` с вопросом → `apply` даёт
`"stage": "awaiting_clarification"`, `next_action` «Передайте Reviewer промпт с вопросом
аудитора из команды prompt.» → владелец отвечает `clarification_answer` → `apply` даёт
`"stage": "awaiting_auditor"` и снова `next_action` про новую чистую сессию Auditor. Linux:
`APPLY_AUD_EXIT=0`, `APPLY_CLAR_EXIT=0`, `FINAL_STAGE=awaiting_auditor`. Windows: все
команды exit 0, `FINAL_STAGE=awaiting_auditor`,
`AUD_EVENTS=clarification_answer_applied,auditor_clarification,executor_result_applied,mission_proposal_applied,mission_started,project_created`.
Вопрос аудитора при этом действительно попадает в промпт следующего шага
(`PROMPT4_HAS_QUESTION=True` на Windows).

### 21.4. Указания по Auditor нет в `--help` ни одной из шестнадцати команд

`--help` всех шестнадцати команд (`init`, `migrate`, `project-create`, `project-list`,
`project-select`, `project-show`, `new-mission`, `prompt`, `apply`, `pause`, `resume`, `stop`,
`status`, `history`, `issue-type`, `issue-explain`) завершился **exit 0** на обеих платформах.
Ни в одном из этих выводов нет указания на новую сессию Auditor:

* Linux, объединённый вывод `/tmp/ao-a3-check/all-help.txt` (118 строк, 6396 байт):
  `grep -o -F -i "сесси"` → **0**; `"чистую"` → **0**; `"Откройте"` → **0**;
  `"независимая проверка"` → **0**; `"Auditor"` → **0** (регистр учитывается: `grep -F "Auditor"` → 0,
  `grep -i` находит 2 вхождения только как часть «независимый аудитор»). Два совпадения
  «аудитор» — строки 107 и 117, оба в `--help` команд `issue-type` и `issue-explain`:
  «…это прочитают агенты, в том числе независимый аудитор, поэтому не пишите сюда доводы
  исполнителя и сами секреты». Это **не** инструкция открыть сессию Auditor.
* Windows, тот же свип на ПК владельца (`…\Temp\ao-a3-win\all-help.txt`): 16 команд,
  каждая `EXIT=0`; `KW[Откройте новую чистую сессию]=0`, `KW[открывайте]=0`,
  `KW[независимая проверка]=0`, `KW[Auditor]=0`, `KW[аудитор]=2`. Файл — 6514 байт,
  SHA-256 `884988B9EB4076B3EBDD3E65EB1E35C994EDE56ED1C6479C4C6EF85E74DEC370`; 6514 − 6396 = 118 —
  ровно число строк Linux-файла, то есть выводы совпадают побайтово с точностью до CRLF.

**Вывод.** `--help` — не источник инструкции про Auditor: её там нет ни в одной команде.
Инструкция живёт в README (строки 103–119) и в runtime-подсказке `next_action`
(`process.py:41`). Для владельца, который ищет эту процедуру через `--help`, её не видно;
для владельца, который идёт по README или смотрит на `next_action` после `apply`, — видна
полностью. Это наблюдение приведено как факт, а не как предрешение правки: где именно
владелец будет искать инструкцию, решает владелец, и критерий 10 запрещает заранее
определять конкретные изменения.

## 22. Наблюдения вне объёма подтверждённых пробелов (критерий 10)

Здесь собраны вещи, которые **не** являются подтверждёнными пробелами README и **не**
предрешают никаких правок. Они не смешаны с §4–§7 и §17; карточек на выполнение отчёт не
содержит.

1. **G5 (пробел или его отсутствие) — решение за владельцем.** Основание спорно (§8).
   Практическое наблюдение: отказ «База … не найдена. Проверьте --db или создайте новую базу
   командой init.» уже описан в README («Файл базы»), и на временной БД он воспроизводится
   дословно (§10, exit 2). Никаких правок ни в README, ни в коде это отчёт не предлагает и
   не требует.
2. **Инструкция про Auditor не видна через `--help`** (§21.4). Это факт о доступности
   документации, а не подтверждённый пробел: инструкция существует, полна и оценивается как
   достаточная по семи элементам (§21.2).
3. **Ограничение программы по независимости** (README строки 380–381) — программа требует
   основания, но оценивает его владелец. Это не пробел README, а граница возможностей
   программы; отчёт не предлагает её расширять.
4. **Предложений по архитектуре, интеграциям и новой функциональности в отчёте нет.**
   Все четыре подтверждённых пробела (G1–G4) — документационные: они касаются текста
   README, а не поведения CLI и не требуют ни архитектурных изменений, ни интеграций, ни
   новых функций. Код продукта не менялся и не требуется.
5. **Карточек на исправления отчёт не содержит** — ни в подтверждённых пробелах, ни в §22.

## 23. Прогоны попытки 3: что фактически выполнено в этой попытке

Ниже — только то, что выполнено **в попытке 3** (для §21 и §22). Результаты попытки 2
остаются в §4–§20 без изменений. Все проверки — на временных БД с фиктивными данными.

### 23.1. Задачи на ПК владельца `DESKTOP-FHOJ58S` (PowerShell 5.1)

| Задача `relay_tasks.id` | Шаги `relay_steps.id` | Что сделано | Итог |
|---|---|---|---|
| `0279689f-36dc-4bd3-b553-52763ae4678c` | 725–729 | Свип `--help` 16 команд; полный цикл `init → … → apply` до `awaiting_auditor`; уборка и контроль целостности | task `ok`, attempts 1, все шаги `ok` |
| `04120136-997e-4bde-9896-451d6b9ac88c` | 730 | Содержимое промпта Auditor на стадии `awaiting_auditor` | task `ok`, step `ok` |
| `5df48e63-1c79-48a3-b2ee-b330b8b8db43` | 731 | `history` и `history --for-auditor`; обратный цикл clarification | task `ok`, step `ok` |
| `33c019e3-d129-463b-9810-64e4fcde8ab2` | 732 | Полный цикл с кодами выхода каждой команды (компакт) | task `ok`, step `ok` |
| `546150b1-5fc6-491a-aab5-458d972d5ba1` | 734 | Предупреждение о неотправленной ветке (карточка `code_change: true`) | task `ok`, step `ok` |
| `bd5cc3f8-95d6-4d07-9fc5-526759c1f2a8` | 733 | Состояние пилотной БД и каталога данных (только чтение) | task `ok`, step `ok` |

Коды выхода полного цикла (шаг 732, сжатый вывод, PowerShell 5.1):

```
init EXIT=0
project-create EXIT=0
project-select EXIT=0
new-mission EXIT=0
prompt-1 EXIT=0
apply-proposal EXIT=0
prompt-2 EXIT=0
apply-executor EXIT=0
prompt-3-auditor EXIT=0
apply-auditor-clarification EXIT=0
prompt-4-clarification EXIT=0
apply-clarification-answer EXIT=0
FINAL_STAGE=awaiting_auditor
AUD_EVENTS=clarification_answer_applied,auditor_clarification,executor_result_applied,mission_proposal_applied,mission_started,project_created
TMP4_EXISTS_AFTER=False
```

Свип `--help` на Windows (шаг 725): все шестнадцать команд — `EXIT=0`; файл
`…\Temp\ao-a3-win\all-help.txt`, 6514 байт, SHA-256
`884988B9EB4076B3EBDD3E65EB1E35C994EDE56ED1C6479C4C6EF85E74DEC370`;
`KW[Откройте новую чистую сессию]=0`, `KW[открывайте]=0`, `KW[независимая проверка]=0`,
`KW[Auditor]=0`, `KW[аудитор]=2`; `PROBE_DB_EXISTS=False`, `PROBE_DIR_EXISTS=False` — свип
`--help` не создал ни базы, ни каталога.

### 23.2. Прогоны в Linux-песочнице

| Что | БД | Ключевой результат |
|---|---|---|
| Полный цикл до `awaiting_auditor` | `/tmp/ao-a3w/db.sqlite` | `stage: awaiting_auditor`, `next_action` = «Откройте новую чистую сессию Auditor…» |
| Обратный цикл clarification | `/tmp/ao-a3w/db.sqlite` | `APPLY_AUD_EXIT=0` → `awaiting_clarification`; `APPLY_CLAR_EXIT=0` → `awaiting_auditor` |
| `history` и `history --for-auditor` | `/tmp/ao-a3w/db.sqlite` | в auditor-представлении `answer` без `summary`, с `"hidden_from_auditor": ["summary","files_changed"]` |
| Предупреждение о неотправленной ветке | `/tmp/ao-a3w4/db.sqlite` | exit 0, `warning` дословно как в `process.py:135–137` |
| Свип `--help` 16 команд | без БД | 16 × exit 0; `/tmp/ao-a3-check/all-help.txt`, 118 строк, 6396 байт |

Базовый коммит для всех Linux-прогонов: `/tmp/ao-a3-base`, HEAD
`66b70f1c86840b21378b7be02b21c1fdcaa5fa5b`, `README.md` blob
`3ec70e58223c48dc62af667dce9dddd4c94b2b6c`, рабочее дерево чистое.

### 23.3. Фиктивные данные, использованные в попытке 3

Все идентификаторы вымышленные; ни один не совпадает с реальным проектом или миссией.

| Вид | Значения |
|---|---|
| Проекты | `proj-a3-fake` (Linux), `proj-a3-win`, `proj-a3-win2`, `proj-a3-win3`, `p4`, `pw` (Windows) |
| Названия | `Фиктивный-A3`, `Фиктивный-A3-Win`, `Fictional-A3-Win2`, `Fictional-A3-Win3`, `F4`, `PW`, `CodeCard` |
| Репозитории | `https://example.invalid/fictional-a3`, `https://example.invalid/f4`, `https://example.invalid/pw`, `https://example.invalid/code` |
| Базовый SHA (одинаковый во всех прогонах, фиктивный) | `0123456789abcdef0123456789abcdef01234567` |
| SHA исполнителя (только для проверки предупреждения, отличается от базового) | `fedcba9876543210fedcba9876543210fedcba98` |
| Ветка исполнителя | `fictional-branch` |
| Карточки | `card-a3`, `card-1`, `card-code` |
| Миссии (сгенерированы программой) | `a4728b6947ea4234a6f5a603eea17780`, `c7852f15693e489caa985e37fb8f4d4e`, `01c3732295a9460c91a6211136e7dbd0`, `38dae32acc1d4bc6bdcc2eda5a12127d`, `17b49c24947d40429148243096a4c6db`, `bb56339bff5645b8bbfe1d8b90ef6a79` |
| Пути временных БД | Linux `/tmp/ao-a3w/db.sqlite`, `/tmp/ao-a3w4/db.sqlite`; Windows `C:\Users\Creative\AppData\Local\Temp\ao-a3-win{,2,3,4,5}\…\db.sqlite` |

`ORCHESTRATOR_DB` не задавался ни разу; `Set-Clipboard`/`Get-Clipboard` не вызывались ни разу.

### 23.4. Уборка и целостность

Временные каталоги Windows удалены после сбора результатов — подтверждено в каждой задаче
(`TMP_EXISTS_AFTER=False`, `TMP2_EXISTS_AFTER=False`, `TMP3_EXISTS_AFTER=False`,
`TMP4_EXISTS_AFTER=False`, `TMP5_EXISTS_AFTER=False`).

Пилотная БД владельца **не изменялась в попытке 3**: `C:\projects\arena-orchestrator-pilot-data\orchestrator.db`,
SHA-256 `D8DE3CEBD8C937EED4B1DF2E9ECE1EC21CAEA55824CF75781A685B9456764B66`, 249 856 байт,
`LastWriteTimeUtc` = `2026-12-24T18:08:25Z` — значение зафиксировано в шаге 729 и не изменилось
в шаге 733 (18:38:17Z), то есть **до** начала прогонов попытки 3 и после них.

> **Расхождение с попыткой 2, зафиксированное явно.** В попытке 2 тот же файл имел SHA-256
> `B9C36FDEEFC40C186F6CF910F8DE1BCB8DD7258CDA7FF9230BDD1C23C3342A9D` и 139 264 байта
> (`win-logs/a-env.txt`, `win-logs/g-integrity.txt`, `win-logs/j-final.txt` и
> `server-auth/a-env.txt`). Сейчас — `D8DE3CEB…`, 249 856 байт, `LastWriteTimeUtc`
> `2026-12-24T18:08:25Z`. Изменение произошло **между** попытками 2 и 3 (18:08:25Z), а не во
> время прогонов попытки 3, которые стартовали позже (первая задача попытки 3 — 18:31Z) и
> шли только по временным БД. Причина изменения вне отчёта: её установить по имеющимся
> данным нельзя, и она не относится к предметам этого отчёта. Факт зафиксирован, а не сглажен.

Каталог `C:\projects\arena-orchestrator-pilot-data` содержит рабочие файлы пилота
(`next-prompt-step6-c1777c93205444f6.txt`, `executor-result-attempt2.json`,
`auditor-result-step5-2a5ccc160e6148e9.json`, `reviewer-answer-step-1.json`, `goal.txt`,
`reviewer-prompt.txt` и служебные `.ps1`) — ни один из них не удалялся и не перезаписывался
в попытке 3.

Репозиторий `C:\projects\arena-orchestrator-pilot` не изменён: HEAD
`66b70f1c86840b21378b7be02b21c1fdcaa5fa5b`, `git status --short` пуст — замерено до прогонов и
после них (`REPO_STATUS_EMPTY=True`).

### 23.5. Git: исходное и конечное состояние в попытке 3

| | Значение |
|---|---|
| Репозиторий агента | `/home/user/arena-orchestrator` |
| Ветка | `arena/52c82fd7-arena-orchestrator` |
| HEAD **до** начала работы в попытке 3 | `865723f7f92e38f78b3a6684c291044dbb346991` (= `origin/main`) |
| `git status --short` **до** | ` M .gitattributes`, ` M research/README.md`, `?? research/attempt2/`, `?? research/attempt3/` |
| HEAD **после** | коммит попытки 3 поверх `14c885fe15ed6ab8741c8544df8da39d448713db`; точный хеш фиксируется командой `git rev-parse HEAD` и сообщается в финальном ответе Executor (сам отчёт входит в этот коммит, поэтому любая правка отчёта меняет хеш) |
| `git status --short` **после** | пусто |
| Что вошло в коммит попытки 3 | `research/attempt3/**` (отчёт, canonical JSON, README каталога, манифест, скрипты сборки и валидации, журнал валидации) и раздел «Попытка 3» в `research/README.md` |
| `arena_orchestrator/`, корневой `README.md` | **не изменены** — `git diff 865723f… HEAD -- arena_orchestrator/ README.md` пуст |
| `.gitattributes` | **не изменён** в попытке 3 — `git diff 14c885f… HEAD -- .gitattributes` пуст (записи для `research/attempt2/*` из попытки 2 сохранены; для файлов попытки 3 отдельная запись не нужна — все они записаны с LF, CRLF-окончаний нет: проверено, в `validate-executor-result.log` 0 CRLF и 0 байт BOM) |
| Артефакты попытки 2 | **не изменены и не удалены** — 39 файлов `research/attempt2/**` побайтово совпадают с `14c885fe…` (проверено сравнением `git show` для каждого файла: 39/39 совпадений, 0 расхождений) |
| Push / PR | ветка отправлена в `origin` (ветка `arena/52c82fd7-arena-orchestrator`); **PR не создавался** |
| Базовая копия на ПК | `C:\projects\arena-orchestrator-pilot`: HEAD `66b70f1c…`, `git status --short` пуст — до и после (§23.4) |

**Расхождение локального и удалённого состояния, зафиксированное явно.** На момент начала
работы в попытке 3 локальный HEAD был `865723f…`, а удалённая ветка — `14c885fe…` (три
коммита поверх той же базы: `44fd09d`, `12f8301`, `14c885f`); при этом рабочее дерево
содержало все 39 файлов `research/attempt2/**` и обе изменённые части `.gitattributes` и
`research/README.md` **побайтово идентичные** содержимому `14c885fe…` (проверено: 39/39
файлов совпадают, `git diff --stat 14c885fe… -- .gitattributes research/README.md` пуст).
Штатный `git merge --ff-only origin/…` был прерван Git'ом без изменений («untracked
working tree files would be overwritten by merge»), поэтому локальная ветка приведена к
удалённой истории через `git commit-tree`/`git update-ref` и `git read-tree` — без
`reset`, `clean` и `checkout` файлов, без удаления и перезаписи чего-либо. Итог: история
ветки теперь линейна (`865723f → 44fd09d → 12f8301 → 14c885f → <коммит попытки 3>`),
рабочее дерево чистое, содержимое попытки 2 сохранено побайтово.

Ни один файл репозитория агента, ПК владельца или пилотной БД не удалялся и не
переписывался ради сокрытия фактов; расхождение по пилотной БД между попытками 2 и 3
описано в §23.4 и не сглажено.
