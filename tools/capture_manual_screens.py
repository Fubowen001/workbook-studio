"""Capture GUI screenshots (DPI-aware screen grab)."""
from __future__ import annotations

import ctypes
import time
from pathlib import Path

import win32con
import win32gui
from PIL import ImageGrab
from pywinauto import Application

# Make process DPI aware so GetWindowRect matches ImageGrab pixels
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "images"
OUT.mkdir(parents=True, exist_ok=True)


def find_hwnd() -> int:
    found: list[int] = []

    def enum_handler(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        if title == "workbook-studio" or "workbook-studio" in title.lower():
            found.append(hwnd)

    win32gui.EnumWindows(enum_handler, None)
    if not found:
        raise RuntimeError("workbook-studio window not found")
    return found[0]


def grab(hwnd: int, name: str) -> Path:
    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(0.5)
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    print(f"rect {name}: {(left, top, right, bottom)}")
    img = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
    path = OUT / name
    img.save(path)
    extrema = img.convert("L").getextrema()
    print(f"saved {path} size={img.size} brightness={extrema}")
    return path


def click_nav(app: Application, label: str) -> None:
    win = app.window(title_re=".*workbook-studio.*")
    win.set_focus()
    item = win.child_window(title=label, control_type="ListItem")
    item.click_input()
    time.sleep(0.7)


def main() -> None:
    hwnd = find_hwnd()
    app = Application(backend="uia").connect(handle=hwnd)

    grab(hwnd, "01-home.png")

    pages = [
        ("项目设置", "02-project-settings.png"),
        ("Excel Sheet 配置", "03-excel-sheet.png"),
        ("页面管理", "04-pages.png"),
        ("录入项配置", "05-import-flow.png"),
        ("任务运行", "06-task-run.png"),
        ("配置导入", "07-config-import.png"),
        ("项目设置", "08-project-settings-match.png"),
    ]
    for label, filename in pages:
        try:
            click_nav(app, label)
        except Exception as exc:
            print(f"nav fail {label}: {exc}")
        grab(hwnd, filename)


if __name__ == "__main__":
    main()
