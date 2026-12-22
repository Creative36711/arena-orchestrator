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
$sha = '1' * 40
$answers = @(
    @{
        goal = "Виджет для проекта «$project»"
        cards = @(@{
            id = 'card-1'; title = 'Приветствие'; description = 'Добавить greet()'
            criteria = @('greet() возвращает «Привет, ёж»'); code_change = $true
        })
    },
    @{ summary = $summary; files_changed = @('widget.py'); sha = $sha; branch = 'work'; pushed = $true },
    @{
        sha = $sha; verdict = 'pass'
        criteria_results = @(@{ criterion = 1; result = 'met'; basis = 'Тест прошёл' })
        remarks = @(); clarification_question = $null; critical_security_issues = @()
    },
    @{
        decision = 'accept'
        card_reviews = @(@{ card_id = 'card-1'; result = 'confirmed'; basis = 'Проверен diff' })
        remarks = @(); critical_security_issues = @()
    }
)
$stages = 'awaiting_executor', 'awaiting_auditor', 'awaiting_final_acceptance', 'completed'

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
    foreach ($field in $Values.Keys) { $answer.$field = $Values[$field] }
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
        $promptFile = Join-Path $work "промпт-$($i + 1).txt"
        $answerFile = Join-Path $work "ответ-$($i + 1).json"
        $null = Invoke-Orchestrator 'prompt', '--project', 'proj-ps', '--out', $promptFile
        $prompt = Get-Content -Raw $promptFile  # без -Encoding: кодировку PowerShell узнаёт сама
        Confirm-That ($prompt.Contains($project) -and $prompt.Contains($goal)) "промпт $($i + 1): кириллица цела"
        $null = Invoke-Orchestrator 'prompt', '--project', 'proj-ps', '--out', $promptFile -Code 2
        Confirm-That ($prompt.Equals((Get-Content -Raw $promptFile))) 'готовый файл не перезаписан'

        Save-Answer $promptFile $answerFile $answers[$i]
        $result = Invoke-Orchestrator 'apply', '--file', $answerFile | ConvertFrom-Json
        Confirm-That ($result.applied -and $result.stage -eq $stages[$i]) "ответ $($i + 1) принят: $($stages[$i])"
        $state = Get-State
        $result = Invoke-Orchestrator 'apply', '--file', $answerFile | ConvertFrom-Json
        Confirm-That ($result.duplicate -and -not $result.applied) 'тот же ответ ещё раз — распознанный повтор'
        Confirm-That ($state.Equals((Get-State))) 'повтор не изменил состояние'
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
    $events = Invoke-Orchestrator 'history', '--project', 'proj-ps' | ConvertFrom-Json
    $saved = @($events | ForEach-Object { $_ } | Where-Object { $_.answer } | ForEach-Object { $_.answer })
    Confirm-That ($saved.Count -eq $answers.Count) "в истории ответов: $($saved.Count)"
    $executor = $saved | Where-Object { $_.type -eq 'executor_result' }
    Confirm-That ($summary.Equals($executor.summary)) 'текст ответа сохранён дословно'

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
