from __future__ import annotations

import os
import threading
from typing import Any

from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright


class PersistentBrowser:
    """Launch local Chrome once and keep it open across tasks."""

    def __init__(self, profile_dir: str = "state/chrome_profile") -> None:
        self.profile_dir = profile_dir
        self._playwright: Playwright | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self._lock = threading.Lock()

    @property
    def is_open(self) -> bool:
        return self._context is not None

    def open(self, channel: str | None = "chrome") -> Page:
        with self._lock:
            if self._context is not None and self._page is not None:
                return self._page

            os.makedirs(self.profile_dir, exist_ok=True)
            self._playwright = sync_playwright().start()
            kwargs: dict[str, Any] = {
                "user_data_dir": os.path.abspath(self.profile_dir),
                "headless": False,
                "viewport": None,
                "args": ["--start-maximized"],
            }
            if channel:
                kwargs["channel"] = channel

            self._context = self._playwright.chromium.launch_persistent_context(**kwargs)
            self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
            return self._page

    def get_page(self) -> Page:
        if self._page is None:
            raise RuntimeError("浏览器未打开，请先点击「打开 Chrome」")
        return self._page

    def close(self) -> None:
        with self._lock:
            if self._context is not None:
                try:
                    self._context.close()
                except Exception:
                    pass
                self._context = None
            if self._playwright is not None:
                try:
                    self._playwright.stop()
                except Exception:
                    pass
                self._playwright = None
            self._page = None
