#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打印指定步骤决策调用的 input_text 里的系统反馈部分。"""
import json
import sys
import urllib.request

BASE = "http://10.170.31.148:8003/api/v1"


def fetch(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    task_id = sys.argv[1]
    want_step = int(sys.argv[2])
    data = fetch(f"/tasks/{task_id}/events?limit=3000")
    for e in data.get("events") or []:
        if (e.get("type") == "model_call" and e.get("role") == "decision"
                and e.get("step") == want_step):
            detail = fetch(f"/tasks/{task_id}/events/{e['id']}?raw=1")
            text = (detail.get("io") or {}).get("input_text") or ""
            # 找系统反馈/下载相关行
            for line in text.splitlines():
                if any(k in line for k in ("系统反馈", "下载", "未观察", "uncertain", "动作已派发")):
                    print(line[:260])
            return


if __name__ == "__main__":
    main()
