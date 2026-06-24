from __future__ import annotations

import sys

if __name__ == "__main__":
    print("run_first4.py 已弃用，请使用：")
    print("  python run.py login")
    print("  python run.py import --excel <路径>")
    print("  python run.py export --excel <路径>")
    sys.exit(1)

# --- legacy code below (kept for reference) ---

import argparse
import json
import os
import sys
from typing import Any

from src.bizwar_config import load_config
from src.bizwar_excel import ExcelBook, cast_value, combine_values
from src.bizwar_web import (
    BizwarContext,
    assert_previous_parts_done,
    attach_dialog_handler,
    click_submit_by_text,
    fill_input,
    goto_and_wait,
    is_part_completed,
    open_page,
    read_field_value,
    run_with_playwright,
    save_storage_state,
    take_debug_artifacts,
    wait_after_submit,
    wait_for_manual_login,
)


def _parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="BizWar 前四页自动录入（POC）")
    ap.add_argument("--excel", default="", help="Excel 数据源路径（--save-login 时可省略）")
    ap.add_argument("--config", default="config/first4_pages.yaml", help="映射配置 YAML")
    ap.add_argument("--base-url", default="https://www.bizwar.cn", help="站点 base url")
    ap.add_argument("--gameid", required=True)
    ap.add_argument("--teamid", required=True)
    ap.add_argument("--periodid", required=True)
    ap.add_argument("--headless", action="store_true", help="无头模式（默认有头）")
    ap.add_argument("--close-browser", action="store_true", help="结束后立即关闭浏览器（默认保持打开）")
    ap.add_argument("--browser-channel", default="", help="使用本机浏览器，如 chrome 或 msedge")
    ap.add_argument("--dry-run", action="store_true", help="只填表不提交")
    ap.add_argument("--skip-precheck", action="store_true", help="跳过前序页面完成校验（dry-run 时自动开启）")
    ap.add_argument("--start-index", type=int, default=0, help="从第几个页面开始（0=紧急借款）")
    ap.add_argument("--storage-state", default="state/auth.json", help="登录态文件路径")
    ap.add_argument("--save-login", action="store_true", help="打开浏览器手动登录并保存登录态")
    ap.add_argument("--out-excel", default="", help="输出 Excel 路径（默认覆盖原文件）")
    ap.add_argument("--artifacts", default="artifacts", help="失败截图/日志目录")
    ap.add_argument("--state-file", default="state/run_state.json", help="运行状态文件")
    return ap.parse_args()


def _load_run_state(path: str) -> dict[str, Any]:
    if not os.path.isfile(path):
        return {"completed_parts": []}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_run_state(path: str, state: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def _log(msg: str) -> None:
    print(msg, flush=True)


def main() -> None:
    args = _parse_args()
    cfg = load_config(args.config)

    if args.save_login and not args.excel:
        book = None
    elif not args.excel:
        _log("请提供 --excel，或使用 --save-login 仅保存登录态")
        sys.exit(2)
    else:
        book = ExcelBook(args.excel)

    ctx = BizwarContext(
        base_url=args.base_url.rstrip("/"),
        gameid=args.gameid,
        teamid=args.teamid,
        periodid=args.periodid,
    )

    run_state = _load_run_state(args.state_file)
    completed_parts: set[str] = set(run_state.get("completed_parts", []))
    all_parts = [p.part for p in cfg.pages]
    artifacts_dir = os.path.abspath(args.artifacts)
    skip_precheck = args.skip_precheck or args.dry_run
    browser_channel = args.browser_channel.strip() or None

    def run(browser) -> None:
        nonlocal completed_parts

        ctx_browser, page = open_page(browser, storage_state=args.storage_state)
        dialog_log: list[dict[str, Any]] = []
        attach_dialog_handler(page, dialog_log, auto_accept=True)

        if args.save_login:
            _log("请在浏览器中完成登录，脚本会自动检测并保存登录态…")
            wait_for_manual_login(page, ctx.base_url)
            save_storage_state(ctx_browser, args.storage_state)
            _log(f"登录态已保存：{args.storage_state}")
            return

        if not os.path.isfile(args.storage_state):
            _log(f"未找到登录态文件：{args.storage_state}")
            _log("请先运行：python run_first4.py --save-login ...（gameid 等参数可先随便填）")
            sys.exit(2)

        for idx, p in enumerate(cfg.pages):
            if idx < args.start_index:
                continue

            url = ctx.decision_url(p.part)
            _log(f"[{idx}] {p.name} -> {url}")

            try:
                goto_and_wait(page, url)
                if not skip_precheck:
                    assert_previous_parts_done(page, all_parts, idx)

                if p.write_rules:
                    for rule in p.write_rules:
                        vals = [book.read_cell(s) for s in rule.sources]
                        combined = combine_values(vals, rule.combine)
                        casted = cast_value(combined, rule.cast)
                        fill_input(page, rule.target, casted)
                        _log(f"  写入 {rule.target} = {casted}")
                elif p.confirm_only or p.skip_if_no_write:
                    _log(f"  确认提交页（无需写入）：{p.name}")

                if args.dry_run:
                    _log("  dry-run：未提交")
                else:
                    click_submit_by_text(page, p.submit_text)
                    wait_after_submit(page)

                    if not is_part_completed(page, p.part):
                        raise RuntimeError(f"提交后未检测到完成状态（accept.gif）：{p.name}")

                    completed_parts.add(p.part)
                    run_state["completed_parts"] = sorted(completed_parts)
                    _save_run_state(args.state_file, run_state)
                    _log(f"  提交成功：{p.name}")

                if book and p.read_rules:
                    for rule in p.read_rules:
                        raw = read_field_value(page, rule.source, rule.field_type)
                        casted = cast_value(raw, rule.cast)
                        for dest in rule.destinations:
                            book.write_cell(dest, casted)
                            _log(f"  回填 {rule.source} -> {dest.sheet}!{dest.cell} = {casted}")

            except Exception as e:
                take_debug_artifacts(
                    page,
                    out_dir=artifacts_dir,
                    prefix=f"page{idx:02d}-{p.name}",
                    extra={
                        "error": repr(e),
                        "url": url,
                        "dialogs": dialog_log[-20:],
                        "completed_parts": sorted(completed_parts),
                    },
                )
                _log(f"  失败：{e}（截图/日志已保存到 {artifacts_dir}）")
                raise

    run_with_playwright(
        headless=args.headless,
        fn=run,
        keep_open=not args.close_browser,
        channel=browser_channel,
    )
    if book:
        book.save(args.out_excel or None)
    _log("完成。")


if __name__ == "__main__":
    main()
