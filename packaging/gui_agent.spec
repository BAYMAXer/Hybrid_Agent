# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包描述：gui-agent.exe（onedir，含 Playwright driver）。"""
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).resolve().parent

datas = [
    (str(ROOT / "hybrid_agent" / "VERSION"), "hybrid_agent"),
    (str(ROOT / "hybrid_agent" / "config" / "action.yaml"), "hybrid_agent/config"),
    (str(ROOT / "hybrid_agent" / "config" / "skills.yaml"), "hybrid_agent/config"),
    (str(ROOT / "hybrid_agent" / "config" / "model_presets.yaml"), "hybrid_agent/config"),
    (str(ROOT / "hybrid_agent" / "config" / "completion_example.json"), "hybrid_agent/config"),
]

playwright_datas, playwright_binaries, playwright_hidden = collect_all("playwright")

hiddenimports = [
    "uvicorn.logging", "uvicorn.loops.auto", "uvicorn.loops.asyncio",
    "uvicorn.protocols.http.auto", "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets.auto", "uvicorn.lifespan.on", "uvicorn.lifespan.off",
    "websockets.legacy", "websockets.legacy.server", "wsproto", "h11",
    "pymsgbox", "pytweening", "pyscreeze", "mouseinfo", "PIL._tkinter_finder",
]
hiddenimports += collect_submodules(
    "mcp", filter=lambda name: not name.startswith("mcp.cli"))
hiddenimports += playwright_hidden

a = Analysis(
    [str(ROOT / "packaging" / "entrypoint.py")],
    pathex=[str(ROOT)],
    binaries=playwright_binaries,
    datas=datas + playwright_datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "matplotlib", "pandas", "numpy", "scipy", "sklearn", "pyarrow",
        "torch", "torchvision", "torchaudio", "transformers", "tokenizers",
        "cv2", "onnxruntime", "jieba", "llvmlite", "numba", "imageio",
        "imageio_ffmpeg", "botocore", "boto3", "s3transfer", "tensorboard",
        "sympy", "networkx", "notebook", "IPython", "pytest",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="gui-agent",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)

coll = COLLECT(
    exe, a.binaries, a.datas,
    strip=False,
    upx=False,
    name="gui-agent",
)
