param(
    [switch]$KeepData
)
$ErrorActionPreference = "Stop"
$agentHome = Join-Path $env:LOCALAPPDATA "GuiAgent"
$exe = Join-Path $agentHome "app\gui-agent.exe"

if (Test-Path $exe) {
    try { & $exe --uninstall } catch { Write-Warning "移除自启失败：$($_.Exception.Message)" }
}
Get-Process gui-agent -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 300

if (-not $KeepData -and (Test-Path $agentHome)) {
    Remove-Item -Recurse -Force (Join-Path $agentHome "app")
    Remove-Item -Force (Join-Path $agentHome "gui-agent-launch.vbs") -ErrorAction SilentlyContinue
}
Write-Host "已卸载（保留数据：$KeepData）。"
