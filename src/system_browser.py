from __future__ import annotations

import os
import shutil
import subprocess
import webbrowser
from pathlib import Path
from urllib.parse import urlparse

BROWSER_PRESETS: dict[str, list[str]] = {
    "chrome": [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ],
    "msedge": [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ],
    "firefox": [
        r"C:\Program Files\Mozilla Firefox\firefox.exe",
        r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe",
    ],
}

BROWSER_LABELS = {
    "default": "系统默认浏览器",
    "chrome": "Google Chrome",
    "msedge": "Microsoft Edge",
    "firefox": "Firefox",
    "custom": "自定义路径",
}


def list_browser_choices() -> list[tuple[str, str]]:
    return [(key, BROWSER_LABELS[key]) for key in BROWSER_LABELS]


def find_browser_executable(preset: str, custom_path: str = "") -> str | None:
    if preset == "custom":
        path = custom_path.strip()
        return path if path and Path(path).exists() else None
    if preset == "default":
        return None
    for candidate in BROWSER_PRESETS.get(preset, []):
        if Path(candidate).exists():
            return candidate
    found = shutil.which(preset)
    return found


def chromium_user_data_dir(preset: str, executable: str = "") -> str | None:
    local = os.environ.get("LOCALAPPDATA", "")
    if not local:
        return None
    exe = (executable or "").lower()
    if preset == "msedge" or "msedge" in exe or "edge" in exe:
        path = Path(local) / "Microsoft" / "Edge" / "User Data"
        return str(path) if path.exists() else None
    path = Path(local) / "Google" / "Chrome" / "User Data"
    return str(path) if path.exists() else None


def resolve_chromium_executable(preset: str, custom_path: str = "") -> str | None:
    if preset == "firefox":
        return None
    if preset == "custom":
        path = custom_path.strip()
        return path if path and Path(path).exists() else None
    if preset in ("chrome", "msedge"):
        return find_browser_executable(preset, custom_path)
    for candidate in ("chrome", "msedge"):
        found = find_browser_executable(candidate, "")
        if found:
            return found
    return None


def open_url(url: str, preset: str = "default", custom_path: str = "") -> str:
    """Open URL in the user's local browser. Returns a short description for logging."""
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() == "file":
        raise ValueError("本机浏览器点选仅支持 live 业务站 URL，不支持 file:// 本地 HTML")
    executable = find_browser_executable(preset, custom_path)
    if executable:
        subprocess.Popen([executable, "--new-window", url], close_fds=True)  # noqa: S603
        return executable
    if os.name == "nt":
        os.startfile(url)  # type: ignore[attr-defined]  # noqa: S606
        return "系统默认应用"
    webbrowser.open(url, new=2)
    return "系统默认浏览器"
