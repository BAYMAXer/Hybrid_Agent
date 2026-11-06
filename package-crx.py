# -*- coding: utf-8 -*-
"""package-crx.py — 把 browser-agent-flat 打包成 CRX（固定私钥 → 固定扩展 ID）

两条铁律（破坏任何一条，所有已装机器的 native-host 全部失配）：
  1. 私钥 browser-agent-flat.crx-key.pem 全项目唯一、永不轮换、随仓库走。
     扩展 ID = SHA-256(公钥 DER) 前 32 位十六进制映射 a-p，
     当前固定 ID：cmipmgkpmmdgipefgnhjcjgihblipfhg
     注意：Chrome 只认 PKCS#8 PEM（-----BEGIN PRIVATE KEY-----）；
     仓库里这把已是 PKCS#8。若有人换成 openssl genrsa 的 PKCS#1 输出，
     脚本会用 openssl 自动转一份临时 PKCS#8 副本（只换编码，密钥材料与 ID 不变）。
  2. manifest.json 的 "key" 字段 = 该私钥的公钥（DER → base64）。
     它让「加载已解压目录」与「安装 CRX」拿到同一个 ID，两种方式可混用，
     native-host 的 allowed_origins 只需要认这一个 ID。

用法：
  python package-crx.py

输出：
  dist/browser-agent-<版本号>.crx

打包范围 = browser-agent-flat 全目录，剔除机器侧/开发期文件：
  native-host/（每台机器单独部署，内含本机绝对路径）、*.py / *.bat（本机部署脚本）、
  README.md / *.d.ts（文档与类型声明）、__pycache__。
  knowledge/、skills/、icons/ 是扩展运行时依赖（getURL / importScripts 加载），保留。
"""
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
EXT_DIR = os.path.join(HERE, "browser-agent-flat")
KEY_PEM = os.path.join(HERE, "browser-agent-flat.crx-key.pem")
DIST_DIR = os.path.join(HERE, "dist")
EXT_NAME = "browser-agent-flat"
# 与 manifest "key" 派生结果一致；若两者不一致说明有人改了密钥，脚本会拒绝打包
FIXED_EXT_ID = "cmipmgkpmmdgipefgnhjcjgihblipfhg"

# 打包时剔除：机器侧部署文件 + 开发期文档（扩展运行时不加载它们）
STAGE_IGNORE = ("native-host", "__pycache__", ".git*",
                "*.py", "*.bat", "*.d.ts", "README.md")


def die(msg):
    print(f"[X] {msg}")
    sys.exit(1)


def extension_id_from_key_field(key_field):
    """扩展 ID = SHA-256(公钥 DER) 前 128 位，十六进制逐位映射 0-9a-f → a-p。"""
    der = base64.b64decode(key_field)
    digest = hashlib.sha256(der).hexdigest()[:32]
    return "".join("abcdefghijklmnop"[int(c, 16)] for c in digest)


def find_chrome():
    for c in (
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ):
        if os.path.isfile(c):
            return c
    return None


def find_openssl():
    p = shutil.which("openssl")
    if p:
        return p
    for c in (r"C:\Program Files\Git\usr\bin\openssl.exe",
              r"C:\Program Files (x86)\Git\usr\bin\openssl.exe"):
        if os.path.isfile(c):
            return c
    return None


def verify_key_matches_manifest(manifest_key_field):
    """私钥与 manifest "key" 必须是同一对密钥（防止换了私钥忘了同步 manifest，或反之）。"""
    openssl = find_openssl()
    if not openssl:
        print("  [!] 未找到 openssl，跳过私钥一致性校验（不影响打包）")
        return
    r = subprocess.run([openssl, "rsa", "-in", KEY_PEM, "-pubout", "-outform", "DER"],
                       capture_output=True)
    if r.returncode != 0 or not r.stdout:
        die(f"私钥不可读：{KEY_PEM}\n  {r.stderr.decode(errors='replace')[:300]}")
    want = hashlib.sha256(base64.b64decode(manifest_key_field)).hexdigest()
    got = hashlib.sha256(r.stdout).hexdigest()
    if want != got:
        die('私钥与 manifest.json 的 "key" 字段不是同一对密钥！\n'
            "  要么私钥被换过，要么 manifest 被改过，二者必须成对。\n"
            "  恢复：git checkout -- browser-agent-flat.crx-key.pem browser-agent-flat/manifest.json")


def ensure_pkcs8(key_path):
    """Chrome 打包只认 PKCS#8 PEM（-----BEGIN PRIVATE KEY-----）。
    若是 PKCS#1（openssl genrsa 默认输出），转一份临时 PKCS#8 副本用于打包：
    只换 PEM 编码，不动密钥材料，扩展 ID 不变。"""
    with open(key_path, "r", encoding="utf-8") as f:
        head = f.read(64)
    if "BEGIN PRIVATE KEY" in head:
        return key_path, None
    openssl = find_openssl()
    if not openssl:
        die("私钥不是 PKCS#8 格式（缺 -----BEGIN PRIVATE KEY-----），且找不到 openssl 无法自动转换。\n"
            "  手动转换（密钥材料不变）：openssl pkcs8 -topk8 -nocrypt -in <私钥> -out <私钥>")
    fd, tmp = tempfile.mkstemp(suffix=".pk8.pem")
    os.close(fd)
    r = subprocess.run([openssl, "pkcs8", "-topk8", "-nocrypt", "-in", key_path, "-out", tmp],
                       capture_output=True)
    if r.returncode != 0 or not os.path.isfile(tmp) or os.path.getsize(tmp) == 0:
        die(f"私钥转 PKCS#8 失败：{r.stderr.decode(errors='replace')[:300]}")
    print("  [!] 私钥是 PKCS#1 格式，已转临时 PKCS#8 副本用于打包（密钥材料与扩展 ID 不变）")
    return tmp, tmp


def main():
    # 1) 前置检查：manifest、key 字段、私钥，三者必须齐且互相匹配
    manifest_path = os.path.join(EXT_DIR, "manifest.json")
    if not os.path.isfile(manifest_path):
        die(f"未找到 {manifest_path}")
    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)
    key_field = manifest.get("key")
    if not key_field:
        die('manifest.json 缺少 "key" 字段——没有它，解压加载的扩展 ID 会随目录路径漂移。\n'
            "  请从 git 历史恢复该字段（它与仓库根目录的 browser-agent-flat.crx-key.pem 成对）。")
    if not os.path.isfile(KEY_PEM):
        die(f"未找到打包私钥 {KEY_PEM}\n"
            "  它随仓库走。绝不能重新生成：新私钥 = 新扩展 ID =\n"
            "  所有已装机器的 native-host allowlist 全部失配。丢了就从 git 历史恢复。")
    ext_id = extension_id_from_key_field(key_field)
    if ext_id != FIXED_EXT_ID:
        die(f'manifest "key" 派生的扩展 ID 是 {ext_id}，与固定 ID {FIXED_EXT_ID} 不一致。\n'
            '  manifest 的 "key" 字段被改过，请从 git 历史恢复。')
    verify_key_matches_manifest(key_field)

    version = manifest.get("version", "0")
    print("== Browser Agent CRX 打包 ==")
    print(f"  扩展目录 : {EXT_DIR}")
    print(f"  固定 ID  : {ext_id}（解压加载与 CRX 安装一致）")
    print(f"  版本     : {version}")

    chrome = find_chrome()
    if not chrome:
        die("未找到 chrome.exe（CRX 打包由 Chrome 完成）")

    # 2) 干净副本：剔除机器侧文件，避免把本机路径/部署脚本打进 CRX
    staging_root = tempfile.mkdtemp(prefix="crx-pack-")
    staged = os.path.join(staging_root, EXT_NAME)
    tmp_key = None
    try:
        key_for_pack, tmp_key = ensure_pkcs8(KEY_PEM)
        shutil.copytree(EXT_DIR, staged, ignore=shutil.ignore_patterns(*STAGE_IGNORE))
        # 3) Chrome 打包。独立临时 profile：避免参数被转发给正在运行的 Chrome 实例
        profile = os.path.join(staging_root, "chrome-profile")
        cmd = [chrome,
               f"--user-data-dir={profile}",
               "--no-first-run", "--no-default-browser-check",
               "--enable-logging=stderr",
               f"--pack-extension={staged}",
               f"--pack-extension-key={key_for_pack}"]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=120)
        except subprocess.TimeoutExpired:
            r = None  # 打包在 Chrome 启动早期完成；即使进程没退出，产物在即可
        packed = os.path.join(staging_root, f"{EXT_NAME}.crx")
        for _ in range(30):
            if os.path.isfile(packed) and os.path.getsize(packed) > 0:
                break
            time.sleep(1)
        if not os.path.isfile(packed) or os.path.getsize(packed) == 0:
            hint = ""
            if r is not None and r.stderr:
                lines = [l for l in r.stderr.decode(errors="replace").splitlines()
                         if "私钥" in l or "private" in l.lower() or "error" in l.lower()]
                if lines:
                    hint = "\n  Chrome 报错：" + lines[-1][:200]
            die("Chrome 没有产出 .crx——常见原因：私钥 PEM 损坏（Chrome 只认 PKCS#8）/ "
                "manifest.json 语法错误 / Chrome 版本过旧" + hint)
        # 4) 校验 CRX 确实用我们的公钥签名（CRX3 头内嵌完整公钥与 ID 字节）
        pub_der = base64.b64decode(key_field)
        id_bytes = hashlib.sha256(pub_der).digest()[:16]
        with open(packed, "rb") as f:
            blob = f.read()
        if pub_der not in blob and id_bytes not in blob:
            die("CRX 头里的公钥/ID 与 manifest \"key\" 不一致——不应发生，请排查")
        # 5) 产出
        os.makedirs(DIST_DIR, exist_ok=True)
        out = os.path.join(DIST_DIR, f"browser-agent-{version}.crx")
        if os.path.exists(out):
            os.remove(out)
        shutil.move(packed, out)
        print()
        print(f"[OK] 已生成 : {out}（{os.path.getsize(out) / 1024:.0f} KB）")
        print()
        print("安装（两种方式扩展 ID 相同，native-host 通吃）：")
        print("  A. chrome://extensions → 开发者模式 → 把 .crx 拖进页面 → 确认安装")
        print("  B. 被浏览器/公司策略拦截拖装时：加载已解压的扩展程序 → 选 browser-agent-flat 目录")
        print()
        print("提醒：私钥 browser-agent-flat.crx-key.pem 唯一且永不轮换")
        print("      （丢了/换了 = 扩展 ID 变 = 全部已装机器 native-host 失配）")
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)
        if tmp_key:
            try:
                os.remove(tmp_key)
            except OSError:
                pass


if __name__ == "__main__":
    main()
