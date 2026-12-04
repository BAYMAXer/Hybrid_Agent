#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""取一个任务的最终答案并写入 UTF-8 文件（避开控制台编码问题）。"""
import json
import sys
import urllib.request

BASE = "http://10.170.31.148:8003/api/v1"
OUT = sys.argv[2] if len(sys.argv) > 2 else "probe_answer.txt"


def fetch(path):
    with urllib.request.urlopen(BASE + path, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    task_id = sys.argv[1]
    data = fetch(f"/tasks/{task_id}?include_raw=0")
    task = data.get("task") or data
    answer = task.get("answer") or ""
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(f"task_id: {task_id}\n")
        f.write(f"status: {task.get('status')}  steps: {task.get('steps')}\n")
        f.write(f"instruction: {task.get('instruction')}\n")
        f.write(f"answer ({len(answer)} chars):\n")
        f.write(answer)
    print("written", OUT, "answer chars:", len(answer))


if __name__ == "__main__":
    main()
