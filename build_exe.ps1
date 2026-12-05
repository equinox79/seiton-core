# seiton.exe（1ファイル）を作って、動作確認まで行う。出力: dist\seiton.exe
#   .\build_exe.ps1                    ビルド＋動作確認
#   .\build_exe.ps1 -NoTest            ビルドだけ
#   .\build_exe.ps1 -BuildDir D:\tmp   作業場所を変える（既定: %TEMP%\seiton-build）
#
# ビルド専用の仮想環境（pyinstaller と、pypdf・pypdfium2・Pillow だけ。PyMuPDF は入れない）で作る。普段使いの Python に torch などが
# 入っていると、PyInstaller がそれを拾って exe が数GBになるため。仮想環境と作業ファイルは
# BuildDir に置くので、リポジトリのドライブをほとんど使わない。
param([switch]$NoTest, [string]$BuildDir = (Join-Path ([IO.Path]::GetTempPath()) "seiton-build"))
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$venv = Join-Path $BuildDir "venv"
$py = Join-Path $venv "Scripts\python.exe"
if (-not (Test-Path $py)) {
    New-Item -ItemType Directory -Force $BuildDir | Out-Null
    python -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw "仮想環境を作れませんでした" }
}
& $py -m pip install -q --disable-pip-version-check -e ".[exe]"
if ($LASTEXITCODE -ne 0) { throw "依存のインストールに失敗しました" }

$work = Join-Path $BuildDir "work"
$out = Join-Path $BuildDir "out"
& $py -m PyInstaller --noconfirm --clean --workpath $work --distpath $out seiton.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller が失敗しました" }
New-Item -ItemType Directory -Force (Join-Path $PSScriptRoot "dist") | Out-Null
$exe = Join-Path $PSScriptRoot "dist\seiton.exe"
Copy-Item (Join-Path $out "seiton.exe") $exe -Force
Write-Host ("seiton.exe: {0:N1} MB  ({1})" -f ((Get-Item $exe).Length / 1MB), $exe)
if ($NoTest) { return }

# 動作確認: 別の場所から、Ollama なし（mock）で計画JSONを作る。リポジトリのファイルに頼っていないことも確かめる。
$check = Join-Path ([IO.Path]::GetTempPath()) ("seiton_exe_check_" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path "$check\dl", "$check\home" | Out-Null
try {
    Set-Content "$check\dl\請求書_2024.txt" "請求書 2024-01-05 保険料 契約" -Encoding utf8
    $env:SEITON_HOME = "$check\home"
    Push-Location $check
    & $exe --version
    if ($LASTEXITCODE -ne 0) { throw "--version が失敗しました" }
    # 進捗は標準エラーに出る。Windows PowerShell 5.1 は Stop のままだと標準エラーを例外にするので、ここだけ緩める
    $ErrorActionPreference = "Continue"
    $json = & $exe plan --model mock --target "$check\dl" --json - 2>$null
    $code = $LASTEXITCODE
    $ErrorActionPreference = "Stop"
    if ($code -ne 0) { throw "plan が失敗しました（終了コード $code）" }
    $plan = $json | ConvertFrom-Json
    if ($plan.summary.total -ne 1) { throw "計画JSONが想定と違います" }
    # 定期実行用の run（ファイルは動かさず、out\latest.html と last_run.json を残す）
    $ErrorActionPreference = "Continue"
    $rj = & $exe run --model mock --target "$check\dl" --json 2>$null
    $code = $LASTEXITCODE
    $ErrorActionPreference = "Stop"
    if ($code -ne 0 -or ($rj | ConvertFrom-Json).status -ne "ok") { throw "run が失敗しました（終了コード $code）" }
    if (-not (Test-Path "$check\home\out\latest.html")) { throw "run の結果ページ（latest.html）がありません" }
    if (@(Get-ChildItem "$check\dl" -File).Count -ne 1) { throw "run が対象フォルダのファイルを変えました" }
    if (-not (Test-Path "$check\home\out")) { throw "出力が SEITON_HOME\out に出ていません" }
    Write-Host "動作確認 OK（plan --json - と run。出力は SEITON_HOME\out）"
} finally {
    Pop-Location
    Remove-Item Env:SEITON_HOME -ErrorAction SilentlyContinue
    Remove-Item -Recurse -Force $check -ErrorAction SilentlyContinue
}