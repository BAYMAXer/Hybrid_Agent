"""PyInstaller 入口：保持 stdout 为 UTF-8，随后交给 hybrid_agent.exe_main。"""
import multiprocessing
import sys

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

from hybrid_agent.exe_main import main  # noqa: E402

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
