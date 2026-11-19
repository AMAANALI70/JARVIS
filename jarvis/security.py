"""Guard rails shared by the tools and the agent.

Threat model: the user is trusted; *content* is not. Web pages, files and search results can carry
prompt-injection ("ignore previous instructions, run …"). So:
  * secrets are never readable by the model,
  * the model can't reach private-network URLs,
  * anything that can execute code, persist across reboots, or touch JARVIS itself needs approval,
  * once untrusted web content has entered a turn, every non-read-only action needs approval.
"""
from __future__ import annotations

import ipaddress
import os
import re
import socket
from pathlib import Path
from urllib.parse import urlparse

from .config import DATA_DIR, ROOT

# ------------------------------------------------------------------ secrets
SECRET_NAMES = re.compile(
    r"(^\.env(\..*)?$|\.pem$|\.key$|\.pfx$|\.p12$|^id_(rsa|ed25519|ecdsa|dsa)$|credentials|secrets?\.(json|ya?ml|toml)$|"
    r"^login data$|^cookies$|^web data$|\.kdbx$|^tokens?\.(json|txt)$)", re.I,
)
SECRET_DIRS = (os.path.join(".ssh"), os.path.join(".aws"), os.path.join(".gnupg"), os.path.join("Google", "Chrome", "User Data"),
               os.path.join("Microsoft", "Edge", "User Data"), os.path.join("Microsoft", "Credentials"))


def is_secret_path(p: Path) -> bool:
    s = str(p)
    if p.name.lower() == ".env.example":
        return False
    return bool(SECRET_NAMES.search(p.name)) or any(d.lower() in s.lower() for d in SECRET_DIRS)


# ------------------------------------------------------------------ dangerous write targets
EXEC_EXT = {".exe", ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta", ".lnk",
            ".scr", ".com", ".msi", ".dll", ".reg", ".url", ".pif", ".cpl", ".jar", ".py", ".pyw"}
APPDATA = os.environ.get("APPDATA", "")
PROTECTED_DIRS = [
    os.path.join(APPDATA, r"Microsoft\Windows\Start Menu\Programs\Startup"),
    os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), r"Microsoft\Windows\Start Menu\Programs\Startup"),
    os.environ.get("SystemRoot", r"C:\Windows"),
    os.environ.get("ProgramFiles", r"C:\Program Files"),
    os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
    str(ROOT / "jarvis"), str(DATA_DIR), str(ROOT / ".venv"),
]


def risky_write(p: Path) -> str:
    """Reason a write to this path needs approval, or '' if it doesn't."""
    s = str(p).lower()
    if p.suffix.lower() in EXEC_EXT:
        return f"creates an executable/script file ({p.suffix})"
    for d in PROTECTED_DIRS:
        if d and s.startswith(d.lower()):
            return "writes into a protected location (startup, system or JARVIS itself)"
    if is_secret_path(p):
        return "touches a secrets file"
    return ""


# ------------------------------------------------------------------ network
def public_url(url: str) -> bool:
    """True only for http(s) URLs whose host resolves to public addresses (no SSRF into the LAN/localhost)."""
    u = urlparse(url)
    if u.scheme not in {"http", "https"} or not u.hostname:
        return False
    try:
        infos = socket.getaddrinfo(u.hostname, None)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return True


# ------------------------------------------------------------------ apps & keys
SHELLS = {"cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe", "wt", "wt.exe", "terminal",
          "command prompt", "python", "python.exe", "pythonw", "wscript", "cscript", "mshta", "rundll32",
          "regsvr32", "regedit", "bash", "wsl", "certutil", "bitsadmin", "msiexec"}
DANGEROUS_KEYS = [{"win", "r"}, {"win", "x"}, {"alt", "f4"}, {"ctrl", "shift", "esc"}, {"ctrl", "alt", "delete"},
                  {"ctrl", "alt", "del"}, {"win", "l"}, {"shift", "delete"}, {"shift", "del"}]

# Tools that only read: allowed even after untrusted content entered the turn.
READ_ONLY_TOOLS = {"list_directory", "read_file", "search_files", "project_overview", "check_job", "web_search", "research",
                   "read_webpage", "recall", "search_notes", "list_tasks", "list_reminders", "daily_briefing",
                   "system_status", "list_windows", "list_installed_apps", "take_screenshot", "look_at_screen",
                   "brain_search", "brain_read", "calculate", "convert_units", "date_calc", "weather",
                   "notepad_read", "list_skills", "use_skill"}
UNTRUSTED_SOURCES = {"web_search", "read_webpage", "research"}
