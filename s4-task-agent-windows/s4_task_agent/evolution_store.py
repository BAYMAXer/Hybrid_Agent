"""Local immutable interface commits and their evaluation records."""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import subprocess
import tempfile
from uuid import uuid4
from zipfile import ZipFile

from .run_logs import _is_running


UPSTREAM = "fa8a86a866b85e6a98f15376382a98dcc22d3140"
TAG = "refs/tags/evol/windows/"
HELPER = re.compile(r"shadow_interface/helpers/[a-zA-Z_][a-zA-Z0-9_]*\.py\Z")
SCHEMA = """
CREATE TABLE IF NOT EXISTS versions (
    id TEXT PRIMARY KEY, parent_id TEXT, commit_sha TEXT NOT NULL,
    summary TEXT NOT NULL, evidence TEXT NOT NULL, created_at TEXT NOT NULL,
    activated INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS datasets (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, manifest TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, parameters TEXT NOT NULL,
    total INTEGER NOT NULL, done INTEGER NOT NULL DEFAULT 0, message TEXT NOT NULL DEFAULT '',
    result TEXT, created_at TEXT NOT NULL, pid INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS results (
    ordinal INTEGER PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id), row TEXT NOT NULL
);
"""


def now():
    return datetime.now(timezone.utc).isoformat()


def packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def helper_path(path):
    if not isinstance(path, str) or not HELPER.fullmatch(path):
        raise ValueError("候选只能修改 shadow_interface/helpers/ 下的 Python 文件。")
    filename = PurePosixPath(path)
    if filename.name.casefold() == "__init__.py" or Path(filename.name).is_reserved():
        raise ValueError(f"候选文件名不可用: {filename.name}")
    return filename


class EvolutionStore:
    def __init__(self, root, seed_dir):
        self.root = Path(root).resolve()
        self.seed_dir = Path(seed_dir).resolve()
        self.db = self.root / "evolution.sqlite3"
        self.git_dir = self.root / "interfaces.git"

    @property
    def initialized(self):
        if not self.db.is_file() or not (self.git_dir / "HEAD").is_file():
            return False
        try:
            with self._connection() as con:
                return con.execute("SELECT 1 FROM settings WHERE name='active'").fetchone() is not None
        except sqlite3.OperationalError:
            return False

    @contextmanager
    def _connection(self):
        con = sqlite3.connect(self.db, timeout=20)
        con.row_factory = sqlite3.Row
        try:
            with con:
                yield con
        finally:
            con.close()

    def _git(self, *arguments, work_tree=None, index=None, data=None, allow_missing=False):
        command = ["git", "--git-dir", str(self.git_dir), "-c", "core.autocrlf=false",
                   "-c", "user.name=S4 Evolution", "-c", "user.email=s4-evolution@localhost"]
        if work_tree:
            command.extend(["--work-tree", str(work_tree)])
        env = {key: val for key, val in os.environ.items() if not key.upper().startswith("GIT_")}
        env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        if index:
            env["GIT_INDEX_FILE"] = str(index)
        try:
            completed = subprocess.run([*command, *arguments], input=data, capture_output=True,
                                       cwd=work_tree or self.root, env=env, timeout=45)
        except FileNotFoundError as exc:
            raise RuntimeError("接口演进需要安装 Git for Windows。") from exc
        if completed.returncode:
            if allow_missing:
                return None
            error = completed.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"Git {arguments[0]} 失败: {error}")
        return completed.stdout

    def _commit(self, folder, name, parent=None):
        index = folder.parent / "git-index"
        self._git("add", "--", "shadow_interface", "notebook.jsonl", work_tree=folder, index=index)
        tree = self._git("write-tree", index=index).decode().strip()
        parents = ["-p", parent] if parent else []
        commit = self._git("commit-tree", tree, *parents, data=(name + "\n").encode("utf-8")).decode().strip()
        self._git("update-ref", TAG + name, commit, "")
        return commit

    def initialize(self):
        self.root.mkdir(parents=True, exist_ok=True)
        with self._connection() as con:
            con.executescript(SCHEMA)
            con.execute("BEGIN IMMEDIATE")
            if con.execute("SELECT 1 FROM versions WHERE id='seed'").fetchone():
                return
            if not (self.git_dir / "HEAD").is_file():
                self._git("init", "--bare", "--quiet")
            existing = self._git("rev-parse", "--verify", TAG + "seed", allow_missing=True)
            if existing:
                commit = existing.decode().strip()
            else:
                with tempfile.TemporaryDirectory(prefix="seed-", dir=self.root) as tmp:
                    folder = Path(tmp) / "work"
                    shutil.copytree(self.seed_dir, folder / "shadow_interface",
                                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
                    (folder / "notebook.jsonl").write_text(packed({"upstream": UPSTREAM, "platform": "windows"})+"\n", encoding="utf-8")
                    commit = self._commit(folder, "seed")
            con.execute("INSERT INTO versions VALUES (?,?,?,?,?,?,?)",
                        ("seed", None, commit, "当前 Windows 接口库基线", "[]", now(), 1))
            con.execute("INSERT INTO settings VALUES ('active','seed')")

    def _eligible(self, con, row):
        if row["activated"]:
            return True
        for record in con.execute("SELECT parameters,result FROM jobs WHERE kind='evaluate' AND status='completed' ORDER BY created_at DESC"):
            if (json.loads(record["parameters"]).get("candidate_id") == row["id"]
                    and record["result"]):
                return json.loads(record["result"]).get("eligible") is True
        return False

    def _version(self, con, version_id):
        row = con.execute("SELECT * FROM versions WHERE id=?", (version_id,)).fetchone()
        if row is None:
            raise KeyError("找不到指定接口版本。")
        value = dict(row)
        value["commit"] = value.pop("commit_sha")
        value["evidence"] = json.loads(value["evidence"])
        value["can_activate"] = self._eligible(con, row)
        return value

    def active(self):
        with self._connection() as con:
            row = con.execute("SELECT value FROM settings WHERE name='active'").fetchone()
            return self._version(con, row[0])

    def version(self, version_id):
        with self._connection() as con:
            return self._version(con, version_id)

    def versions(self):
        with self._connection() as con:
            ids = con.execute("SELECT id FROM versions ORDER BY created_at DESC").fetchall()
            return [self._version(con, row[0]) for row in ids]

    def activate(self, version_id):
        with self._connection() as con:
            con.execute("BEGIN IMMEDIATE")
            version = self._version(con, version_id)
            if not version["can_activate"]:
                raise ValueError("请先完成兼容性和验证集评测。")
            if con.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running')").fetchone():
                raise ValueError("演进任务结束后再切换版本。")
            con.execute("UPDATE settings SET value=? WHERE name='active'", (version_id,))
            con.execute("UPDATE versions SET activated=1 WHERE id=?", (version_id,))
            return self._version(con, version_id)

    def _export(self, commit, workspace, *, notebook=False):
        paths = ["shadow_interface"] + (["notebook.jsonl"] if notebook else [])
        archive = self._git("archive", "--format=zip", commit, "--", *paths)
        with ZipFile(BytesIO(archive)) as bundle:
            for entry in bundle.infolist():
                parts = PurePosixPath(entry.filename).parts
                if (not parts or parts[0] not in paths or any(part in {"/", ".."} or ":" in part or "\\" in part for part in parts)):
                    raise RuntimeError("接口版本包含无效路径。")
                if not entry.is_dir():
                    dest = workspace.joinpath(*parts)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(bundle.read(entry))

    def stage(self, version_id, workspace):
        version = self.version(version_id) if version_id else self.active()
        self._export(version["commit"], Path(workspace))
        return version

    def parent_files(self, version_id):
        commit = self.version(version_id)["commit"]
        archive = self._git("archive", "--format=zip", commit, "--", "shadow_interface/helpers", "notebook.jsonl")
        with ZipFile(BytesIO(archive)) as bundle:
            return {name: bundle.read(name).decode("utf-8") for name in bundle.namelist()
                    if name.endswith(".py") or name == "notebook.jsonl"}

    def diff(self, version_id):
        version = self.version(version_id)
        if not version["parent_id"]:
            return ""
        parent = self.version(version["parent_id"])["commit"]
        return self._git("diff", "--no-ext-diff", parent, version["commit"], "--", "shadow_interface", "notebook.jsonl").decode("utf-8", errors="replace")

    def save_candidate(self, parent_id, files, summary, evidence, observations):
        if not files:
            raise ValueError("构造结果需要包含至少一个改动的工具文件。")
        with self._connection() as con:
            con.execute("BEGIN IMMEDIATE")
            parent = self._version(con, parent_id)
            refs = self._git("tag", "--list", "evol/windows/if-*").decode()
            number = max((int(m.group(1)) for m in re.finditer(r"/if-(\d+)\s*$", refs, re.M)), default=0) + 1
            name = f"if-{number:03d}"
            with tempfile.TemporaryDirectory(prefix="candidate-", dir=self.root) as tmp:
                folder = Path(tmp) / "work"
                folder.mkdir()
                self._export(parent["commit"], folder, notebook=True)
                seen = {entry.name.casefold(): entry.name for entry in (folder / "shadow_interface/helpers").iterdir()}
                changed = False
                for path, content in files.items():
                    dest = folder / helper_path(path)
                    prior_name = seen.setdefault(dest.name.casefold(), dest.name)
                    if dest.name != prior_name:
                        raise ValueError(f"候选文件名和 {prior_name} 在 Windows 中重复。")
                    if dest.exists() and dest.read_text(encoding="utf-8") == content:
                        continue
                    compile(content, path, "exec")
                    dest.write_text(content, encoding="utf-8", newline="\n")
                    changed = True
                if not changed:
                    raise ValueError("构造结果没有改动工具文件。")
                with (folder / "notebook.jsonl").open("a", encoding="utf-8") as notes:
                    notes.write(packed({"version": name, "summary": summary, "observations": observations}) + "\n")
                commit = self._commit(folder, name, parent["commit"])
            con.execute("INSERT INTO versions VALUES (?,?,?,?,?,?,0)",
                        (name, parent_id, commit, summary, packed(evidence), now()))
            return self._version(con, name)

    @staticmethod
    def _dataset(row):
        value = dict(row)
        value["manifest"] = json.loads(value["manifest"])
        return value

    def save_dataset(self, name, manifest):
        payload = packed(manifest)
        ident = "set-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
        with self._connection() as con:
            con.execute("INSERT OR IGNORE INTO datasets VALUES (?,?,?,?)", (ident, name, payload, now()))
        return self.dataset(ident)

    def dataset(self, ident):
        with self._connection() as con:
            row = con.execute("SELECT * FROM datasets WHERE id=?", (ident,)).fetchone()
            if row is None:
                raise KeyError("找不到指定评测集。")
            return self._dataset(row)

    def datasets(self):
        with self._connection() as con:
            rows = con.execute("SELECT * FROM datasets ORDER BY created_at DESC").fetchall()
            return [self._dataset(row) for row in rows]

    @staticmethod
    def _job(row):
        value = dict(row)
        value.pop("pid")
        value["parameters"] = json.loads(value["parameters"])
        value["result"] = json.loads(value["result"]) if value["result"] else None
        return value

    def jobs(self):
        with self._connection() as con:
            return [self._job(row) for row in con.execute("SELECT * FROM jobs ORDER BY created_at DESC")]

    def job(self, ident):
        with self._connection() as con:
            row = con.execute("SELECT * FROM jobs WHERE id=?", (ident,)).fetchone()
            if row is None:
                raise KeyError("找不到指定演进任务。")
            job = self._job(row)
            job["results"] = [json.loads(row[0]) for row in con.execute(
                "SELECT row FROM results WHERE job_id=? ORDER BY ordinal", (ident,))]
            return job

    def recover_jobs(self):
        with self._connection() as con:
            for row in con.execute("SELECT * FROM jobs WHERE status IN ('queued','running')").fetchall():
                if not _is_running({"pid": row["pid"], "started_at": row["created_at"]}):
                    con.execute("UPDATE jobs SET status='interrupted',message=? WHERE id=?",
                                ("上次服务已经退出，可以手动重跑。", row["id"]))

    def create_job(self, kind, parameters, total):
        ident = "job-" + uuid4().hex
        with self._connection() as con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running')").fetchone():
                raise ValueError("已有演进任务正在运行。")
            con.execute("INSERT INTO jobs(id,kind,status,parameters,total,created_at,pid) VALUES (?,?,?,?,?,?,?)",
                        (ident, kind, "queued", packed(parameters), total, now(), os.getpid()))
        return self.job(ident)

    def update_job(self, ident, **updates):
        fields = {key: val for key, val in updates.items() if key in {"status", "done", "message", "result"}}
        if "result" in fields:
            fields["result"] = packed(fields["result"])
        if fields:
            clause = ",".join(f"{name}=?" for name in fields)
            with self._connection() as con:
                con.execute(f"UPDATE jobs SET {clause} WHERE id=?", (*fields.values(), ident))

    def add_result(self, ident, row):
        with self._connection() as con:
            con.execute("INSERT INTO results(job_id,row) VALUES (?,?)", (ident, packed(row)))
            con.execute("UPDATE jobs SET done=done+1 WHERE id=?", (ident,))
