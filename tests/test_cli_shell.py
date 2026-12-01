from pathlib import Path

from hybrid_agent.cli_executor import target_worker


def test_powershell_command_executes(tmp_path):
    target = tmp_path / "made-by-powershell"
    command = "powershell -Command \"New-Item -ItemType Directory -Force -Path '%s'\"" % target
    result = target_worker({"operation": "shell", "command": command, "timeout_s": 30},
                           str(tmp_path))
    assert result["status"] == "executed", result
    assert target.is_dir()


def test_cmd_command_still_works(tmp_path):
    result = target_worker({"operation": "shell", "command": "dir", "timeout_s": 30},
                           str(tmp_path))
    assert result["status"] == "executed"
    assert result["exit_code"] == 0


def test_mkdir_then_copy_when_directory_exists(tmp_path):
    source = tmp_path / "source.txt"
    source.write_text("hello", encoding="utf-8")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    target = out_dir / "renamed.txt"
    command = ('if not exist "%s" mkdir "%s" && copy /Y "%s" "%s"'
               % (out_dir, out_dir, source, target))
    result = target_worker({"operation": "shell", "command": command, "timeout_s": 30},
                           str(tmp_path))
    assert result["status"] == "executed", result
    assert target.read_text(encoding="utf-8") == "hello"


def test_expand_archive(tmp_path):
    import zipfile

    archive = tmp_path / "bundle.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("a.txt", "hello")
    out = tmp_path / "out"
    command = ('powershell -Command "Expand-Archive -Path '
               f"'{archive}' -DestinationPath '{out}' -Force" + '"')
    result = target_worker({"operation": "shell", "command": command, "timeout_s": 60},
                           str(tmp_path))
    assert result["status"] == "executed", result
    assert (out / "a.txt").read_text(encoding="utf-8") == "hello"
