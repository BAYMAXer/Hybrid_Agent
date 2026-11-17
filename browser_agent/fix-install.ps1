$ErrorActionPreference = 'Stop'
$log = Join-Path $env:TEMP 'fix-install.log'
function Log($m) {
    $line = (Get-Date -Format 'HH:mm:ss') + ' ' + $m
    Write-Host $line
    Add-Content -LiteralPath $log -Value $line -Encoding UTF8
}

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host '[i] Requesting administrator privileges (click Yes on UAC)...'
    Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-NoExit', '-File', ('"' + $PSCommandPath + '"')
    exit
}

$id = 'cmipmgkpmmdgipefgnhjcjgihblipfhg'
$url = 'http://127.0.0.1:17902/extension/update.xml'
$chromeCandidates = @(
    'C:\Program Files\Google\Chrome\Application\chrome.exe',
    'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
    (Join-Path $env:LOCALAPPDATA 'Google\Chrome\Application\chrome.exe')
)
$keys = @(
    'HKLM:\SOFTWARE\Policies\Google\Chrome\ExtensionInstallForcelist',
    'HKLM:\SOFTWARE\WOW6432Node\Policies\Google\Chrome\ExtensionInstallForcelist'
)
$extDir = Join-Path $env:LOCALAPPDATA ('Google\Chrome\User Data\Default\Extensions\' + $id)

function Remove-Forcelist {
    foreach ($k in $keys) {
        if (-not (Test-Path $k)) { continue }
        $props = Get-ItemProperty -Path $k
        foreach ($n in @($props.PSObject.Properties.Name)) {
            if ($n -like 'PS*') { continue }
            if ([string]$props.$n -like ($id + ';*')) {
                Remove-ItemProperty -Path $k -Name $n -Force
                Log ('    removed ' + $k + ' / ' + $n)
            }
        }
    }
}

function Add-Forcelist {
    foreach ($k in $keys) {
        if (-not (Test-Path $k)) { New-Item -Path $k -Force | Out-Null }
        New-ItemProperty -Path $k -Name '101' -Value ($id + ';' + $url) -PropertyType String -Force | Out-Null
    }
    $check = (Get-ItemProperty -Path $keys[0] -ErrorAction SilentlyContinue).'101'
    Log ('    policy = ' + $check)
}

function Stop-Chrome {
    Get-Process chrome -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 3
}

function Find-Chrome {
    foreach ($c in $chromeCandidates) { if (Test-Path $c) { return $c } }
    return $null
}

function Test-Mcp {
    $xml = & curl.exe -s --max-time 4 $url
    if (-not $xml) { return $false }
    return ((($xml -join ' ') -replace '\s+', ' ') -match 'browser-agent-0\.\d+\.\d+\.crx')
}

function Start-Holder {
    $cfgPath = Join-Path $env:APPDATA 'gts-network-agent-electron\sdk_config\.agent-sdk\mcp_config.json'
    if (-not (Test-Path $cfgPath)) { Log '    [!] mcp_config.json not found'; return $false }
    $cfg = Get-Content -LiteralPath $cfgPath -Raw | ConvertFrom-Json
    $entry = $cfg.mcpServers.'browser-agent'
    $mjs = @($entry.args)[0]
    if (-not (Test-Path $mjs)) { Log ('    [!] mcp.mjs not found: ' + $mjs); return $false }
    $nodeExe = 'D:\Program\GTS-Network-Agent\resources\node_runtime\node.exe'
    if (-not (Test-Path $nodeExe)) { $nodeExe = 'node.exe' }
    $batLines = @('@echo off')
    foreach ($prop in $entry.env.PSObject.Properties) {
        if ($prop.Name -eq 'NODE_OPTIONS') { continue }
        if ($null -eq $prop.Value -or $prop.Value -eq '') { continue }
        $batLines += ('set "' + $prop.Name + '=' + $prop.Value + '"')
    }
    $batLines += 'set "BAGENT_WS_PORT=17902"'
    $batLines += ('"' + $nodeExe + '" "' + ($mjs -replace '/', '\') + '"')
    $holderBat = Join-Path $env:TEMP 'mcp-holder.bat'
    Set-Content -LiteralPath $holderBat -Value $batLines -Encoding ASCII
    Log ('    holder bat: ' + $holderBat)
    Start-Process -FilePath 'cmd.exe' -ArgumentList ('/c start "" /min "' + $holderBat + '"') -WindowStyle Hidden
    for ($i = 0; $i -lt 12; $i++) {
        Start-Sleep -Seconds 2
        if (Test-Mcp) { Log '    holder started, update.xml ok'; return $true }
    }
    Log '    [!] holder did not become ready'
    return $false
}

function Ensure-Mcp {
    if (Test-Mcp) { Log '    MCP online'; return $true }
    Log '    [!] MCP is not serving update.xml, starting a holder...'
    return (Start-Holder)
}

try {
    Log '== step 1: remove force-install policy =='
    Remove-Forcelist
    Log '== step 2: stop Chrome and delete the stale extension folder =='
    Stop-Chrome
    if (Test-Path $extDir) {
        Remove-Item -LiteralPath $extDir -Recurse -Force -ErrorAction SilentlyContinue
        Log ('    removed ' + $extDir)
    }
    Log '== step 3: start Chrome once WITHOUT policy so the stale record is dropped =='
    $chrome = Find-Chrome
    if (-not $chrome) { throw 'chrome.exe not found' }
    Start-Process $chrome 'about:blank'
    Start-Sleep -Seconds 15
    Stop-Chrome
    Log '== step 4: restore force-install policy =='
    Add-Forcelist
}
catch {
    Log ('[X] failed before policy restore: ' + $_.Exception.Message)
}
finally {
    try { Add-Forcelist } catch { Log ('[X] cannot restore policy: ' + $_.Exception.Message) }
}

try {
    Log '== step 5: make sure MCP serves update.xml =='
    if (-not (Ensure-Mcp)) { throw 'MCP is not serving update.xml' }
    Log '== step 6: start Chrome with fast update check and wait for install =='
    Start-Process $chrome '--extensions-update-frequency=60 about:blank'
    $installed = $false
    for ($i = 0; $i -lt 48; $i++) {
        Start-Sleep -Seconds 5
        if (Test-Path $extDir) { $installed = $true; break }
        if ($i % 6 -eq 5) { Log ('    waiting... ' + (($i + 1) * 5) + 's') }
    }
    Log '== result =='
    if ($installed) {
        Get-ChildItem -LiteralPath $extDir -Directory | ForEach-Object { Log ('    installed: ' + $_.Name) }
    } else {
        Log '    still not installed. Open chrome://extensions (Developer mode -> Update) or check the log above.'
    }
}
catch {
    Log ('[X] step 5/6 failed: ' + $_.Exception.Message)
}
finally {
    Log ('log file: ' + $log)
    Read-Host 'Press Enter to exit'
}
