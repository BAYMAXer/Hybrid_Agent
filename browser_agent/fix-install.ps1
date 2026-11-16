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

try {
    Log '== step 1: remove force-install policy =='
    Remove-Forcelist

    Log '== step 2: stop Chrome, delete stale extension folder =='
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
    # 无论前面成功失败，都保证策略存在，绝不再留下“策略被删、扩展被卸载”的状态
    try { Add-Forcelist } catch { Log ('[X] cannot restore policy: ' + $_.Exception.Message) }
}

try {
    Log '== step 5: check MCP update source (non-fatal) =='
    $xml = & curl.exe -s --max-time 5 $url 2>$null
    if ($xml -and ($xml -join '') -match 'browser-agent-0\.\d+\.\d+\.crx') { Log ('    update.xml ok: ' + (($xml -join ' ') -replace '\s+', ' ').Trim()) }
    else { Log '    [!] update.xml not reachable right now; Chrome will retry on its own.' }

    Log '== step 6: start Chrome and wait for install (up to 180s) =='
    Start-Process $chrome 'about:blank'
    $installed = $false
    for ($i = 0; $i -lt 36; $i++) {
        Start-Sleep -Seconds 5
        if (Test-Path $extDir) { $installed = $true; break }
    }
    Log '== result =='
    if ($installed) {
        Get-ChildItem -LiteralPath $extDir -Directory | ForEach-Object { Log ('    installed: ' + $_.Name) }
    } else {
        Log '    still not installed. Try: chrome://extensions -> enable Developer mode -> click Update,'
        Log '    or drag dist\browser-agent-0.16.19.crx into chrome://extensions.'
    }
}
catch {
    Log ('[X] step 5/6 failed: ' + $_.Exception.Message)
}
finally {
    Log ('log file: ' + $log)
    Read-Host 'Press Enter to exit'
}
