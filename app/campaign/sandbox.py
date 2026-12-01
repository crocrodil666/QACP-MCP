"""Isolated worker workspaces for generated code.

One directory per task, no host credentials in the child environment, an import
policy scan before anything executes, a wall-clock cap, a capped stdout/stderr,
and a measured peak memory. On POSIX a real ``setrlimit`` backstop is applied;
on Windows the memory ceiling is *measured* rather than enforced, and the
evidence record says so instead of pretending otherwise.
"""
from __future__ import annotations

import ast
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

try:  # optional: peak memory measurement
    import psutil
except Exception:  # pragma: no cover
    psutil = None  # type: ignore[assignment]

BANNED_MODULES = {
    "socket", "ssl", "http", "urllib", "urllib2", "ftplib", "smtplib", "telnetlib",
    "requests", "httpx", "aiohttp", "subprocess", "multiprocessing", "ctypes",
    "pty", "webbrowser", "socketserver", "xmlrpc", "asyncio", "concurrent",
}
BANNED_ATTRS = {
    "system", "popen", "spawnl", "spawnv", "execv", "execve", "fork",
    "environ", "getenv", "kill", "remove", "rmtree", "unlink", "rmdir",
}
SECRET_MARKERS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL", "AUTH")
OUTPUT_CAP = 65536


@dataclass
class RunResult:
    ok: bool
    command: list[str]
    exit_status: int
    wall_s: float
    peak_rss_mb: float | None
    stdout: str
    stderr: str
    stdout_bytes: int
    truncated: bool
    policy_violations: list[str] = field(default_factory=list)
    memory_limit_enforced: bool = False
    workspace: str = ""
    error: str = ""

    def record(self) -> dict[str, Any]:
        data = asdict(self)
        data["stdout"] = self.stdout[:20000]
        data["stderr"] = self.stderr[:8000]
        data["workspace"] = Path(self.workspace).name if self.workspace else ""
        return data


def scan_policy(source: str) -> list[str]:
    """Static check for network, process-spawning and secret access."""
    violations: list[str] = []
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"source does not parse: {exc.msg} (line {exc.lineno})"]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in BANNED_MODULES:
                    violations.append(f"banned import '{root}' (line {node.lineno})")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root in BANNED_MODULES:
                violations.append(f"banned import '{root}' (line {node.lineno})")
        elif isinstance(node, ast.Attribute) and node.attr in BANNED_ATTRS:
            if isinstance(node.value, ast.Name) and node.value.id in {"os", "sys", "shutil"}:
                violations.append(
                    f"banned call {node.value.id}.{node.attr} (line {node.lineno})")
    return violations


def _child_env(workdir: Path) -> dict[str, str]:
    keep = {"PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT",
            "TEMP", "TMP", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE"}
    env: dict[str, str] = {}
    for name, value in os.environ.items():
        upper = name.upper()
        if upper in keep and not any(m in upper for m in SECRET_MARKERS):
            env[name] = value
    env["PYTHONHASHSEED"] = "0"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["OMP_NUM_THREADS"] = "1"
    env["HOME"] = str(workdir)
    env["TMPDIR"] = str(workdir / "tmp")
    (workdir / "tmp").mkdir(parents=True, exist_ok=True)
    return env


def _runner_script(path: Path) -> Path:
    """Small harness that runs the worker module and prints one JSON line."""
    harness = path / "_harness.py"
    harness.write_text(
        "import json, sys, traceback\n"
        "target = sys.argv[1]\n"
        "sys.path.insert(0, '.')\n"
        "out = {'ok': False}\n"
        "try:\n"
        "    module = __import__(target)\n"
        "    fn = getattr(module, 'main', None)\n"
        "    out = {'ok': True, 'result': fn() if callable(fn) else getattr(module, 'RESULT', None)}\n"
        "except Exception as exc:\n"
        "    out = {'ok': False, 'error': f'{type(exc).__name__}: {exc}',\n"
        "           'traceback_last': traceback.format_exc().strip().splitlines()[-1][:300]}\n"
        "print('__RESULT__' + json.dumps(out, default=str))\n",
        encoding="utf-8")
    return harness


def _limits(mem_mb: int, timeout_s: float):
    """POSIX-only hard backstop; returns None on Windows (measured, not enforced)."""
    if os.name == "nt":
        return None

    def _apply() -> None:  # pragma: no cover - exercised on Linux only
        import resource

        cpu = int(max(1, timeout_s))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 1))
        mem = int(mem_mb) * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
        resource.setrlimit(resource.RLIMIT_FSIZE, (256 * 1024 * 1024,) * 2)

    return _apply


def _dir_bytes(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def _execute(command: list[str], workdir: Path, timeout_s: float, mem_mb: int,
             label: str) -> RunResult:
    out_path, err_path = workdir / "_stdout.txt", workdir / "_stderr.txt"
    started = time.perf_counter()
    peak_mb: float | None = None
    timed_out = False
    with open(out_path, "wb") as fo, open(err_path, "wb") as fe:
        proc = subprocess.Popen(command, cwd=str(workdir), env=_child_env(workdir),
                                stdout=fo, stderr=fe, stdin=subprocess.DEVNULL,
                                preexec_fn=_limits(mem_mb, timeout_s))
        child = None
        if psutil is not None:
            try:
                child = psutil.Process(proc.pid)
            except Exception:
                child = None
        deadline = started + timeout_s
        while proc.poll() is None:
            if time.perf_counter() > deadline:
                timed_out = True
                try:
                    proc.kill()
                except Exception:
                    pass
                break
            if child is not None:
                try:
                    rss = child.memory_info().rss / (1024 * 1024)
                    peak_mb = rss if peak_mb is None else max(peak_mb, rss)
                except Exception:
                    child = None
            time.sleep(0.05)
        code = proc.wait()
    wall = round(time.perf_counter() - started, 3)
    raw_out = out_path.read_bytes()
    raw_err = err_path.read_bytes()
    truncated = len(raw_out) > OUTPUT_CAP or len(raw_err) > OUTPUT_CAP
    stdout = raw_out[:OUTPUT_CAP].decode("utf-8", "replace")
    stderr = raw_err[:OUTPUT_CAP].decode("utf-8", "replace")
    disk = _dir_bytes(workdir)
    if disk > 256 * 1024 * 1024:
        truncated = True
        stderr += f"\n[workspace exceeded 256 MiB: {disk} bytes]"
    error = ""
    if timed_out:
        error = f"wall-clock limit exceeded ({timeout_s}s); process killed"
    elif code != 0:
        error = f"{label} exited with status {code}"
    return RunResult(
        ok=(code == 0 and not timed_out), command=command, exit_status=(-9 if timed_out else code),
        wall_s=wall, peak_rss_mb=(round(peak_mb, 1) if peak_mb is not None else None),
        stdout=stdout, stderr=stderr, stdout_bytes=len(raw_out), truncated=truncated,
        memory_limit_enforced=(os.name != "nt"), workspace=str(workdir), error=error,
    )


def workspace(root: str | os.PathLike[str] | None = None) -> Path:
    """A fresh directory for one task."""
    base = Path(root) if root else Path(tempfile.gettempdir()) / "qacp-campaign"
    base.mkdir(parents=True, exist_ok=True)
    path = base / f"ws_{uuid.uuid4().hex[:10]}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def parse_result(stdout: str) -> dict[str, Any] | None:
    import json

    for line in reversed(stdout.splitlines()):
        if line.startswith("__RESULT__"):
            try:
                return json.loads(line[len("__RESULT__"):])
            except Exception:
                return None
    return None


def run_python(source: str, *, module_name: str = "worker", workdir: Path | None = None,
               timeout_s: float = 90.0, mem_mb: int = 1024) -> tuple[RunResult, dict[str, Any] | None]:
    """Scan, then execute one worker module in its own workspace."""
    violations = scan_policy(source)
    wd = workdir or workspace()
    (wd / f"{module_name}.py").write_text(source, encoding="utf-8")
    if violations:
        return (RunResult(False, [], -3, 0.0, None, "", "", 0, False,
                          policy_violations=violations, workspace=str(wd),
                          error="blocked by import policy; nothing was executed"), None)
    _runner_script(wd)
    command = [sys.executable, "-I", "-X", "utf8", "_harness.py", module_name]
    result = _execute(command, wd, timeout_s, mem_mb, module_name)
    return result, parse_result(result.stdout)


def run_node(source: str, *, filename: str = "worker.mjs", workdir: Path | None = None,
             timeout_s: float = 90.0, mem_mb: int = 1024) -> tuple[RunResult, dict[str, Any] | None]:
    """Second-language execution path (round 18). Same isolation rules."""
    violations = []
    for banned in ("require('http", 'require("http', "require('net", 'require("net',
                   "require('child_process", 'require("child_process',
                   "from 'http", 'from "http', "from 'net", 'from "net',
                   "from 'child_process", 'from "child_process', "fetch(", "process.env"):
        if banned in source:
            violations.append(f"banned construct '{banned}'")
    wd = workdir or workspace()
    (wd / filename).write_text(source, encoding="utf-8")
    node = shutil.which("node")
    if node is None:
        return (RunResult(False, [], -4, 0.0, None, "", "", 0, False,
                          policy_violations=violations, workspace=str(wd),
                          error="node is not installed; second language unavailable"), None)
    if violations:
        return (RunResult(False, [], -3, 0.0, None, "", "", 0, False,
                          policy_violations=violations, workspace=str(wd),
                          error="blocked by import policy; nothing was executed"), None)
    command = [node, "--no-warnings", filename]
    result = _execute(command, wd, timeout_s, mem_mb, filename)
    return result, parse_result(result.stdout)


def file_sha256(path: str | os.PathLike[str]) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
