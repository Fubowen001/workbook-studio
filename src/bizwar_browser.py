from __future__ import annotations

import threading

from .web_driver import WebPage, open_local_browser


def _is_disconnect_error(exc: BaseException) -> bool:
    text = str(exc)
    markers = (
        "连接已断开",
        "与页面的连接",
        "disconnected",
        "target closed",
        "TargetClosed",
        "no such window",
        "chrome not reachable",
        "invalid session",
        "浏览器已关闭",
    )
    lowered = text.lower()
    return any(marker.lower() in lowered for marker in markers)


class PersistentBrowser:
    """Control the user's local Chrome/Edge via DrissionPage (cookies persist in profile_dir)."""

    def __init__(self, profile_dir: str = "state/browser_profile") -> None:
        self.profile_dir = profile_dir
        self._page: WebPage | None = None
        self._lock = threading.Lock()

    @property
    def is_open(self) -> bool:
        return self._page is not None and self._page_alive(self._page)

    def _page_alive(self, page: WebPage) -> bool:
        try:
            tab = page._tab
            _ = getattr(tab, "url", None)
            if hasattr(tab, "states"):
                try:
                    is_alive = getattr(tab.states, "is_alive", None)
                    if callable(is_alive):
                        return bool(is_alive())
                    if is_alive is not None:
                        return bool(is_alive)
                except Exception:
                    pass
            return True
        except Exception:
            return False

    def open(
        self,
        channel: str | None = "chrome",
        *,
        preset: str | None = None,
        custom_path: str = "",
        use_daily_profile: bool = False,
        force_new: bool = False,
    ) -> WebPage:
        browser_preset = preset or channel or "default"
        with self._lock:
            if not force_new and self._page is not None and self._page_alive(self._page):
                return self._page
            # Drop stale handle; open_local_browser reconnects via the fixed debug port.
            self._page = None
            self._page = open_local_browser(
                browser_preset,
                custom_path,
                profile_dir=self.profile_dir,
                use_daily_profile=use_daily_profile,
            )
            return self._page

    def navigate(
        self,
        url: str,
        *,
        preset: str | None = None,
        custom_path: str = "",
        use_daily_profile: bool = False,
        channel: str | None = "chrome",
    ) -> WebPage:
        page = self.open(
            channel=channel,
            preset=preset,
            custom_path=custom_path,
            use_daily_profile=use_daily_profile,
        )
        try:
            page.goto(url)
            return page
        except Exception as exc:
            if not _is_disconnect_error(exc):
                raise
            # Browser window was closed; drop the stale handle and reopen.
            page = self.open(
                channel=channel,
                preset=preset,
                custom_path=custom_path,
                use_daily_profile=use_daily_profile,
                force_new=True,
            )
            page.goto(url)
            return page

    def get_page(self) -> WebPage:
        if self._page is None or not self._page_alive(self._page):
            self._page = None
            raise RuntimeError("浏览器未连接，请先打开网站或开始录入/导出任务")
        return self._page

    def detach(self) -> None:
        """Release the driver handle without closing the browser window."""
        with self._lock:
            self._page = None

    def close(self) -> None:
        self.detach()
