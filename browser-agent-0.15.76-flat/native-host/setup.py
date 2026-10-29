#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Browser Agent 项目日志宿主一键配置（自动识别扩展 ID）。

自动做三件事：
1. 从 Chrome/Edge 的 Secure Preferences 里按"插件目录"反查扩展 ID；
2. 写好 com.yaero.project_logs.json（path + allowed_origins）；
3. 写好 config.json（默认日志目录 = 用户文档\browser-agent-logs）。

用法：双击 setup.bat，或命令行 `python setup.py [扩展ID]`。
"""
import json
import os
import sys


def find_extension_id(agent_dir):
    """从 Chrome / Edge 的 Secure Preferences 里自动查找匹配目录的扩展 ID。"""
    target = os.path.abspath(agent_dir).lower().replace('/', '\\').rstrip('\\')
    local = os.environ.get('LOCALAPPDATA', '')
    prefs = []
    for browser in ('Google/Chrome', 'Microsoft/Edge'):
        ud = os.path.join(local, browser, 'User Data')
        if not os.path.isdir(ud):
            continue
        try:
            names = os.listdir(ud)
        except Exception:
            continue
        for name in names:
            if name == 'Default' or name.startswith('Profile'):
                p = os.path.join(ud, name, 'Secure Preferences')
                if os.path.exists(p):
                    prefs.append(p)
    for pref in prefs:
        try:
            with open(pref, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except Exception:
            continue
        settings = data.get('extensions', {}).get('settings', {})
        for eid, cfg in settings.items():
            path = cfg.get('path')
            if not isinstance(path, str):
                continue
            norm = path.lower().replace('/', '\\').rstrip('\\')
            if norm == target:
                return eid
    return None


def main():
    here = os.path.dirname(os.path.abspath(__file__))       # native-host 目录
    root = os.path.dirname(here)                            # 上层目录
    agent_dir = os.path.join(root, 'browser-agent')         # 插件目录
    bat = os.path.join(here, 'project_logs_host.bat')
    default_logroot = os.path.join(os.path.expanduser('~'), 'Documents', 'browser-agent-logs')

    print('== Browser Agent 项目日志宿主 一键配置 ==')
    print('插件目录 :', agent_dir)
    print('日志目录 :', default_logroot)

    ext_id = (sys.argv[1] if len(sys.argv) > 1 else '').strip()
    if not ext_id:
        ext_id = find_extension_id(agent_dir)
        if ext_id:
            print('已自动识别扩展 ID :', ext_id)
        else:
            print('未自动识别到扩展 ID（可能还没在 Chrome/Edge 里加载插件）。')

    if not ext_id:
        ext_id = input('请粘贴你的扩展 ID（chrome://extensions 里能看到，32 位字母，留空则不更新）：').strip()

    if ext_id:
        ext_id = ext_id.strip().lower().replace('chrome-extension://', '').rstrip('/')
        origin = 'chrome-extension://%s/' % ext_id
        print('扩展 ID  :', ext_id)
    else:
        origin = None
        print('未输入扩展 ID，将保留 allowed_origins 原值。')

    # 1) com.yaero.project_logs.json：更新 path 和 allowed_origins
    manifest_path = os.path.join(here, 'com.yaero.project_logs.json')
    with open(manifest_path, 'r', encoding='utf-8') as f:
        manifest = json.load(f)
    manifest['path'] = bat
    if origin:
        manifest['allowed_origins'] = [origin]
    with open(manifest_path, 'w', encoding='utf-8') as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    # 2) config.json：更新 logRoot（默认 Documents 下的目录）
    cfg_path = os.path.join(here, 'config.json')
    with open(cfg_path, 'w', encoding='utf-8') as f:
        json.dump({'logRoot': default_logroot}, f, ensure_ascii=False, indent=2)

    print()
    print('已更新：')
    print('  -', os.path.basename(manifest_path), '（path + allowed_origins）')
    print('  -', os.path.basename(cfg_path), '（日志目录 → Documents）')


if __name__ == '__main__':
    main()
