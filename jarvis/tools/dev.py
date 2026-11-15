"""Developer tools: shell commands (foreground and background jobs), project inspection."""
from __future__ import annotations

import re
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

from .files import resolve
from .registry import S, registry

# Read-only commands that run without confirmation. Each is a full-match pattern, so arguments are
# checked too ("git branch" is fine, "git branch -D main" is not).
_ARG = r"(?:\s+[\w.\\/:~*\"'-]+)*"
SAFE_COMMANDS = [re.compile(p, re.I) for p in (
    rf"(dir|ls|get-childitem|gci|tree){_ARG}",
    rf"(type|cat|get-content|gc)\s+[\w.\\/:~*\"' -]+",
    r"(whoami|hostname|systeminfo|pwd|get-location|get-date|ver)",
    r"ipconfig(\s+/all)?",
    rf"where(\.exe)?\s+[\w.-]+", rf"(get-command|gcm)\s+[\w.-]+",
    rf"test-path\s+[\w.\\/:~\"' -]+",
    r"get-process(\s+[\w*.-]+)?",
    r"git\s+(status|diff|log|show)(\s+(--?[\w=-]+|[\w./~^@{}:-]+))*",
    r"git\s+branch(\s+(-a|-r|--list|-v|-vv|--show-current))*",   # listing only: no -d/-D/-m
    r"git\s+(remote\s+-v|rev-parse\s+--[\w-]+)",
    r"(python|python3|py|node|npm|pip|git|uv|ollama)\s+(--version|-v|-V)",
    r"pip\s+(list|show\s+[\w.-]+|freeze)", r"npm\s+(ls|list|outdated)(\s+--depth=\d+)?",
)]
SHELL_META = re.compile(r"[;&|<>`\n\r]|\$\(|\$\{|@\(")


def _cmd_risk(args: dict) -> str:
    cmd = args.get("command", "").strip()
    if not SHELL_META.search(cmd) and any(p.fullmatch(cmd) for p in SAFE_COMMANDS):
        # A read-only command can still read secrets (type .env): those always need approval.
        from ..security import is_secret_path

        if not any(is_secret_path(Path(tok.strip("\"'"))) for tok in cmd.split()[1:]):
            return "safe"
    return "confirm"


def _shell(command: str) -> list[str]:
    return ["powershell", "-NoProfile", "-NonInteractive", "-Command", command]


@registry.tool(
    "run_command",
    "Run a PowerShell command and return its output (exit code, stdout, stderr). Use for running scripts, "
    "builds, tests, git, pip, npm. Use background=true for servers or long jobs, then check_job.",
    {
        "command": S("PowerShell command"),
        "cwd": S("Working directory"),
        "timeout": S("Seconds to wait (default 120)", "integer"),
        "background": S("Run as a background job", "boolean"),
    },
    ["command"],
    risk_fn=_cmd_risk,
    category="dev",
)
def run_command(command: str, cwd: str = "", timeout: int = 120, background: bool = False) -> str:
    wd = str(resolve(cwd)) if cwd else None
    if background:
        return start_job(command, wd)
    proc = subprocess.Popen(
        _shell(command), cwd=wd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
    )
    _RUNNING.add(proc)  # so the Stop button can kill it
    try:
        out, err = proc.communicate(timeout=max(5, min(timeout, 900)))
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        out, _ = proc.communicate()
        return f"TIMEOUT after {timeout}s.\nPartial output:\n{(out or '')[-4000:]}"
    finally:
        _RUNNING.discard(proc)
    return f"exit code: {proc.returncode}\n--- stdout ---\n{(out or '')[-8000:]}\n--- stderr ---\n{(err or '')[-4000:]}".strip()


_RUNNING: set[subprocess.Popen] = set()


def _kill_tree(proc: subprocess.Popen) -> None:
    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)


def kill_running() -> None:
    """Stop button: end any foreground command JARVIS is running (and its child processes)."""
    for proc in list(_RUNNING):
        _kill_tree(proc)


# ------------------------------------------------------------ background jobs
class Job:
    def __init__(self, jid: int, command: str, cwd: str | None):
        self.id, self.command, self.cwd = jid, command, cwd
        self.output: deque[str] = deque(maxlen=400)
        self.started = time.strftime("%H:%M:%S")
        self.proc = subprocess.Popen(
            _shell(command), cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
        )
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        assert self.proc.stdout
        for line in self.proc.stdout:
            self.output.append(line.rstrip())

    @property
    def status(self) -> str:
        code = self.proc.poll()
        return "running" if code is None else f"exited ({code})"


JOBS: dict[int, Job] = {}


def start_job(command: str, cwd: str | None) -> str:
    jid = max(JOBS, default=0) + 1
    JOBS[jid] = Job(jid, command, cwd)
    time.sleep(1.5)
    tail = "\n".join(list(JOBS[jid].output)[-20:])
    return f"Started background job #{jid} ({JOBS[jid].status}).\nFirst output:\n{tail}"


@registry.tool(
    "check_job",
    "Show status and recent output of a background job, or list all jobs if no id.",
    {"job_id": S("Job id", "integer"), "lines": S("Lines of output", "integer")},
    category="dev",
)
def check_job(job_id: int = 0, lines: int = 40) -> str:
    if not job_id:
        if not JOBS:
            return "No background jobs."
        return "\n".join(f"#{j.id} [{j.status}] {j.command} (started {j.started})" for j in JOBS.values())
    j = JOBS.get(job_id)
    if not j:
        return f"No job #{job_id}."
    return f"#{j.id} [{j.status}] {j.command}\n" + "\n".join(list(j.output)[-lines:])


@registry.tool(
    "stop_job",
    "Stop a running background job.",
    {"job_id": S("Job id", "integer")},
    ["job_id"],
    category="dev",
)
def stop_job(job_id: int) -> str:
    j = JOBS.get(job_id)
    if not j:
        return f"No job #{job_id}."
    subprocess.run(["taskkill", "/PID", str(j.proc.pid), "/T", "/F"], capture_output=True)
    return f"Stopped job #{job_id}."


@registry.tool(
    "project_overview",
    "Summarize a code project: detected stack, key files, run/test commands, git status, folder tree.",
    {"path": S("Project folder")},
    ["path"],
    category="dev",
)
def project_overview(path: str) -> dict:
    root = resolve(path)
    if not root.is_dir():
        return {"error": f"Not a directory: {root}"}
    markers = {
        "package.json": "Node.js", "pyproject.toml": "Python", "requirements.txt": "Python",
        "Cargo.toml": "Rust", "go.mod": "Go", "pom.xml": "Java/Maven", "build.gradle": "Java/Gradle",
        "*.sln": ".NET", "CMakeLists.txt": "C/C++", "manage.py": "Django", "Dockerfile": "Docker",
    }
    stack = sorted({v for k, v in markers.items() if list(root.glob(k))})
    info: dict = {"path": str(root), "stack": stack}
    pkg = root / "package.json"
    if pkg.exists():
        import json

        try:
            info["npm_scripts"] = json.loads(pkg.read_text(encoding="utf-8")).get("scripts", {})
        except ValueError:
            pass
    readme = next(iter(root.glob("README*")), None)
    if readme:
        info["readme_head"] = readme.read_text(encoding="utf-8", errors="replace")[:1500]
    skip = {"node_modules", ".git", ".venv", "venv", "__pycache__", "dist", "build", ".next"}
    tree: list[str] = []

    def walk(d: Path, depth: int) -> None:
        if depth > 2 or len(tree) > 120:
            return
        for e in sorted(d.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
            if e.name in skip or e.name.startswith("."):
                continue
            tree.append("  " * depth + e.name + ("/" if e.is_dir() else ""))
            if e.is_dir():
                walk(e, depth + 1)

    walk(root, 0)
    info["tree"] = tree
    if (root / ".git").exists():
        r = subprocess.run(["git", "status", "--short", "--branch"], cwd=root, capture_output=True, text=True)
        info["git"] = r.stdout[:2000]
    return info
