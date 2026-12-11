"""Install the pinned Windows Task Agent runtime beside this script."""

import argparse
from dataclasses import dataclass
import hashlib
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.request import Request, urlopen
import venv
import zipfile


ROOT = Path(__file__).resolve().parent
RUNTIME_DIR = ROOT / ".runtime"
VENV_DIR = ROOT / ".venv"
PRIME_DIR = RUNTIME_DIR / "prime-agent"
MODEL_DIR = RUNTIME_DIR / "local-model"


@dataclass(frozen=True)
class Asset:
    url: str
    sha256: str

    @property
    def name(self):
        return self.url.rsplit("/", 1)[-1]


PRIME_ARCHIVE = Asset(
    "https://github.com/PrimeIntellect-ai/prime-agent/releases/download/"
    "v0.10.5/prime-agent-0.10.5-win32-x64.tar.gz",
    "37d1878c3871d5660cad9197585f64ba63c97b254d1789ba7176171eba48c67b",
)
LLAMA_ARCHIVE = Asset(
    "https://github.com/ggml-org/llama.cpp/releases/download/"
    "b12648/llama-b12648-bin-win-cpu-x64.zip",
    "e22d946bd903047cf6339334cb3b0612ca7fafff52aa1ef64625f821e2020ed1",
)
MODEL_SOURCE = (
    "https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/resolve/"
    "f6d5376be1edb4d416d56da11e5397a961aca8ae/"
)
MODEL_ASSETS = (
    Asset(
        MODEL_SOURCE + "Qwen3.5-2B-Q4_K_M.gguf",
        "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223",
    ),
    Asset(
        MODEL_SOURCE + "mmproj-F16.gguf",
        "7035e9cb8d7c6a9681d07eef9a364783e86ea4cd73faab2eabb4f43a101830c7",
    ),
)


def matches_hash(path, expected):
    if not path.is_file():
        return False
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest() == expected


def fetch(asset, destination, cache_dir):
    if matches_hash(destination, asset.sha256):
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + ".partial")
    cached = cache_dir / asset.name if cache_dir else None

    try:
        if cached is not None and matches_hash(cached, asset.sha256):
            print(f"Using cached {asset.name}", flush=True)
            shutil.copyfile(cached, partial)
            if not matches_hash(partial, asset.sha256):
                raise OSError(f"Cached file changed during copy: {asset.name}")
        else:
            for attempt in range(3):
                try:
                    print(f"Downloading {asset.name} ({attempt + 1}/3)", flush=True)
                    request = Request(asset.url, headers={"User-Agent": "S4-Task-Agent-Windows"})
                    with urlopen(request, timeout=60) as source, partial.open("wb") as output:
                        shutil.copyfileobj(source, output, length=1024 * 1024)
                    if not matches_hash(partial, asset.sha256):
                        raise OSError(f"SHA-256 mismatch for {asset.name}")
                    break
                except OSError:
                    if attempt == 2:
                        raise
                    time.sleep(2 ** attempt)
        partial.replace(destination)
    finally:
        partial.unlink(missing_ok=True)


def install_archive(asset, target, required, cache_dir):
    marker = target / ".archive-sha256"
    if (target / required).is_file() and marker.is_file():
        if marker.read_text(encoding="ascii").strip() == asset.sha256:
            return

    archive_path = RUNTIME_DIR / "downloads" / asset.name
    fetch(asset, archive_path, cache_dir)
    with tempfile.TemporaryDirectory(prefix="unpack-", dir=RUNTIME_DIR) as temp:
        stage = Path(temp)
        if archive_path.suffix == ".zip":
            with zipfile.ZipFile(archive_path) as archive:
                archive.extractall(stage)
        else:
            with tarfile.open(archive_path, "r:gz") as archive:
                archive.extractall(stage, filter="data")

        if not (stage / required).is_file():
            raise RuntimeError(f"{asset.name} did not contain {required}")
        target.mkdir(parents=True, exist_ok=True)
        for source in stage.rglob("*"):
            if source.is_file():
                output = target / source.relative_to(stage)
                output.parent.mkdir(parents=True, exist_ok=True)
                source.replace(output)
        marker.write_text(asset.sha256 + "\n", encoding="ascii")


def install_python():
    python = VENV_DIR / "Scripts" / "python.exe"
    if not python.is_file():
        print("Creating .venv", flush=True)
        venv.EnvBuilder(with_pip=True).create(VENV_DIR)
    subprocess.run(
        [str(python), "-m", "pip", "install", "--disable-pip-version-check",
         "-r", str(ROOT / "requirements.txt"), str(PRIME_DIR / "prime-agent-runtime"),
         str(PRIME_DIR / "skills" / "attach-image")],
        check=True,
    )
    preflight = (
        "import attach_image, comtypes, PIL, pyautogui, rlm.repl; "
        "import requests, httpx, yaml, tomli, dotenv, pandas, numpy, scipy, bs4, lxml, pydantic, tyro"
    )
    subprocess.run([str(python), "-c", preflight], check=True)
    subprocess.run([str(python), "-m", "playwright", "install", "chromium"], check=True)


def install(skip_local_model, cache_dir):
    import msvcrt

    RUNTIME_DIR.mkdir(exist_ok=True)
    with (RUNTIME_DIR / "bootstrap.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("Setup is already running in this folder.") from exc

        install_archive(PRIME_ARCHIVE, PRIME_DIR, "prime-agent.exe", cache_dir)
        install_python()
        if not skip_local_model:
            install_archive(LLAMA_ARCHIVE, MODEL_DIR, "llama-server.exe", cache_dir)
            for asset in MODEL_ASSETS:
                fetch(asset, MODEL_DIR / asset.name, cache_dir)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-local-model", action="store_true", help="Use an existing model API.")
    parser.add_argument("--cache-dir", type=Path, help="Reuse pinned archives and model files from a directory.")
    args = parser.parse_args()
    if sys.platform != "win32" or platform.machine().lower() not in {"amd64", "x86_64"}:
        parser.error("Use Windows x64 with 64-bit Python 3.12.")
    if sys.version_info[:2] != (3, 12) or sys.maxsize <= 2**32:
        parser.error("Use 64-bit Python 3.12 (py -3.12 bootstrap.py).")

    try:
        install(args.skip_local_model, args.cache_dir)
    except (OSError, RuntimeError, subprocess.CalledProcessError, tarfile.TarError, zipfile.BadZipFile) as exc:
        print(f"Setup failed: {exc}", file=sys.stderr)
        return 1

    print("Setup complete. Run .\\.venv\\Scripts\\python.exe -m s4_task_agent --help.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
