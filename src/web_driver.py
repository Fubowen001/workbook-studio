"""DrissionPage-backed browser driver with a Playwright-like surface for bizwar_web."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Callable

from .system_browser import chromium_user_data_dir, resolve_chromium_executable

try:
    from DrissionPage import Chromium, ChromiumOptions
except ImportError:  # pragma: no cover - optional until pip install
    Chromium = None  # type: ignore[misc, assignment]
    ChromiumOptions = None  # type: ignore[misc, assignment]


class DriverTimeoutError(TimeoutError):
    """Raised when a browser operation times out."""


_ARROW_TWO = re.compile(r"^\((\w+)\s*,\s*(\w+)\)\s*=>\s*(.+)$", re.DOTALL)
_ARROW_ONE = re.compile(r"^\((\w+)\)\s*=>\s*(.+)$", re.DOTALL)


def _convert_playwright_arrow_js(
    script: str,
    extra_args: tuple[Any, ...],
    *,
    element_context: bool,
) -> str:
    """Convert Playwright element/page.evaluate arrow scripts for DrissionPage run_js."""
    text = script.strip()

    match = _ARROW_TWO.match(text)
    if match:
        first, second, body = match.group(1), match.group(2), match.group(3).strip()
        if element_context:
            body = re.sub(rf"\b{re.escape(first)}\b", "this", body)
        if extra_args:
            body = re.sub(rf"\b{re.escape(second)}\b", "arguments[0]", body)
        return _unwrap_arrow_body(body)

    match = _ARROW_ONE.match(text)
    if match:
        param, body = match.group(1), match.group(2).strip()
        if element_context:
            body = re.sub(rf"\b{re.escape(param)}\b", "this", body)
        elif extra_args:
            body = re.sub(rf"\b{re.escape(param)}\b", "arguments[0]", body)
        return _unwrap_arrow_body(body)

    return text


def _unwrap_arrow_body(body: str) -> str:
    body = body.strip()
    if body.startswith("{"):
        inner = body[1:].rstrip()
        if inner.endswith("}"):
            inner = inner[:-1]
        return inner.strip()
    expr = body.rstrip(";")
    return f"return {expr};"


class BrowserSession:
    """Minimal stand-in for Playwright BrowserContext (persistent profile keeps cookies)."""

    def __init__(self, profile_dir: str) -> None:
        self._profile_dir = profile_dir

    def storage_state(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"source": "persistent_profile", "profile_dir": self._profile_dir}, handle)


class WebLocator:
    def __init__(
        self,
        page: "WebPage",
        selector: str,
        *,
        parent: Any = None,
        index: int | None = None,
    ) -> None:
        self.page = page
        self._page = page
        self._selector = selector
        self._parent = parent
        self._index = index

    def locator(self, selector: str) -> "WebLocator":
        parent = self._first_element(timeout=0.4, required=False)
        return WebLocator(self._page, selector, parent=parent)

    @property
    def first(self) -> "WebLocator":
        if self._index is not None:
            return self
        return WebLocator(self._page, self._selector, parent=self._parent, index=0)

    def nth(self, index: int) -> "WebLocator":
        return WebLocator(self._page, self._selector, parent=self._parent, index=index)

    def count(self) -> int:
        return len(self._elements(timeout=0.45))

    def wait_for(self, *, state: str = "visible", timeout: float = 30000) -> None:
        deadline = time.time() + timeout / 1000
        while time.time() < deadline:
            elements = self._elements(timeout=0.2)
            if elements:
                if state in ("attached", "visible"):
                    return
            time.sleep(0.1)
        raise DriverTimeoutError(f"等待元素超时：{self._selector} ({state})")

    def evaluate(self, script: str, *args: Any) -> Any:
        element = self._first_element(required=True)
        js = _convert_playwright_arrow_js(script, args, element_context=True)
        if args:
            return element.run_js(js, *args)
        return element.run_js(js)

    def input_value(self) -> str:
        element = self._first_element(required=True)
        value = element.attr("value")
        if value is not None:
            return str(value)
        try:
            return str(element.run_js("return this.value ?? ''"))
        except Exception:
            return ""

    def inner_text(self) -> str:
        element = self._first_element(required=True)
        return str(element.text or "").strip()

    def fill(self, text: str) -> None:
        element = self._first_element(required=True)
        try:
            element.clear()
        except Exception:
            pass
        element.input(text)

    def click(self) -> None:
        self._first_element(required=True).click()

    def scroll_into_view_if_needed(self, *, timeout: float = 30000) -> None:
        deadline = time.time() + timeout / 1000
        while time.time() < deadline:
            element = self._first_element(timeout=0.5, required=False)
            if element is not None:
                try:
                    element.run_js(
                        "this.scrollIntoView({block: 'center', inline: 'center'})"
                    )
                except Exception:
                    pass
                return
            time.sleep(0.1)
        raise DriverTimeoutError(f"等待元素超时：{self._selector} (scroll)")

    def is_checked(self) -> bool:
        element = self._first_element(required=True)
        try:
            return bool(element.states.is_checked)
        except Exception:
            return bool(element.run_js("return !!this.checked"))

    def set_checked(self, checked: bool) -> None:
        current = self.is_checked()
        if current != checked:
            self.click()

    def check(self) -> None:
        self.set_checked(True)

    def select_option(self, *, value: str | None = None, label: str | None = None, timeout: float = 1200) -> None:
        element = self._first_element(required=True, timeout=timeout / 1000)
        if value is not None:
            resolved = self.evaluate(
                """(el, wanted) => {
                    const wants = String(wanted ?? "").trim();
                    for (const opt of Array.from(el.options || [])) {
                        if (String(opt.value).trim() === wants || String(opt.text).trim() === wants) {
                            return opt.value;
                        }
                    }
                    return null;
                }""",
                value,
            )
            if resolved is not None:
                self.evaluate(
                    """(el, v) => {
                        el.value = String(v);
                        el.dispatchEvent(new Event('change', { bubbles: true }));
                        el.dispatchEvent(new Event('input', { bubbles: true }));
                    }""",
                    resolved,
                )
                return
        if label is not None:
            resolved = self.evaluate(
                """(el, wanted) => {
                    const wants = String(wanted ?? "").trim();
                    for (const opt of Array.from(el.options || [])) {
                        if (String(opt.text).trim() === wants) return opt.value;
                    }
                    return null;
                }""",
                label,
            )
            if resolved is None:
                raise DriverTimeoutError(f"下拉框无匹配选项：{label}")
            self.evaluate(
                """(el, v) => {
                    el.value = String(v);
                    el.dispatchEvent(new Event('change', { bubbles: true }));
                }""",
                resolved,
            )

    def dispatch_event(self, event: str) -> None:
        element = self._first_element(required=True)
        element.run_js(
            f"this.dispatchEvent(new Event({json.dumps(event)}, {{ bubbles: true }}))"
        )

    def get_attribute(self, name: str) -> str | None:
        element = self._first_element(required=True)
        value = element.attr(name)
        return None if value is None else str(value)

    def _to_dp_selector(self, selector: str) -> str:
        text = selector.strip()
        if text.startswith("xpath="):
            return f"xpath:{text[6:]}"
        if text.startswith("//"):
            return f"xpath:{text}"
        if text.startswith("text="):
            return f"text:{text[5:]}"
        if ":has-text(" in text:
            match = re.search(r":has-text\('([^']*)'\)", text)
            if match:
                return f"text:{match.group(1)}"
        if text.startswith("tag:") or text.startswith("css:") or text.startswith("text:"):
            return text
        # DrissionPage 需要显式 css: 前缀才能正确解析复合选择器（如 #decisions table）
        return f"css:{text}"

    def _elements(self, *, timeout: float = 5) -> list[Any]:
        tab = self._page._tab
        selector = self._to_dp_selector(self._selector)
        if self._parent is not None:
            try:
                found = self._parent.eles(selector, timeout=timeout)
            except TypeError:
                found = self._parent.eles(selector)
        else:
            try:
                found = tab.eles(selector, timeout=timeout)
            except TypeError:
                found = tab.eles(selector)
        items = list(found or [])
        if self._index is not None:
            if len(items) > self._index:
                return [items[self._index]]
            return []
        return items

    def _first_element(self, *, timeout: float = 5, required: bool = True) -> Any:
        items = self._elements(timeout=timeout)
        if items:
            return items[0]
        if required:
            raise DriverTimeoutError(f"元素不存在：{self._selector}")
        return None


class WebPage:
    def __init__(self, browser: Any, tab: Any, profile_dir: str) -> None:
        self._browser = browser
        self._tab = tab
        self._profile_dir = profile_dir
        self.context = BrowserSession(profile_dir)

    def locator(self, selector: str) -> WebLocator:
        return WebLocator(self, selector)

    def get_by_role(self, role: str, *, name: str = "") -> WebLocator:
        if role == "button" and name:
            return self.locator(f"tag:button@text():{name}")
        if role == "button":
            return self.locator("tag:button")
        return self.locator(f"tag:{role}")

    def get_by_text(self, text: str) -> WebLocator:
        return self.locator(f"text:{text}")

    def goto(self, url: str, *, wait_until: str = "domcontentloaded") -> None:
        self._tab.get(url)
        try:
            self._tab.wait.doc_loaded()
        except Exception:
            pass
        # Decision pages inject #decisions after the document is ready; a short
        # settle avoids acting on a blank/stale shell from the previous submit.
        if wait_until == "networkidle":
            time.sleep(0.4)
        else:
            time.sleep(0.25)

    def wait_for_timeout(self, delay_ms: int) -> None:
        if delay_ms > 0:
            time.sleep(delay_ms / 1000)

    def wait_for_load_state(self, state: str = "load", *, timeout: float = 30000) -> None:
        deadline = time.time() + timeout / 1000
        while time.time() < deadline:
            try:
                self._tab.wait.doc_loaded()
                if state == "networkidle":
                    time.sleep(0.35)
                return
            except Exception:
                time.sleep(0.12)
        raise DriverTimeoutError(f"等待页面状态超时：{state}")

    def evaluate(self, script: str, arg: Any = None) -> Any:
        args = () if arg is None else (arg,)
        js = _convert_playwright_arrow_js(script, args, element_context=False)
        if args:
            return self._tab.run_js(js, *args)
        return self._tab.run_js(js)

    def screenshot(self, *, path: str, full_page: bool = True) -> None:
        try:
            self._tab.get_screenshot(path=path, full_page=full_page)
        except TypeError:
            self._tab.get_screenshot(path)

    def on(self, event: str, handler: Callable[..., None]) -> None:
        if event != "dialog":
            return
        auto_accept = True

        def _wrapped(dialog: Any) -> None:
            handler(dialog)

        self._dialog_handler = _wrapped
        try:
            self._tab.set.auto_handle_alert(auto_accept)
        except Exception:
            pass

    def close(self) -> None:
        try:
            self._browser.quit()
        except Exception:
            pass


def _profile_debug_port(profile_path: str) -> int:
    port_file = os.path.join(profile_path, ".local_port")
    if os.path.isfile(port_file):
        try:
            port = int(Path(port_file).read_text(encoding="utf-8").strip())
            if 1024 <= port <= 65535:
                return port
        except ValueError:
            pass
    port = 19222 + (abs(hash(profile_path)) % 8000)
    os.makedirs(profile_path, exist_ok=True)
    Path(port_file).write_text(str(port), encoding="utf-8")
    return port


def open_local_browser(
    preset: str = "default",
    custom_path: str = "",
    profile_dir: str = "state/browser_profile",
    *,
    use_daily_profile: bool = False,
) -> WebPage:
    if Chromium is None or ChromiumOptions is None:
        raise RuntimeError(
            "未安装 DrissionPage。请运行：pip install DrissionPage"
        )
    executable = resolve_chromium_executable(preset, custom_path)
    if not executable:
        raise RuntimeError(
            "自动录入/导出需要本机安装 Chrome 或 Edge。"
            "请在项目设置中选择 Chrome / Edge，或安装对应浏览器后重试。"
        )

    profile_path = os.path.abspath(profile_dir)
    os.makedirs(profile_path, exist_ok=True)
    debug_port = _profile_debug_port(profile_path)

    options = ChromiumOptions(read_file=False)
    options.set_browser_path(executable)
    if use_daily_profile:
        daily_data = chromium_user_data_dir(preset, executable)
        if daily_data:
            options.set_user_data_path(daily_data)
            options.set_argument("--profile-directory=Default")
        else:
            options.set_user_data_path(profile_path)
    else:
        options.set_user_data_path(profile_path)
    # 固定端口 + 固定 profile；切勿在 set_user_data_path 之后调用 auto_port()，否则会清空登录态
    options.set_local_port(debug_port)
    options.set_argument("--start-maximized")
    options.set_argument("--disable-popup-blocking")

    browser = Chromium(addr_or_opts=options)
    tab = browser.latest_tab
    try:
        tab.set.auto_handle_alert(True)
    except Exception:
        pass
    return WebPage(browser, tab, profile_path)


def run_with_browser(
    fn: Callable[[WebPage], Any],
    *,
    preset: str = "default",
    custom_path: str = "",
    profile_dir: str = "state/browser_profile",
    use_daily_profile: bool = False,
    keep_open: bool = True,
) -> Any:
    page = open_local_browser(
        preset,
        custom_path,
        profile_dir,
        use_daily_profile=use_daily_profile,
    )
    try:
        return fn(page)
    finally:
        if not keep_open:
            page.close()
