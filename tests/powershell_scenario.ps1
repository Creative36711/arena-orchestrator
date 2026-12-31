<#
Сценарий владельца в PowerShell: временная база и вымышленные данные, обычная база не затрагивается.

    powershell -NoProfile -ExecutionPolicy Bypass -File tests\powershell_scenario.ps1
    pwsh -NoProfile -File tests\powershell_scenario.ps1

Первая команда запускает Windows PowerShell 5.1, вторая — PowerShell 7. С параметром -Clipboard
сценарий проверяет и команды README для буфера обмена; то, что в буфере было, пропадёт.

Этот файл хранится в UTF-8 с BOM: без BOM версия 5.1 прочитает кириллицу неверно.
#>
param([switch]$Clipboard)

$ErrorActionPreference = 'Stop'
$project = 'Żółw и ёж'
$summary = 'Готово: «ёлочки», "кавычки", Żółć'
$rejected = '1' * 40
$sha = '2' * 40
$leak = 'Токен «źródło» пишется в лог: app.py'
$said = 'Токен «źródło» отозван, в журнале сервиса его нет'
$met = @(@{ criterion = 1; result = 'met'; basis = 'Проверено запуском' })
# Отчёт верно описывает дефект кода: проверка текста проходит, но закрыть проблему может только проверка кода.
$answers = @(
    @{
        goal = "Виджет для проекта «$project»"
        cards = @(
            @{
                id = 'report'; title = 'Отчёт'; description = 'Описать журнал'
                criteria = @('Отчёт полный'); code_change = $false
            },
            @{
                id = 'fix'; title = 'Приветствие'; description = 'Добавить greet()'
                criteria = @('greet() возвращает «Привет, ёж»'); code_change = $true
            }
        )
        tool_feedback = @(
            @{
                tool = 'file-bridge'; version = '1.2.3'
                expected = 'Вымышленный ожидаемый результат'
                actual = 'Другой вымышленный фактический результат'
                basis = 'Только вымышленный локальный пример, без секретов'
                severity = 'wish'
            }
        )
    },
    @{ summary = $summary; result_text = "Отчёт:`n$leak" },
    @{
        verdict = 'pass'; criteria_results = $met; remarks = @(); clarification_question = $null
        critical_security_issues = @(@{ description = $leak; concerns = 'code' })
    },
    @{ summary = $summary; files_changed = @('app.py'); sha = $rejected; branch = 'work'; pushed = $true },
    @{
        sha = $rejected; verdict = 'rework'; criteria_results = $met; remarks = @('Токен «źródło» всё ещё в логе')
        blocking_findings = @(@{
            id = 'finding-1'; file = 'app.py'
            symptom = 'Токен «źródło» всё ещё в логе'
            failing_check = 'Поиск токена в логе сервиса по-прежнему находит совпадение'
            required_fix = 'Убрать запись с токеном из лога и повторить проверку'
        })
        clarification_question = $null; critical_security_issues = @(); resolved_security_issues = @()
    },
    @{ summary = $summary; files_changed = @('app.py'); sha = $sha; branch = 'work'; pushed = $true },
    @{
        sha = $sha; unavailable_commits = @($rejected); verdict = 'pass'; criteria_results = $met; remarks = @()
        clarification_question = $null; critical_security_issues = @()
        resolved_remarks = @(@{ id = 'remark-1'; basis = 'В логе пусто' })
        resolved_security_issues = @(@{ id = 'sec-1'; basis = 'Запустил, токена «źródło» в логе нет' })
    },
    @{
        decision = 'accept'
        card_reviews = @(
            @{ card_id = 'report'; result = 'confirmed'; basis = 'Сверен с кодом' },
            @{ card_id = 'fix'; result = 'confirmed'; basis = 'Проверен diff' }
        )
        remarks = @(); critical_security_issues = @()
    }
)
$stages = 'awaiting_executor', 'awaiting_auditor', 'awaiting_executor', 'awaiting_auditor', 'awaiting_executor',
    'awaiting_auditor', 'awaiting_final_acceptance', 'completed'

function Invoke-Orchestrator([string[]]$Arguments, [int]$Code = 0) {
    $output = & python -m arena_orchestrator $Arguments
    if ($LASTEXITCODE -ne $Code) { throw "Код выхода $LASTEXITCODE, а ожидался ${Code}: $Arguments" }
    $output -join "`n"
}

function Confirm-That([bool]$Condition, [string]$What) {
    if (-not $Condition) { throw "Не подтвердилось: $What" }
    Write-Host "  да: $What"
}

function Get-State {
    (Invoke-Orchestrator 'status', '--project', 'proj-ps') + (Invoke-Orchestrator 'history', '--project', 'proj-ps')
}

function Save-Answer([string]$PromptFile, [string]$AnswerFile, [hashtable]$Values) {
    # Владелец передаёт агенту текст промпта, а заполненный шаблон из его ответа сохраняет в файл.
    $prompt = Get-Content -Raw -Encoding UTF8 $PromptFile
    if ($Clipboard) {
        Get-Content -Raw -Encoding UTF8 $PromptFile | Set-Clipboard
        Confirm-That ($prompt.Equals((Get-Clipboard -Raw))) 'промпт прошёл через буфер обмена без искажений'
    }
    $answer = [regex]::Match($prompt, '(?ms)^\{.*^\}').Value | ConvertFrom-Json
    foreach ($field in $Values.Keys) {
        if ($answer.PSObject.Properties[$field]) { $answer.$field = $Values[$field] }
        else { $answer | Add-Member -NotePropertyName $field -NotePropertyValue $Values[$field] }
    }
    $json = $answer | ConvertTo-Json -Depth 5
    if ($Clipboard) {
        Set-Clipboard $json
        Get-Clipboard -Raw | Set-Content -Encoding UTF8 $AnswerFile
    } else {
        $json | Set-Content -Encoding UTF8 $AnswerFile
    }
}

$work = Join-Path ([IO.Path]::GetTempPath()) "orch-тест $project $PID"
$databaseBefore = $env:ORCHESTRATOR_DB
$encodingBefore = [Console]::OutputEncoding
$failed = $false
Push-Location (Split-Path $PSScriptRoot)
try {
    [Console]::OutputEncoding = New-Object Text.UTF8Encoding $false  # программа всегда пишет UTF-8
    $version = $PSVersionTable.PSVersion
    $system = (Get-CimInstance Win32_OperatingSystem).Caption + ' ' + [Environment]::OSVersion.Version
    $about = "$system, PowerShell $version $($PSVersionTable.PSEdition), $(& python --version)"
    Write-Host $about
    $null = New-Item -ItemType Directory $work
    $env:ORCHESTRATOR_DB = Join-Path $work 'база.db'

    $null = Invoke-Orchestrator 'init'
    Confirm-That (Test-Path $env:ORCHESTRATOR_DB) "база создана: $env:ORCHESTRATOR_DB"
    $repo = 'https://example.invalid/fictional-widget'
    $null = Invoke-Orchestrator 'project-create', '--id', 'proj-ps', '--name', $project, '--repo', $repo
    $goal = 'Виджет с приветствием "Żółw и ёж"'
    $goalFile = Join-Path $work 'цель.txt'
    $goal | Set-Content -Encoding UTF8 $goalFile
    $base = 'b0' * 20
    $null = Invoke-Orchestrator 'new-mission', '--project', 'proj-ps', '--goal-file', $goalFile, '--base-sha', $base

    for ($i = 0; $i -lt $answers.Count; $i++) {
        if ($i -eq 1) {
            $labeled = Invoke-Orchestrator 'label-set', '--project', 'proj-ps', '--role', 'executor', '--label', 'PS-EXE-01', '--attempt', '1' | ConvertFrom-Json
            Confirm-That ($labeled.label -eq 'PS-EXE-01' -and $labeled.role -eq 'executor' -and $labeled.attempt -eq 1) 'метка сессии назначена с привязкой к роли и попытке'
            $labeledStatus = Invoke-Orchestrator 'status', '--project', 'proj-ps' | ConvertFrom-Json
            Confirm-That ($labeledStatus.mission.session_label.label -eq 'PS-EXE-01' -and @($labeledStatus.session_labels)[0].label -eq 'PS-EXE-01') 'метка видна в status'
            $foundLabel = Invoke-Orchestrator 'label-show', '--project', 'proj-ps', '--label', 'ps-exe-01' | ConvertFrom-Json
            Confirm-That ($foundLabel.session_label.label -eq 'PS-EXE-01') 'label-show находит метку без учёта регистра'
            $null = Invoke-Orchestrator 'label-set', '--project', 'proj-ps', '--role', 'executor', '--label', 'PS-EXE-01' -Code 2
        }
        $promptFile = Join-Path $work "промпт-$($i + 1).txt"
        $answerFile = Join-Path $work "ответ-$($i + 1).json"
        $null = Invoke-Orchestrator 'prompt', '--project', 'proj-ps', '--out', $promptFile
        $prompt = Get-Content -Raw $promptFile  # без -Encoding: кодировку PowerShell узнаёт сама
        Confirm-That ($prompt.Contains($project) -and $prompt.Contains($goal)) "промпт $($i + 1): кириллица цела"
        if ($i -eq 1) {
            Confirm-That ($prompt.Contains('Session label: PS-EXE-01') -and $prompt.Contains('never replaces step_id')) 'метка видна в промпте и помечена как справочная'
        }
        $null = Invoke-Orchestrator 'prompt', '--project', 'proj-ps', '--out', $promptFile -Code 2
        Confirm-That ($prompt.Equals((Get-Content -Raw $promptFile))) 'готовый файл не перезаписан'
        if ($i -in 4, 6) { Confirm-That ($prompt.Contains($said)) 'аудитор видит пояснение владельца' }

        Save-Answer $promptFile $answerFile $answers[$i]
        $result = Invoke-Orchestrator 'apply', '--file', $answerFile | ConvertFrom-Json
        Confirm-That ($result.applied -and $result.stage -eq $stages[$i]) "ответ $($i + 1) принят: $($stages[$i])"
        $state = Get-State
        $result = Invoke-Orchestrator 'apply', '--file', $answerFile | ConvertFrom-Json
        Confirm-That ($result.duplicate -and -not $result.applied) 'тот же ответ ещё раз — распознанный повтор'
        Confirm-That ($state.Equals((Get-State))) 'повтор не изменил состояние'

        if ($i -eq 0) {
            $feedback = Invoke-Orchestrator 'feedback-list', '--project', 'proj-ps', '--tool', 'file-bridge' | ConvertFrom-Json
            Confirm-That (@($feedback.items).Count -eq 1) 'feedback-list находит вымышленное наблюдение'
            $feedbackId = $feedback.items[0].id
            $shownFeedback = Invoke-Orchestrator 'feedback-show', '--project', 'proj-ps', '--feedback', $feedbackId | ConvertFrom-Json
            Confirm-That ($shownFeedback.tool -eq 'file-bridge') 'feedback-show сохраняет имя инструмента'
            $null = Invoke-Orchestrator 'feedback-triage', '--project', 'proj-ps', '--feedback', $feedbackId, '--decision', 'resolved', '--basis', 'fictional owner basis'
            $exportFile = Join-Path $work 'feedback-public.json'
            $null = Invoke-Orchestrator 'feedback-export', '--project', 'proj-ps', '--out', $exportFile -Code 2
            Confirm-That (-not (Test-Path $exportFile)) 'export без ручного подтверждения ничего не создаёт'
            $null = Invoke-Orchestrator 'feedback-export', '--project', 'proj-ps', '--out', $exportFile, '--confirm-reviewed'
            Confirm-That (Test-Path $exportFile) 'явный локальный export создаёт JSON'
            Confirm-That ((Get-Content -Raw $exportFile).Contains('manual_review_required')) 'export напоминает о ручной проверке'
        }

        if ($i -eq 2) {
            $issue = @((Invoke-Orchestrator 'status', '--project', 'proj-ps' | ConvertFrom-Json).security_issues)[0]
            Confirm-That ($issue.status -eq 'open') 'текст принят, но проблема в коде осталась открытой'
            Confirm-That ($leak.Equals($issue.description)) 'описание проблемы сохранено дословно'
            $null = Invoke-Orchestrator 'pause', '--project', 'proj-ps'
            $null = Invoke-Orchestrator 'prompt', '--project', 'proj-ps' -Code 2
            $null = Invoke-Orchestrator 'resume', '--project', 'proj-ps'
            $words = '--project', 'proj-ps', '--issue', 'sec-1', '--reason', $said
            $null = Invoke-Orchestrator (@('issue-type', '--concerns', 'code') + $words) -Code 2
            $issue = Invoke-Orchestrator (@('issue-explain') + $words) | ConvertFrom-Json
            Confirm-That ($said.Equals($issue.owner_explanation)) 'пояснение владельца сохранено дословно'
            Confirm-That ($issue.status -eq 'open') 'само по себе оно проблему не закрыло'
            Confirm-That ($issue.concerns_set_by.StartsWith('агент')) 'и не подтвердило тип, который назвал агент'
        }
    }

    # От этих двух путей README отговаривает: версия 5.1 портит в них ответ, и программа обязана отказать.
    $code = if ($version.Major -lt 6) { 2 } else { 0 }
    $json = Get-Content -Raw -Encoding UTF8 $answerFile
    $null = $json | & python -m arena_orchestrator apply
    Confirm-That ($LASTEXITCODE -eq $code) "ответ через конвейер: код $code"
    $null = & python -m arena_orchestrator apply --json $json
    Confirm-That ($LASTEXITCODE -eq $code) "ответ через --json: код $code"
    Confirm-That ($state.Equals((Get-State))) 'состояние прежнее'

    $status = Invoke-Orchestrator 'status', '--project', 'proj-ps' | ConvertFrom-Json
    Confirm-That ($project.Equals($status.project.name)) 'название проекта сохранено дословно'
    Confirm-That ($status.mission.status -eq 'completed') 'миссия завершена'
    Confirm-That ($status.mission.result_sha -eq $sha) 'итоговый SHA верный'
    $issue = @($status.security_issues)[0]
    Confirm-That ($issue.status -eq 'closed' -and $issue.closed_sha -eq $sha) 'проблема закрыта на точном SHA кода'
    Confirm-That ($null -eq $status.mission.session_label -and @($status.session_labels)[0].label -eq 'PS-EXE-01') 'метка сохранена на закрытом шаге и не перенеслась на следующий'

    # Историю проблемы владелец передаёт аудитору файлом: без объяснений исполнителя, но с пометкой о них.
    $issueFile = Join-Path $work 'проблема sec-1.json'
    $history = 'history', '--project', 'proj-ps', '--issue', 'sec-1'
    $null = Invoke-Orchestrator ($history + '--for-auditor', '--out', $issueFile)
    $text = Get-Content -Raw $issueFile  # без -Encoding: кодировку PowerShell узнаёт сама
    Confirm-That ($text.Contains($leak) -and $text.Contains('hidden_from_auditor')) 'история проблемы: кириллица цела'
    Confirm-That (-not $text.Contains('ёлочки')) 'объяснений исполнителя в ней нет'
    Confirm-That ((Invoke-Orchestrator $history).Contains('ёлочки')) 'владельцу исходный ответ доступен'

    $events = Invoke-Orchestrator 'history', '--project', 'proj-ps' | ConvertFrom-Json
    $saved = @($events | ForEach-Object { $_ } | Where-Object { $_.answer } | ForEach-Object { $_.answer })
    Confirm-That ($saved.Count -eq $answers.Count) "в истории ответов: $($saved.Count)"
    $executor = @($saved | Where-Object { $_.type -eq 'executor_result' })
    Confirm-That ($executor.Count -eq 3 -and $summary.Equals($executor[0].summary)) 'текст ответа сохранён дословно'

    Write-Host "Сценарий пройден. $about"
    if ($env:GITHUB_ACTIONS) { Write-Host "::notice title=Сценарий PowerShell пройден::$about" }
} catch {
    $failed = $true
    $problem = "$about`n$_`n$($_.ScriptStackTrace)"
    Write-Host "Сценарий не пройден. $problem`nФайлы для разбора: $work"
    $problem = $problem -replace "`r?`n", '%0A'
    if ($env:GITHUB_ACTIONS) { Write-Host "::error title=Сценарий PowerShell не пройден::$problem" }
} finally {
    Pop-Location
    $env:ORCHESTRATOR_DB = $databaseBefore
    [Console]::OutputEncoding = $encodingBefore
}
if ($failed) { exit 1 }
Remove-Item -Recurse $work -ErrorAction Continue  # занятый кем-то файл не отменяет результат
exit 0
