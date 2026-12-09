# Hybrid_Agent 跨站文件上传 · Windows 本机测试指导

交给本机 Agent 执行。先运行第 2 节的本地回归，再用指定账号和目录运行第 3 节。真实站点需要三个输入：源视频下载页面 URL、目标云盘测试目录 URL、测试视频文件名。缺任一项时先完成本地回归，并在结果中注明缺项。

仓库 [BAYMAXer/Hybrid_Agent](https://github.com/BAYMAXer/Hybrid_Agent)，分支 `feature/browser-file-upload`，基于 `browser` 的 `e8c4063`。功能提交为 `f153e841dac5f3e27425a016821465ddded9bdef`。分支直接包含通用动作、环境接入、任务解析和回归测试。另外九个现有模块的接入改动放在 `patches/browser-upload-integration.patch`。第 2 节 C 会在独立工作树中应用这份补丁。请在报告中记录分支提交 SHA、补丁 SHA-256 和改动文件，三者共同标识实际测试的版本。

## 1. 本次改动

| 位置 | 行为 |
| --- | --- |
| `hybrid_agent/browser_session.py` | 用本轮已完成下载的 `artifact_id` 找到文件，校验文件身份、大小和 SHA-256，在当前任务页选文件。支持隐藏控件、iframe 内已有控件，以及主页面按钮点击后触发的文件选择器。 |
| `hybrid_agent/config/action.yaml`、`actions.py`、`decision_context.py`、`pipeline.py`、环境适配器 | 模型可输出 `{"type":"upload_file","artifact_id":"<本轮下载 ID>"}`。多个输入框可加 `selector` 或 `frame_url`。动态选择框传可见上传按钮的 `trigger_ref`，由执行器先监听再点击。`file_selected: true` 只表示网页已取得所选文件。 |
| `hybrid_agent/verifiers.py`、`pipeline.py`、`mcp_service/runner.py` | “下载后再上传”需要目标云盘的完成证据。网页要求提交时，Agent 应继续确认。已知目标页有稳定回执时，可以用 `upload_confirmed` 精确匹配目标 URL、文件名和本次出现的回执文字。 |

## 2. 拉取分支并运行回归

在已有的 `BAYMAXer/Hybrid_Agent` 克隆目录中打开 PowerShell。若本机尚未克隆，可先执行 `git clone --branch browser https://github.com/BAYMAXer/Hybrid_Agent.git` 并进入新目录。以下代码在同一个 PowerShell 窗口执行，测试使用全新的工作树。

**A. 直接拉取已发布的 GitHub 分支。** 在仓库克隆中执行以下命令，然后跳到 C。

```powershell
$ErrorActionPreference = 'Stop'
$branch = 'feature/browser-file-upload'
git fetch --no-tags origin "refs/heads/$branch"
if ($LASTEXITCODE -ne 0) { throw '拉取分支失败。请核对 origin 和读取权限，或使用 B 的离线包。' }
$revision = (git rev-parse --verify FETCH_HEAD).Trim()
```

**B. 离线导入交付包。** 本机已有 `browser` 基线且能取得 `browser-upload-handoff.zip` 时可选此路径。解压到本地目录并在仓库克隆中执行。命令从本地 bundle 读取分支。

```powershell
$ErrorActionPreference = 'Stop'
$branch = 'feature/browser-file-upload'
$handoff = (Read-Host '交付包解压目录的完整路径')
$bundle = (Resolve-Path -LiteralPath (Join-Path $handoff 'browser-file-upload.bundle')).Path
$expected = (Get-Content -Raw -LiteralPath (Join-Path $handoff 'BRANCH-COMMIT.txt')).Trim()
if ($expected -notmatch '^[0-9a-f]{40}$') { throw 'BRANCH-COMMIT.txt 格式异常。' }
git bundle verify $bundle
if ($LASTEXITCODE -ne 0) { throw '提交包校验失败。增量包需要此克隆包含 browser 基线 e8c4063。' }
git fetch --no-tags $bundle "refs/heads/$branch"
if ($LASTEXITCODE -ne 0) { throw '导入提交失败。' }
$revision = (git rev-parse --verify FETCH_HEAD).Trim()
if ($revision -ne $expected) { throw '导入的提交与 BRANCH-COMMIT.txt 不一致。' }
```

**C. 核对功能提交，在新的测试工作树中应用集成补丁并安装依赖。** 以上任一路径取得 `$revision` 后执行。

```powershell
git merge-base --is-ancestor f153e841dac5f3e27425a016821465ddded9bdef $revision
if ($LASTEXITCODE -ne 0) { throw '该提交不包含本次发布的上传功能。' }
$tree = Join-Path $env:TEMP ('HybridAgent-upload-' + [guid]::NewGuid().ToString('N').Substring(0,8))
git -c core.autocrlf=false worktree add --detach $tree $revision
if ($LASTEXITCODE -ne 0) { throw '创建测试工作树失败。' }
Set-Location -LiteralPath $tree
git rev-parse HEAD
$patch = 'patches/browser-upload-integration.patch'
$patchHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $patch).Hash
if ($patchHash -ne '5648c47030fb215144ea0476686a3d63a121e51c636fd6e26424b139514908c5') { throw '补丁校验值不匹配。请在新建的工作树中重新取得分支原件。' }
"补丁 SHA-256=$patchHash"
git -c core.autocrlf=false apply --check --unidiff-zero --whitespace=nowarn -- $patch
if ($LASTEXITCODE -ne 0) { throw '集成补丁预检失败。请核对分支提交与补丁文件，并保留 Git 输出。' }
git -c core.autocrlf=false apply --unidiff-zero --whitespace=nowarn -- $patch
if ($LASTEXITCODE -ne 0) { throw '集成补丁应用失败。请保留 Git 输出，停止本轮测试。' }
git diff --name-status
py -3.12 -m venv .venv
if ($LASTEXITCODE -ne 0) { throw '请确认本机已安装 Python 3.12。' }
$py = (Resolve-Path '.\.venv\Scripts\python.exe').Path
& $py -m pip install -e '.[test]'
if ($LASTEXITCODE -ne 0) { throw '安装依赖失败，请检查本机常用的软件包索引。' }
```

用已安装的 Chrome/Edge 或 Playwright Chromium。显式设置浏览器路径，便于区分真实浏览器测试通过和测试被跳过。

```powershell
$chrome = ([string](& $py -c "from hybrid_agent.mcp_service.runner import find_browser; print(find_browser())")).Trim()
if (!$chrome) {
    & $py -m playwright install chromium
    if ($LASTEXITCODE -ne 0) { throw 'Chromium 安装失败，可手工指定本机 chrome.exe 或 msedge.exe 路径。' }
    $chrome = ([string](& $py -c "from playwright.sync_api import sync_playwright; p=sync_playwright().start(); print(p.chromium.executable_path); p.stop()")).Trim()
}
if (!(Test-Path -LiteralPath $chrome -PathType Leaf)) { throw '浏览器可执行文件不存在。' }
$env:PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH = $chrome
& $py -m pytest -q -ra tests/test_upload_action.py tests/test_upload_completion.py tests/test_browser_file_upload.py
if ($LASTEXITCODE -ne 0) { throw '上传专项回归失败，请保留失败用例及回溯。' }
```

交付版本的三个文件共有 **34 项**。其中 `test_browser_file_upload.py` 的 **4 项必须实际通过**，输出中有 `skipped` 时先核对浏览器与 Playwright。它们用两个本地 HTTP 站点和真实 Chromium，覆盖 iframe 隐藏输入框、动态选择器、多个输入框精确选择，以及文件被篡改、目标过期等拒绝路径。接收服务器会先收下字节再延迟确认，以验证文件选中时任务仍未通过。这些回归在本机两个临时站点运行，无需模型凭证和云盘账号。可另运行 `& $py -m pytest -q -ra tests` 做仓库回归，并记录实际通过、失败及跳过数。从 GitHub 重新拉取分支并应用补丁后，在 Linux 和真实 Chromium 上全量运行，133 项通过、6 项失败、0 项跳过。这 6 项均在原始基线复现，涉及 Windows 命令、并发任务的文件路径、进程树终止和机器标识并发创建。此前一次运行中，机器标识测试通过，全套结果为 134 项通过、5 项失败。请独立记录本机 Windows 的结果。

## 3. 用真实云盘验证自然语言任务

使用有权下载源视频的账号和有权向目标目录上传文件的云盘账号，选择一个空的云盘测试目录。源视频允许匿名下载时可直接打开源页面。选择小于 **50 MiB** 的测试视频，记下上传前目标目录的文件列表。本节使用当前工作树内的生产入口 `hybrid_agent.exe_main`、专用浏览器配置和独立的本次下载目录。

在同一个 PowerShell 中，把下列三个值替换为用户提供的真实值。若已配置环境变量或 `settings.json`，沿用已有的决策、定位和 JEV 端点及凭证。不要把凭证、Cookie 或临时签名 URL 写进测试报告。

```powershell
$sourceUrl = '<含下载按钮的源页面 URL>'
$folderUrl = '<目标云盘测试目录 URL>'
$videoName = '<测试视频的完整文件名，例如 upload-e2e.mp4>'
if ($sourceUrl -notmatch '^https?://' -or $folderUrl -notmatch '^https?://' -or $videoName -like '<*') {
    throw '请先填写真实的源页面、目标目录和测试文件名。'
}

$oldSettings = ([string](& $py -c "from hybrid_agent.runtime_settings import settings_path; print(settings_path())")).Trim()
if (Test-Path -LiteralPath $oldSettings -PathType Leaf) { $env:GUI_AGENT_SETTINGS = $oldSettings }
$runRoot = Join-Path $env:LOCALAPPDATA ('HybridAgentUploadTests\' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
$env:GUI_AGENT_HOME = $runRoot
$env:GUI_AGENT_BROWSER_MODE = 'persistent'
$env:GUI_AGENT_WORKERS = '1'
$env:GUI_AGENT_CHROME_PATH = $chrome
$env:GUI_AGENT_BROWSER_PORT = '19333'
if (Get-NetTCPConnection -State Listen -LocalPort ([int]$env:GUI_AGENT_BROWSER_PORT) -ErrorAction SilentlyContinue) {
    throw '19333 已被占用，请将 GUI_AGENT_BROWSER_PORT 改为空闲端口再运行后续命令。'
}
& $py -m hybrid_agent.exe_main --self-check
if ($LASTEXITCODE -ne 0) { throw '自检未通过，请处理输出中的模型配置、浏览器或端口错误。' }
```

**登录测试账号。** 用下面的代码启动本轮专用的持久化浏览器。在这扇窗口中打开源站和云盘并登录。遇到验证码或 MFA 时由账号持有人完成。保留窗口，随后在同一个 PowerShell 执行任务。该方式沿用生产入口使用的 `chrome-profile`，无需更改系统默认浏览器。

```powershell
@'
import os
from pathlib import Path
from hybrid_agent.persistent_chrome import ensure_persistent_chrome
ensure_persistent_chrome(int(os.environ["GUI_AGENT_BROWSER_PORT"]), os.environ["GUI_AGENT_CHROME_PATH"],
                         profile_dir=str(Path(os.environ["GUI_AGENT_HOME"]) / "chrome-profile"),
                         platform="windows")
'@ | & $py -
if ($LASTEXITCODE -ne 0) { throw '测试浏览器未能启动。' }
```

```powershell
$downloads = Join-Path $runRoot 'downloads'
New-Item -ItemType Directory -Force -Path $downloads | Out-Null
$task = "从 $sourceUrl 下载视频 $videoName，然后上传至 $folderUrl 。如需确认提交，请完成提交。等目标目录中出现本次上传的视频并确认上传完成后再结束。"
& $py -m hybrid_agent.exe_main --task $task --output-dir $downloads --max-steps 60 --wait 900
$taskExit = $LASTEXITCODE
"退出码=$taskExit  本地下载目录=$downloads  轨迹目录=$runRoot\runs"
Get-ChildItem -LiteralPath $downloads -Recurse -File | Get-FileHash -Algorithm SHA256
```

**真实站点通过标准**

1. 下载记录包含本轮的 `artifact_id`、落盘文件名、字节数和 SHA-256。轨迹中的 `upload_file` 引用同一 ID，返回 `file_selected: true`。
2. 若云盘要求确认提交，轨迹能看到后续提交。选中、排队或仍在传输时，任务应保持未完成。
3. 打开指定目标目录，刷新后仍可看到本次新增的视频。核对文件名、大小及任务结果。云盘支持下载时，可将刚上传的文件回下载到另一个测试目录，用 `Get-FileHash -Algorithm SHA256` 与原下载对比。若站点会转码，在报告中记录该行为与实际可核验的文件信息。
4. 记录 `run_id`、`termination_reason` 和目标页回执。账号或权限阻挡时记录“真实云盘未完成”及阻塞位置，本地回归单独报告。

**可选的大视频测试。** 当前默认的单文件下载上限为 50 MiB。仓库的独立 Windows 运行入口 `python -m hybrid_agent.run_windows_local` 提供 `--download-max-mib 64`，可在本机已有且正常使用的该入口命令上追加此参数，用 51 MiB 样本复测。它有独立的 `--model-url`、`--model`、`--ground-url` 等参数，生产入口 `exe_main` 不接收 `--download-max-mib`。已有本地 Chromium 双站点验证中，51 MiB 样本传输前后的 SHA-256 一致。

## 4. 回传结果

```text
分支与完整提交 SHA：
集成补丁 SHA-256、应用结果和 git diff --name-status 输出：
Windows、Python、Playwright 和 Chrome/Edge 版本：
上传专项测试：通过 __，失败 __，跳过 __；真实 Chromium 集成测试 __/4
仓库回归（若执行）：通过 __，失败 __，跳过 __
真实站点：源站 / 目标目录（脱敏）；测试文件名及字节数
run_id / termination_reason / artifact_id：
实际上传动作、云盘返回的最终状态、刷新后的目标文件：
本地 SHA-256 / 回下载 SHA-256（若支持）：
结论：通过 / 未通过 / 未执行；失败步骤和日志位置：
```
