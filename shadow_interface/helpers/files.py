"""Read and modify explicit local file paths for a task."""

from contextlib import contextmanager
import errno
import hashlib
import os
import shutil
import tempfile
from pathlib import Path

from ._playwright_session import task_path


@contextmanager
def _staging(destination):
    fd, filename = tempfile.mkstemp(prefix=".s4-file-", dir=destination.parent)
    os.close(fd)
    staged = Path(filename)
    try:
        yield staged
    finally:
        staged.unlink(missing_ok=True)


def _publish(staged, destination, overwrite):
    if overwrite:
        staged.replace(destination)
    else:
        staged.rename(destination)


def _pair(source, destination):
    source, destination = task_path(source), task_path(destination)
    if not source.is_file():
        raise FileNotFoundError(f"No input file at {source}")
    if source == destination or (destination.exists() and source.samefile(destination)):
        raise ValueError("Source and destination must refer to different files.")
    return source, destination


def read_text(path, *, encoding="utf-8", max_chars=20_000):
    """Read up to max_chars characters from a local text file."""
    if max_chars < 1:
        raise ValueError("max_chars must be positive.")
    with task_path(path).open(encoding=encoding) as stream:
        return stream.read(max_chars)


def write_text(path, text, *, encoding="utf-8", overwrite=False):
    """Write a text file atomically. Pass overwrite=True when asked to edit the named file."""
    destination = task_path(path)
    with _staging(destination) as staged:
        staged.write_text(text, encoding=encoding)
        _publish(staged, destination, overwrite)
    return str(destination)


def copy(source, destination, *, overwrite=False):
    """Copy a local file to a named path. An existing destination is a conflict by default."""
    source, destination = _pair(source, destination)
    with _staging(destination) as staged:
        shutil.copy2(source, staged)
        _publish(staged, destination, overwrite)
    return {"status": "copied", "source": str(source), "path": str(destination)}


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def _identity(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def move(source, destination, *, overwrite=False):
    """Move or rename one file. A cross-volume move reports if the source remains."""
    source, destination = _pair(source, destination)
    result = {"status": "moved", "source": str(source), "path": str(destination)}
    try:
        _publish(source, destination, overwrite)
        return result
    except OSError as exc:
        if exc.errno != errno.EXDEV and getattr(exc, "winerror", None) != 17:
            raise
    original = _identity(source)
    with _staging(destination) as staged:
        shutil.copy2(source, staged)
        if _digest(source) != _digest(staged) or _identity(source) != original:
            raise OSError("Source changed during cross-volume move.")
        _publish(staged, destination, overwrite)
    try:
        if _identity(source) != original:
            raise OSError("Source changed after the copy was published.")
        source.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        result.update(status="partial", error=str(exc))
    return result
