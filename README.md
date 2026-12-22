# arena-orchestrator

Локальный прототип многопроектного оркестратора разработки. Это
прототип **процесса**, а не готовая система безопасности: до независимого
аудита его нельзя считать пригодным для ответственной работы.

## Назначение и границы

Программа на чистом Python (только стандартная библиотека) хранит
состояние проектов, миссий и карточек в SQLite на ПК владельца. Человек
вручную:

1. копирует подготовленный программой промпт в нужную сессию Arena;
2. получает от агента структурированный JSON-результат;
3. вставляет результат обратно в программу.

Программа проверяет формат, идентификаторы проекта/миссии/карточки/
попытки и допустимость перехода, а затем атомарно записывает переход и
событие в одну транзакцию.

- Несколько независимых проектов; не более одной активной миссии на проект.
- Миссия — последовательные карточки с проверяемыми критериями.
- Поток: Reviewer предлагает миссию → Executor выполняет одну карточку →
  независимый Auditor (только чтение) ставит `pass`, `rework` или запрашивает
  разъяснение у Reviewer → после всех карточек Reviewer даёт итоговую
  приёмку. После принятия или остановки процесс ждёт решения владельца.
- Максимум 3 попытки карточки; после исчерпания — остановка.
- Пауза/возобновление сохраняют стадию, карточку и попытку; перезапуск
  программы состояние не теряет, история не удаляется при новой миссии.

Программа **не** меняет чужие репозитории, не пушит и не мержит, не
выполняет команды/SQL/URL из ответов агентов, не делает сетевых вызовов,
не обращается к GitHub API, CI, Supabase или локальному мосту.

## Расположение базы данных

По умолчанию — **вне репозитория программы**:

- Windows: `%LOCALAPPDATA%\arena-orchestrator\orchestrator.db`
  (если переменная не задана — `~\AppData\Local\arena-orchestrator\orchestrator.db`)
- Linux/POSIX: `$XDG_DATA_HOME/arena-orchestrator/orchestrator.db`,
  иначе `~/.local/share/arena-orchestrator/orchestrator.db`

Изменить расположение можно двумя способами (первый приоритетнее):

- опцией CLI: `python -m arena_orchestrator --db C:\data\orch.db ...`
- переменной окружения: `ORCHESTRATOR_DB=C:\data\orch.db`

## Запуск и тесты

Нужен только Python 3.10+ (без установки зависимостей).

```powershell
# Windows PowerShell, из корня репозитория
python -m arena_orchestrator --help
python -m unittest discover -s tests -v
```

```sh
# Linux/macOS
python3 -m arena_orchestrator --help
python3 -m unittest discover -s tests -v
```

## Пример использования (фиктивный проект, без сети)

Готовые JSON-ответы лежат в `examples/`; репозиторий фиктивный
(`example.invalid`, сеть не нужна). Команды ниже от PowerShell; на
Linux/macOS замените `python` на `python3`, а `--db` укажите при
необходимости.

```powershell
python -m arena_orchestrator project-create --name "Пример" `
    --repo "https://example.invalid/fictional-widget" --id proj-example
python -m arena_orchestrator project-select proj-example
python -m arena_orchestrator new-mission --id mission-example
python -m arena_orchestrator prompt          # промпт Reviewer: скопировать в сессию
python -m arena_orchestrator apply --file examples/mission_proposal.json
python -m arena_orchestrator prompt          # промпт Executor для card-1
python -m arena_orchestrator apply --file examples/executor_result.json
python -m arena_orchestrator prompt          # промпт Auditor (только чтение)
python -m arena_orchestrator apply --file examples/auditor_result.json
python -m arena_orchestrator prompt          # итоговая приёмка Reviewer
python -m arena_orchestrator apply --file examples/final_acceptance.json
python -m arena_orchestrator status          # stage: completed, активной миссии нет
```

Ответ можно подать и через stdin: `python -m arena_orchestrator apply < result.json`.
Другие команды: `project-list`, `project-show`, `pause`, `resume`,
`history`, `status`, `prompt`, `apply --json '<...>'`.

## Что программа пока НЕ проверяет

- **Не подтверждает существование коммита или его содержимое.** Проверка
  SHA — только синтаксическая (40 hex-символов) и сравнение значения,
  переданного аудитору, со значением в ответе аудитора. Реальную проверку
  делает человек и независимый Auditor.
- **Не доказывает личность агента, независимость аудитора или
  фактическое выполнение проверок.** Метка чата и JSON — самопровозглашённые
  данные.
- Не проверяет тесты/CI, не обращается к GitHub и не выполняет команды
  из ответов агентов.
- Ограничения: CLI только, без GUI и автокопирования; адрес репозитория
  проверяется только на непустоту; цикл разъяснений Reviewer ↔ Auditor не
  ограничен отдельно от трёх попыток карточки (владелец может поставить
  паузу и вмешаться); защита от одновременных операций — блокировка
  SQLite (`BEGIN IMMEDIATE`) с безопасным отказом при занятой базе, а не
  распределённая блокировка.
