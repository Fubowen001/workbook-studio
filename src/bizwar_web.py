from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from typing import Any, Callable, Literal

from playwright.sync_api import Browser, BrowserContext, Page, Playwright, sync_playwright

UserAction = Literal["retry", "continue", "skip", "done", "quit"]


@dataclass(frozen=True)
class BizwarContext:
    base_url: str
    gameid: str
    teamid: str
    periodid: str
    mode: str = "old"
    type_: str = "raw"

    def decision_url(self, part: str) -> str:
        return (
            f"{self.base_url}/games/decision?"
            f"gameid={self.gameid}&mode={self.mode}&part={part}"
            f"&periodid={self.periodid}&teamid={self.teamid}&type={self.type_}"
        )


def _ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)


def _now_ts() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def attach_dialog_handler(
    page: Page,
    log: list[dict[str, Any]],
    *,
    auto_accept: bool = True,
    on_dialog: Callable[[str], None] | None = None,
) -> None:
    def handler(dialog):
        entry = {"t": "dialog", "type": dialog.type, "message": dialog.message}
        log.append(entry)
        if on_dialog:
            on_dialog(dialog.message)
        if auto_accept:
            dialog.accept()
        else:
            dialog.dismiss()

    page.on("dialog", handler)


def launch_browser(playwright: Playwright, headless: bool, channel: str | None = None) -> Browser:
    kwargs: dict[str, Any] = {"headless": headless}
    if channel:
        kwargs["channel"] = channel
    return playwright.chromium.launch(**kwargs)


def new_context(browser: Browser, storage_state: str | None = None) -> BrowserContext:
    kwargs: dict[str, Any] = {}
    if storage_state and os.path.isfile(storage_state):
        kwargs["storage_state"] = storage_state
    return browser.new_context(**kwargs)


def open_page(
    browser: Browser,
    *,
    storage_state: str | None = None,
) -> tuple[BrowserContext, Page]:
    ctx = new_context(browser, storage_state)
    return ctx, ctx.new_page()


def save_storage_state(ctx: BrowserContext, path: str) -> None:
    _ensure_dir(os.path.dirname(os.path.abspath(path)) or ".")
    ctx.storage_state(path=path)


def is_logged_in(page: Page) -> bool:
    if page.locator("#welcome_user").count() > 0:
        return True
    if page.locator("a[href*='/games/mygames']").count() > 0:
        return True
    return False


def goto_and_wait(page: Page, url: str) -> None:
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_load_state("networkidle")


def ensure_logged_in(
    page: Page,
    base_url: str,
    *,
    storage_state_path: str,
    ctx_browser: BrowserContext,
    timeout_sec: int = 600,
) -> None:
    """Open site; if not logged in, wait for manual login then save state."""
    goto_and_wait(page, base_url.rstrip("/") + "/")
    if is_logged_in(page):
        print("已检测到登录状态，继续执行。", flush=True)
        return

    print("未检测到登录，请在 Chrome 中手动登录…", flush=True)
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if is_logged_in(page):
            save_storage_state(ctx_browser, storage_state_path)
            print(f"登录成功，登录态已保存：{storage_state_path}", flush=True)
            return
        page.wait_for_timeout(1000)

    raise TimeoutError("等待登录超时，请重试")


def wait_for_manual_login(page: Page, base_url: str, timeout_sec: int = 300) -> None:
    goto_and_wait(page, base_url.rstrip("/") + "/")
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if is_logged_in(page):
            return
        page.wait_for_timeout(1000)
    raise TimeoutError("等待登录超时，请重试 login 命令")


def fill_input(page: Page, css: str, value: Any) -> None:
    locator = page.locator(css)
    locator.wait_for(state="visible", timeout=15000)
    locator.fill("")
    locator.fill(str(value))
    locator.dispatch_event("change")


def read_field_value(page: Page, css: str, field_type: str = "input") -> str:
    if field_type == "xpath_text":
        locator = page.locator(f"xpath={css}")
    else:
        locator = page.locator(css)
    locator.wait_for(state="attached", timeout=15000)
    if field_type == "input":
        return locator.input_value()
    if field_type in ("text", "xpath_text"):
        return locator.inner_text().strip()
    raise ValueError(f"Unsupported field_type: {field_type}")


def locator_for(page: Page, selector: str):
    if selector.strip().startswith("//"):
        return page.locator(f"xpath={selector}")
    return page.locator(selector)


def click_submit_by_text(page: Page, submit_text: str) -> None:
    if not submit_text:
        raise ValueError("submit text is empty in config")
    button = page.locator(f"input[type='submit'][value='{submit_text}']")
    if button.count() == 0:
        button = page.get_by_role("button", name=submit_text)
    button.first.wait_for(state="visible", timeout=15000)
    button.first.click()


def click_submit_by_rule(page: Page, *, mode: str, submit_text: str = "", selector: str = "") -> None:
    if mode == "none":
        return
    if mode == "selector":
        if not selector:
            raise ValueError("submit selector is empty in config")
        button = locator_for(page, selector)
        button.first.wait_for(state="visible", timeout=15000)
        button.first.click()
        return
    click_submit_by_text(page, submit_text)


def take_debug_artifacts(page: Page, out_dir: str, prefix: str, extra: dict[str, Any]) -> None:
    _ensure_dir(out_dir)
    ts = _now_ts()
    shot_path = os.path.join(out_dir, f"{prefix}-{ts}.png")
    json_path = os.path.join(out_dir, f"{prefix}-{ts}.json")
    try:
        page.screenshot(path=shot_path, full_page=True)
    except Exception:
        pass
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(extra, f, ensure_ascii=False, indent=2)


def wait_after_submit(page: Page) -> None:
    page.wait_for_load_state("networkidle")
    page.locator("#notice").wait_for(state="visible", timeout=15000)


def wait_after_action(page: Page, *, mode: str, selector: str = "") -> None:
    if mode == "none":
        return
    if mode == "selector":
        if not selector:
            raise ValueError("wait selector is empty in config")
        page.wait_for_load_state("networkidle")
        locator_for(page, selector).first.wait_for(state="visible", timeout=15000)
        return
    if mode == "networkidle":
        page.wait_for_load_state("networkidle")
        return
    wait_after_submit(page)


def is_part_completed(page: Page, part: str) -> bool:
    row = page.locator(f"a[href*='part={part}']").first.locator("xpath=ancestor::tr[1]")
    if row.count() == 0:
        return False
    return row.locator("img[alt='Accept']").count() > 0


def check_success_by_rule(page: Page, *, mode: str, selector: str = "", part: str = "") -> bool:
    if mode == "none":
        return True
    if mode == "selector":
        if not selector:
            raise ValueError("success selector is empty in config")
        locator = locator_for(page, selector).first
        locator.wait_for(state="visible", timeout=15000)
        return locator.count() > 0
    if mode == "text":
        if not selector:
            raise ValueError("success text is empty in config")
        locator = page.get_by_text(selector).first
        locator.wait_for(state="visible", timeout=15000)
        return locator.count() > 0
    if not part:
        return True
    return is_part_completed(page, part)


def assert_previous_parts_done(page: Page, parts: list[str], current_index: int) -> None:
    for i in range(current_index):
        part = parts[i]
        if not is_part_completed(page, part):
            raise RuntimeError(f"前序页面未完成：序号 {i} part={part}")


def prompt_user_action(error: str | None = None) -> UserAction:
    """Wait for user to inspect browser and choose next action."""
    print("\n" + "=" * 60, flush=True)
    if error:
        print(f"遇到问题：{error}", flush=True)
    print("请在浏览器中查看并处理问题，然后输入指令：", flush=True)
    print("  retry (r)  — 重试当前页面", flush=True)
    print("  continue (c) — 从当前页面继续（不重试已完成的填写）", flush=True)
    print("  done (d)   — 我已在浏览器中手动完成当前页，跳到下一页", flush=True)
    print("  skip (s)   — 跳过当前页", flush=True)
    print("  quit (q)   — 保存进度并退出", flush=True)
    print("=" * 60, flush=True)

    mapping = {
        "retry": "retry", "r": "retry",
        "continue": "continue", "c": "continue",
        "done": "done", "d": "done",
        "skip": "skip", "s": "skip",
        "quit": "quit", "q": "quit",
    }
    while True:
        try:
            raw = input(">>> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return "quit"
        action = mapping.get(raw)
        if action:
            return action  # type: ignore[return-value]
        print("无效指令，请输入 retry / continue / done / skip / quit", flush=True)


def run_with_playwright(
    headless: bool,
    fn: Callable[[Browser], Any],
    *,
    keep_open: bool = True,
    channel: str | None = "chrome",
) -> Any:
    playwright = sync_playwright().start()
    browser = launch_browser(playwright, headless=headless, channel=channel)
    try:
        return fn(browser)
    finally:
        if keep_open and not headless:
            try:
                input("\n任务结束，浏览器保持打开。按 Enter 后关闭…")
            except (EOFError, KeyboardInterrupt):
                pass
        browser.close()
        playwright.stop()
