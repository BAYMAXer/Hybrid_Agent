param(
    [string]$Source = "",
    [int]$Port = 8791,
    [string]$Settings = "",
    [switch]$Start,
    [switch]$Check
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
if (-not $Source) { $Source = Join-Path $root "dist\gui-agent" }
if (-not (Test-Path (Join-Path $Source "gui-agent.exe"))) {
    throw "找不到 $Source\gui-agent.exe，请先运行 packaging\build.ps1"
}

$agentHome = Join-Path $env:LOCALAPPDATA "GuiAgent"
$target = Join-Path $agentHome "app"
New-Item -ItemType Directory -Force -Path $agentHome | Out-Null

Write-Host "==> 停止正在运行的 gui-agent"
Get-Process gui-agent -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 300

Write-Host "==> 安装到 $target"
New-Item -ItemType Directory -Force -Path $target | Out-Null
& robocopy $Source $target /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy 失败：$LASTEXITCODE" }

$settingsPath = Join-Path $agentHome "settings.json"
if ($Settings) {
    Copy-Item $Settings $settingsPath -Force
} elseif (-not (Test-Path $settingsPath)) {
    Copy-Item (Join-Path $PSScriptRoot "settings.example.json") $settingsPath
    Write-Host "==> 已生成配置模板：$settingsPath（请填入 BAGENT_* 凭证）"
}

$exe = Join-Path $target "gui-agent.exe"
Write-Host "==> 写入开机自启"
& $exe --install --port $Port

if ($Check) {
    Write-Host "==> 安装自检"
    & $exe --self-check --settings $settingsPath
}

if ($Start) {
    Write-Host "==> 立即启动常驻服务"
    $launcher = Join-Path $agentHome "gui-agent-launch.vbs"
    Start-Process -FilePath "wscript.exe" -ArgumentList "//B", "//Nologo", "`"$launcher`""
    Start-Sleep -Seconds 2
    & $exe --status --port $Port
}

Write-Host ""
Write-Host "安装完成。"
Write-Host "  配置：$settingsPath"
Write-Host "  MCP ：http://127.0.0.1:$Port/mcp"
Write-Host "  自检：& `"$exe`" --status --port $Port"
