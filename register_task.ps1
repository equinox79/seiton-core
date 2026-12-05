# Seiton-core の定期実行を、タスクスケジューラーに登録／解除する。
#   .\register_task.ps1 -DryRun                      登録する内容を表示するだけ（何も登録しない）
#   .\register_task.ps1                              毎日 09:00 に、ダウンロードを対象にして登録する
#   .\register_task.ps1 -At 21:30 -Target D:\Inbox   時刻や対象を変える
#   .\register_task.ps1 -Target "$env:USERPROFILE\Downloads","$env:USERPROFILE\Desktop"   複数の対象（デスクトップはショートカットと直下のフォルダを動かさない）
#   .\register_task.ps1 -Unregister                  登録を解除する
#
# 実行するのは `seiton run`（plan → dry-run → HTMLレポート）だけで、**ファイルは動かさない**。
# 結果は out\latest.html（%LOCALAPPDATA%\Seiton-core\out、clone 時はリポジトリ直下の out）。
# Ollama が止まっているときは何もせず終了し、理由を out\last_run.json と latest.html に残す。
# ログオン中のユーザーとして動かす（パスワードを預けない）。実行時にコンソールが一瞬開く。
param(
    [string]$Name = "Seiton-core",
    [string]$At = "09:00",
    [string[]]$Target = @(Join-Path $env:USERPROFILE "Downloads"),
    [string]$Model,                       # 省略: config の先頭のモデル
    [string]$Exe,                         # 省略: dist\seiton.exe があればそれ、無ければ python organize.py
    [switch]$AllowCloud,                  # クラウドのモデルを使うとき。対話の確認ができないので、送る内容を確かめてから付ける
    [switch]$Unregister,
    [switch]$DryRun
)
$ErrorActionPreference = "Stop"
$repo = $PSScriptRoot

if ($Unregister) {
    if (-not (Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue)) { Write-Host "タスク '$Name' は登録されていません。"; return }
    if ($DryRun) { Write-Host "[DryRun] タスク '$Name' を解除します。"; return }
    Unregister-ScheduledTask -TaskName $Name -Confirm:$false
    Write-Host "タスク '$Name' を解除しました。"
    return
}

if (-not $Exe) {
    $built = Join-Path $repo "dist\seiton.exe"
    if (Test-Path $built) { $Exe = $built }
}
# 古い exe（run を知らない）を毎日動かしてしまわないよう、対応しているか確かめる
if ($Exe) {
    $prev = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    & $Exe run --help *> $null
    $ok = ($LASTEXITCODE -eq 0)
    $ErrorActionPreference = $prev
    if (-not $ok) { throw "$Exe は run に対応していません。.\build_exe.ps1 で作り直すか、-Exe で別の exe を指定してください" }
}
$runArgs = "run --target " + (($Target | ForEach-Object { "`"$_`"" }) -join " ")
if ($Model) { $runArgs += " --model `"$Model`"" }
if ($AllowCloud) { $runArgs += " --allow-cloud" }
if ($Exe) {
    $execute = $Exe
    $argument = $runArgs
} else {
    $python = (Get-Command python -ErrorAction Stop).Source
    $execute = $python
    $argument = "`"$(Join-Path $repo 'organize.py')`" $runArgs"
}
if (-not ($At -match '^\d{1,2}:\d{2}$')) { throw "-At は HH:mm の形で指定してください（例: 09:00）" }
foreach ($t in $Target) { if (-not (Test-Path $t)) { Write-Warning "対象フォルダが見つかりません: $t（実行時にエラーとして記録されます）" } }

$action = New-ScheduledTaskAction -Execute $execute -Argument $argument -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -Daily -At $At
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2)
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited

Write-Host "タスク名      : $Name"
Write-Host "実行          : $execute $argument"
Write-Host "作業フォルダ  : $repo"
Write-Host "スケジュール  : 毎日 $At（PC が止まっていた場合は、起動後に実行）"
Write-Host "実行ユーザー  : $($principal.UserId)（ログオン中のみ、通常の権限）"
Write-Host "動作          : plan → dry-run → HTMLレポート。ファイルは動かさない"
if ($DryRun) { Write-Host "[DryRun] 登録はしていません。"; return }

Register-ScheduledTask -TaskName $Name -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
    -Description "Seiton-core: 指定フォルダの整理計画とレポートを作る（ファイルは動かさない）" -Force | Out-Null
Write-Host "登録しました。今すぐ試すには: Start-ScheduledTask -TaskName '$Name'"