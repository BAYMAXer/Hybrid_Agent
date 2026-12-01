param(
    [string]$Python = "python"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    Write-Host "==> 使用 $Python 打包 gui-agent.exe（onedir）"
    & $Python -m PyInstaller --noconfirm --clean "packaging\gui_agent.spec"
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 失败：$LASTEXITCODE" }
    $exe = Join-Path $root "dist\gui-agent\gui-agent.exe"
    if (-not (Test-Path $exe)) { throw "没有生成 $exe" }
    Write-Host "==> 构建完成：$exe"
    & $exe --version
} finally {
    Pop-Location
}
