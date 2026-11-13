$ErrorActionPreference = 'Stop'

# Reset the force-install policy so Chrome drops the stale record and re-installs the version advertised by update.xml.
$p = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host '[i] Requesting administrator privileges (click Yes on UAC)...'
    Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $PSCommandPath + '"')
    exit
}

$id = 'cmipmgkpmmdgipefgnhjcjgihblipfhg'
$url = 'http://127.0.0.1:17902/extension/update.xml'
$chrome = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
$keyX64 = 'HKLM:\SOFTWARE\Policies\Google\Chrome\ExtensionInstallForcelist'
$keyX86 = 'HKLM:\SOFTWARE\WOW6432Node\Policies\Google\Chrome\ExtensionInstallForcelist'
$keyEdge = 'HKLM:\SOFTWARE\Policies\Microsoft\Edge\ExtensionInstallForcelist'
$extDir = Join-Path $env:LOCALAPPDATA ('Google\Chrome\User Data\Default\Extensions\' + $id)

function Stop-Browsers {
    Get-Process chrome, msedge -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 4
}

function Stop-Forcelist {
    foreach ($k in @($keyX64, $keyX86, $keyEdge)) {
        if (-not (Test-Path $k)) { continue }
        $props = Get-ItemProperty -Path $k
        foreach ($n in @($props.PSObject.Properties.Name)) {
            if ($n -like 'PS*') { continue }
            if ([string]$props.$n -like ($id + ';*')) {
                Remove-ItemProperty -Path $k -Name $n -Force
                Write-Host ('    removed ' + $k + ' -> ' + $n)
            }
        }
    }
}

function Add-Forcelist {
    foreach ($k in @($keyX64, $keyX86)) {
        if (-not (Test-Path $k)) { New-Item -Path $k -Force | Out-Null }
        New-ItemProperty -Path $k -Name '101' -Value ($id + ';' + $url) -PropertyType String -Force | Out-Null
        Write-Host ('    wrote ' + $k)
    }
}

Write-Host '== 1/5 stop browsers =='
Stop-Browsers

Write-Host '== 2/5 remove force-install policy =='
Stop-Forcelist

Write-Host '== 3/5 start Chrome to let it drop the stale record (18s) =='
Start-Process $chrome 'about:blank'
Start-Sleep -Seconds 18
Stop-Browsers

Write-Host '== 4/5 restore policy (points to the update source) =='
Add-Forcelist

Write-Host '== 5/5 check MCP, then start Chrome and wait for install =='
try {
    Invoke-RestMethod -Uri 'http://127.0.0.1:17902/health' -TimeoutSec 3 | Out-Null
    Write-Host '    MCP is online'
} catch {
    Write-Host '[!!] MCP is offline: open GTS first (or connect the MCP client), then re-run this script.'
    Read-Host 'Press Enter to exit'
    exit
}
if (Test-Path $extDir) { Remove-Item -LiteralPath $extDir -Recurse -Force -ErrorAction SilentlyContinue }
Start-Process $chrome 'about:blank'
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 5
    if (Test-Path $extDir) { break }
}
Write-Host ''
if (Test-Path $extDir) {
    Write-Host 'Installed version:'
    Get-ChildItem -LiteralPath $extDir -Directory | ForEach-Object { Write-Host ('    ' + $_.Name) }
} else {
    Write-Host 'Still not installed. Open chrome://extensions, enable Developer mode, click Update;'
    Write-Host 'or drag dist\browser-agent-0.16.10.crx into chrome://extensions.'
}
Read-Host 'Press Enter to exit'
