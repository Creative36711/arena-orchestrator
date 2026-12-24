# Попытка 2 из 3 — перепроверка критериев G1–G5 на Windows и Linux

Цель: закрыть четыре замечания Auditor к первой попытке — воспроизвести каждое
основание **точными командами** с ожидаемыми и фактическими кодами выхода,
привести версии окружения, собрать журналы побайтово и явно пометить
непроверенное.

Итог: **подтверждены четыре пробела README низкой тяжести (G1–G4)**;
**G5 не подтверждён** (основание спорно — README отказ уже описывает, а единственная
практическая проверка, проба по пути по умолчанию, в первой попытке нарушала
критерий 5 и во второй не выполнялась);
**G6 в промпте попытки 2 отсутствует** (в первой попытке есть только G1–G5).
Код не менялся и не требуется — все четыре пробела документационные, а не
дефекты CLI.

Попытки 1 и 2 разделены: первичный код и журнал задачи первой попытки
`42a1caf8-6f9d-4df1-85b3-f5cf8905b4db` прочитаны напрямую из
`relay_tasks`/`relay_steps` — команда без `--db` и без `ORCHESTRATOR_DB` в
первой попытке есть, фактический результат exit 2, БД и каталог по умолчанию не
созданы; блок с этим выводом в журнале не обрезан, расхождения с замечанием
аудитора не обнаружено, **вердикт по критерию 5 в отчёте не выносится** (§18
отчёта). Фактическое расположение файлов и состояние Git (до/после, коммит,
PR) — §19; покрытие всех десяти критериев карточки и девяти шагов цикла — §20.

## Состав

| Файл | Размер | SHA-256 | Назначение |
| --- | --- | --- | --- |
| `build-answer.py` | 2 101 | `68023e1fa21aa3cdc605fddb656839768d3f95f776e4c378a161e25e4a1fcd6d` | Сборка ответа по шаблону из промпта (используется прогонами CLI) |
| `build-executor-result.py` | 6 039 | `b02639f1fa478835703cdafad91398eec442e60b623e4bf3baec975530903608` | Сборка canonical JSON из отчёта |
| `executor-result-attempt2.json` | 93 682 | `635a1e4e3d848f1173a43ac952ace30bd23e62d70f220a09809e574a9d61d24e` | Canonical `executor_result` попытки 2 |
| `recheck/cards-check.log` | 3 674 | `b421fad039315a21d775eeccf948881848fa04e9ac28d5e041396d63ab1cc97e` | Журнал изоляции — три сценария, exit 2 / 2 / 0 |
| `recheck/cards-check.sh` | 5 258 | `1426d80361b9f2246e3870390fe2f006c608f16464e9ccd73925a40005eba0ac` | Изоляция ответа без поля `cards` на свежем шаге |
| `recheck/final-report-check.log` | 2 378 | `caaa584337cda70db0624bc2915cade499ece846b92458e6d94a04eead7037a1` | Журнал сверки — 18/18 OK, exit 0 |
| `recheck/final-report-check.sh` | 4 143 | `2f2a1282aecc6ab2665a46e60d99e4342aa13bff1e40f3fb8d592030c11bda80` | Сверка **каждой** команды отчёта с ожидаемым кодом |
| `recheck/grep-recheck.log` | 2 089 | `ee8daee3d8abb0230ec70f54e39b70d31c13e830d6ae3175c9b720da5902a849` | Журнал перепроверки grep-команд с видимым кавычеством |
| `recheck/grep-recheck.sh` | 2 795 | `6cdc89e978a27833520a28c9d375c8b3b0fbb77124fa70ef852d65c01f0ac021` | Перепроверка grep-команд |
| `recheck/verify-recheck-fixed.log` | 9 063 | `acb698536db5661b2a87f55d946f175cbc2b6ea184f7d7aa4498a6a159feb25d` | Журнал повтора — завершён полностью, exit 0 |
| `recheck/verify-recheck-fixed.sh` | 5 304 | `fb60f850fca6d98e9bd979e8b60ee275beb1565d313fd020a325a9019c5281fd` | Независимый повтор Linux-прогона (исправленный heredoc) |
| `report-attempt2.md` | 87 838 | `9047e3ccc6decb2c57ef93251409e307ac73413daf0e27e1037c835031fc1408` | Полный отчёт попытки 2 (он же `result_text` в canonical JSON) |
| `server-auth/a-env.txt` | 768 | `aa91d053a9c0de8b00310848c75153864f834a167c902bd77ce96aded994dbde` | **Авторитетное** тело выгрузки 23 (окружение Windows) |
| `server-auth/b-g4.txt` | 1 694 | `0325e837fe4c0db1e93781aa8eb3f0cd72e33383036f6bf2abd67eda71337539` | **Авторитетное** тело выгрузки 24 (G4/G1/G2/G3 на ПК) |
| `server-auth/c-cycle.txt` | 2 021 | `16d1ddeb8321ebcf93f89063663f2678ec1bb13392b58e9672362fe87025a46b` | **Авторитетное** тело выгрузки 18 (цикл на ПК) |
| `server-auth/e-apply.txt` | 4 237 | `b274159198a9497b7924feed1175dac1d983e76274003d4de96549e4c68da049` | **Авторитетное** тело выгрузки 19 (apply / status / history) |
| `server-auth/f-refusals.txt` | 1 398 | `5728aa9e6221e9c52b3bc2bef199499a08bb5b6783b9f495190f1304f47eff8c` | **Авторитетное** тело выгрузки 20 (отказы по несуществующему `--db`) |
| `server-auth/g-integrity.txt` | 345 | `4ca3ac1bf6e89c39ef45ea75d91dbf7adb2c1b5afc1b4ffe30e8f7c9cc4062ae` | **Авторитетное** тело выгрузки 21 (целостность) |
| `server-auth/h-pilot.txt` | 3 642 | `1f8cfa46c4edaa1ed05ab9477ee1ca5d421af9ad0ce352d94047742e0c4ceb50` | **Авторитетное** тело выгрузки 25 (замер mtime пилотной БД) |
| `server-auth/i-refusals.txt` | 595 | `05e703abdce6d17679b54481f797b8dfd1e5d078ebc57b9e84d8ed7b5430d18c` | **Авторитетное** тело выгрузки 26 (три текста отказа) |
| `server-auth/j-final.txt` | 4 901 | `126051ce8bae5a0697506413196f81031e885392828122b01303bff16b905329` | **Авторитетное** тело выгрузки 27 (сводный журнал) |
| `server-auth/k-cleanup.txt` | 505 | `60d3e5ec712dc99d0cc8b23680db4527ff2fdea1cef9956ce7cac29b793165f4` | **Авторитетное** тело выгрузки 28 (уборка) |
| `server-auth/win-prompt-1.txt` | 3 650 | `aafd61bc833517e994e766abff5aeb95020d5da22dff104220c072b07dba760c` | **Авторитетное** тело выгрузки 22 (промпт на ПК) |
| `validate-executor-result.log` | 2 532 | `3b3d0bb61533e775410060542f98b92e33fa446260e86321a766df76b1a28908` | Журнал валидации — все проверки OK |
| `validate-executor-result.py` | 5 979 | `d9887d877bfc14d79f9005c78de5b50c20d95441d300757bda9f635191bd7cf0` | Валидация JSON: round-trip, точные ID, отсутствие ограждения |
| `verify-a2.log` | 12 060 | `468dc4f33c796aa2a83cf75e55ad11502cb055a83b83819b811d76d7cdb61af3` | Журнал основного прогона — exit 0 |
| `verify-a2.sh` | 7 739 | `42cb443ac6c99a64ce014cd8ac393fa1c2746f5c39c10d08c02599fcbf771666` | Основной Linux-прогон полного цикла CLI |
| `verify-auth.log` | 3 195 | `9ba84d98abc93f64449106d2300a5e8f1444d06ea164c69188aab95b18938cdc` | Журнал побайтовой сверки журналов с серверными хешами |
| `verify-auth.py` | 5 665 | `05896712f9ab8ebbe27f4f3fbb9b44407e9bb74670c08ebaa347e06ac3acc189` | Побайтовая сверка локальных копий журналов с серверными хешами |
| `win-logs/a-env.txt` | 765 | `fb3ff3bf2f75cc1cb065d5a7796ef017249e29fd60f2e993e51399fbc734c95e` | Локальная копия выгрузки 23 — без BOM, авторитетом не является |
| `win-logs/b-g4.txt` | 1 691 | `c3e462eb9b3a07b7abf57c3cfbd8413d1c66433fa8be113c4bdc93e32d7106ed` | Локальная копия выгрузки 24 — **расходится** с сервером |
| `win-logs/c-cycle.txt` | 2 018 | `19cee90fe43485ecce2fc96dc6610f075831a2fd7ecef8a905ad887410f5ec9e` | Локальная копия выгрузки 18 — без BOM |
| `win-logs/f-refusals.txt` | 1 644 | `19ee24154958276c4f6f3d7d6f1b31b3cd4b617e517d74e97217b2aadac959bf` | Локальная копия выгрузки 20 — **расходится** с сервером |
| `win-logs/g-integrity.txt` | 342 | `3fe57b866fc517f0b16b15db4227c3f71ce0a30939ec1486fb95f18cd449f689` | Локальная копия выгрузки 21 — без BOM |
| `win-logs/i-refusals.txt` | 595 | `05e703abdce6d17679b54481f797b8dfd1e5d078ebc57b9e84d8ed7b5430d18c` | Локальная копия выгрузки 26 — совпадает с сервером |
| `win-logs/j-final.txt` | 4 901 | `126051ce8bae5a0697506413196f81031e885392828122b01303bff16b905329` | Локальная копия выгрузки 27 — совпадает с сервером |

## Коммит с этими артефактами

Каталог `research/attempt2/` и правка `research/README.md` — **один коммит** поверх
базовой точки `865723f7f92e38f78b3a6684c291044dbb346991` (= `origin/main`) в ветке
`arena/52c82fd7-arena-orchestrator`. Ветка **не отправлена** в `origin`, PR **не
создавался**, рабочее дерево чистое, код продукта и корневой `README.md` не
менялись. Точный хеш коммита не дублируется в отчёте намеренно: отчёт сам входит
в этот коммит, поэтому хеш меняется при каждой правке отчёта; финальное значение
даёт `git rev-parse HEAD` (сообщается в финальном ответе Executor).

## Почему `server-auth/` и `win-logs/` расходятся

Все контрольные суммы выгрузок посчитаны **на сервере** прямо из тела:

```sql
select id, name, length(decode(body,'base64')) as bytes,
       md5(decode(body,'base64')) as md5,
       encode(sha256(decode(body,'base64')),'hex') as sha256
from relay_uploads where id between 18 and 28 order by id;
```

`server-auth/` содержит **все одиннадцать** тел выгрузок, восстановленных из
`relay_uploads`; их md5 и SHA-256 совпадают с серверными до байта (сверка —
`verify-auth.py`, журнал `verify-auth.log`, 11/11 OK). Локальные копии
`win-logs/` авторитетом не являются:

| Файл | Отношение к серверному телу |
|---|---|
| `j-final.txt` (27), `i-refusals.txt` (26) | совпадают побайтово |
| `c-cycle.txt` (18), `g-integrity.txt` (21), `a-env.txt` (23) | совпадают побайтово после добавления UTF-8 BOM (3 байта) — содержание идентично |
| `b-g4.txt` (24) | расходится содержательно: 1691 против 1694 байт, `G1_COMMAND_3` вместо `G1_COMMAND_7` |
| `f-refusals.txt` (20) | расходится содержательно: 1644 против 1398 байт, нечитаемый мусор вместо текстов отказов |

Именно из-за локальной копии `f-refusals.txt` в промежуточной версии отчёта
утверждение «ни одной команды без `--db`» считалось неподтверждённым: в
локальном файле заголовок гласил «status без --db». Авторитетная версия
(выгрузка 20) показывает, что заголовок гласит «status **на несуществующем
`--db`**», и все три команды в нём содержат явный `--db`. Дополнительно весь
код шагов задач попытки 2 проверен построчно. В отчёте цитируются серверные
байты.

## Как проверить

```bash
cd research/attempt2
bash recheck/final-report-check.sh      # 18/18 OK, exit 0
bash recheck/grep-recheck.sh            # коды и выводы всех grep-команд
python3 validate-executor-result.py     # ВСЁ ОК, exit 0
python3 verify-auth.py                  # побайтовая сверка журналов с сервером
```

Скрипты самодостаточны: `final-report-check.sh` и `grep-recheck.sh` читают
`recheck/README.md` (копия README базового коммита `66b70f1c…`), а
`validate-executor-result.py` — `executor-result-attempt2.json` рядом.

Полные прогоны CLI (`verify-a2.sh`, `recheck/verify-recheck-fixed.sh`,
`recheck/cards-check.sh`) требуют базовой копии репозитория — она не хранится
в git, поэтому передаётся переменной `AO_BASE`:

```bash
git clone https://github.com/Creative36711/arena-orchestrator.git /tmp/ao-base
git -C /tmp/ao-base checkout --detach 66b70f1c86840b21378b7be02b21c1fdcaa5fa5b
AO_BASE=/tmp/ao-base bash verify-a2.sh
```

Без `AO_BASE` скрипты печатают понятную диагностику и завершаются с кодом 2.

## Ограничения

* `tests/powershell_scenario.ps1` в попытке 2 не запускался (в попытке 1 — exit 0).
* Отказ на ответе с ограждением из трёх обратных кавычек на Windows не
  воспроизводился (только grep-часть G3); на Linux воспроизведён — exit 2.
* PowerShell 7 на ПК не установлен (`pwsh` → NOT_FOUND); все Windows-проверки —
  на PowerShell 5.1.19041.6456.
* `migrate`, `pause`/`resume`, `stop`, `issue-type`, `issue-explain` лично не
  прогонялись; для всех шестнадцати команд `… --help` проверено, что они
  завершаются с exit 0 на базовом коммите в Linux.
* Идентификаторы миссий в Linux- и Windows-прогонах различаются — это разные
  временные базы, а не расхождение в выводе программы.

Пилотная база `C:\projects\arena-orchestrator-pilot-data\orchestrator.db`
(SHA-256 `B9C36FDEEFC40C186F6CF910F8DE1BCB8DD7258CDA7FF9230BDD1C23C3342A9D`,
139 264 байта, mtime `2026-12-24T15:22:24Z`) не изменялась; база и каталог по
умолчанию не создавались.
