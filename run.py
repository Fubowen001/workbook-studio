from __future__ import annotations

import argparse
import os
import sys
from dataclasses import replace

from src.bizwar_browser import PersistentBrowser
from src.bizwar_config import load_export_config, load_import_config, load_session
from src.bizwar_runner import execute_task_loop
from src.bizwar_state import TaskState, load_task_state, save_task_state
from src.config_store import load_workbook_profile, profile_path_for_excel
from src.bizwar_web import (
    BizwarContext,
    attach_dialog_handler,
    open_page,
    prompt_user_action,
    run_with_playwright,
    save_storage_state,
    wait_for_manual_login,
)


def _log(msg: str) -> None:
    print(msg, flush=True)


def _build_ctx(session, pages=None) -> BizwarContext:
    needs_bizwar_ids = pages is None or any(
        getattr(page, "part", "") and not getattr(page, "url", "") and not getattr(page, "url_template", "")
        for page in pages
    )
    if needs_bizwar_ids and (not session.gameid or not session.teamid or not session.periodid):
        _log("请在 config/session.yaml 中填写 gameid / teamid / periodid")
        sys.exit(2)
    return BizwarContext(
        base_url=session.base_url,
        gameid=session.gameid,
        teamid=session.teamid,
        periodid=session.periodid,
    )


def _cmd_login(args: argparse.Namespace, session) -> None:
    ctx = _build_ctx(session, pages=[])
    browser_mgr = PersistentBrowser(session.chrome_profile) if args.persistent else None

    if browser_mgr:
        page = browser_mgr.open(session.browser_channel)
        attach_dialog_handler(page, [], auto_accept=True)
        _log("本机浏览器已打开，请完成登录（登录态会保存在配置目录中）…")
        wait_for_manual_login(page, ctx.base_url)
        save_storage_state(page.context, session.storage_state)
        _log(f"登录态目录：{session.chrome_profile}")
        input("\n浏览器保持打开，按 Enter 关闭…")
        browser_mgr.close()
        return

    def run(page) -> None:
        attach_dialog_handler(page, [], auto_accept=True)
        _log("正在打开本机浏览器，请完成登录…")
        wait_for_manual_login(page, ctx.base_url)
        save_storage_state(page.context, session.storage_state)
        _log(f"登录态目录：{session.chrome_profile}")

    run_with_playwright(
        headless=session.headless,
        fn=run,
        keep_open=not args.close_browser,
        channel=session.browser_channel,
    )


def _cmd_status(args: argparse.Namespace, session) -> None:
    for mode, path in [("import", session.import_state), ("export", session.export_state)]:
        state = load_task_state(path)
        if not state:
            _log(f"[{mode}] 无记录")
            continue
        _log(
            f"[{mode}] 状态={state.status}  当前页={state.current_index}  "
            f"已完成={state.completed_parts}  已跳过={state.skipped_parts}"
        )
        if state.last_error:
            _log(f"  上次错误：{state.last_error}")


def _load_task_pages(session, mode: str, excel: str):
    profile = load_workbook_profile(profile_path_for_excel(excel), session, excel) if excel else None
    if profile:
        project = profile.to_project(session)
        effective_session = replace(project.session, excel_path=excel)
        pages = project.to_import_pages() if mode == "import" else project.to_export_pages()
        _log(f"已加载 WorkbookProfile：{profile_path_for_excel(excel)}")
        return (
            effective_session,
            pages,
            project.table_exports,
            project.import_fields,
            project.rules,
            project.binding_rule_combine,
        )

    pages = (
        load_import_config(session.import_config_path, input_sheet=session.input_sheet)
        if mode == "import"
        else load_export_config(session.export_config_path, output_sheet=session.output_sheet)
    )
    return replace(session, excel_path=excel), pages, [], [], [], {}


def _run_task(
    session,
    mode: str,
    *,
    excel: str,
    out_excel: str,
    resume: bool,
    dry_run: bool = False,
    skip_precheck: bool = False,
    start_index: int = 0,
    pause_before_page: bool = False,
    close_browser: bool = False,
    persistent: bool = True,
) -> None:
    session, pages, table_configs, import_fields, rules, binding_rule_combine = _load_task_pages(session, mode, excel)
    state_path = session.import_state if mode == "import" else session.export_state
    state = load_task_state(state_path) if resume else None

    if state and state.mode == mode and resume:
        _log(f"从上次进度恢复：第 {state.current_index + 1} 页")
        state.excel_path = excel
        state.out_excel_path = out_excel or excel
    else:
        state = TaskState(
            mode=mode,  # type: ignore[arg-type]
            excel_path=excel,
            out_excel_path=out_excel or excel,
        )
        if start_index:
            state.current_index = start_index

    ctx = _build_ctx(session, pages)
    skip = skip_precheck or dry_run

    def do_task(page, ctx_browser) -> TaskState:
        return execute_task_loop(
            page,
            ctx_browser,
            session,
            ctx,
            state,
            pages,
            table_configs,
            dry_run=dry_run,
            skip_precheck=skip,
            pause_before_page=pause_before_page,
            log=_log,
            ask_action=prompt_user_action,
            import_fields=import_fields if mode == "import" else None,
            rules=rules if mode == "import" else None,
            binding_rule_combine=binding_rule_combine if mode == "import" else None,
        )

    if persistent:
        browser_mgr = PersistentBrowser(session.chrome_profile)
        page = browser_mgr.open(session.browser_channel)
        result = do_task(page, page.context)
        save_task_state(state_path, result)
        if not close_browser:
            input("\n浏览器保持打开，按 Enter 关闭…")
        browser_mgr.close()
    else:
    def run(page) -> None:
        do_task(page, page.context)

    run_with_playwright(
            headless=session.headless,
            fn=run,
            keep_open=not close_browser,
            channel=session.browser_channel,
        )

    final = load_task_state(state_path)
    if final and final.status == "done":
        _log(f"{mode} 任务全部完成。")
    else:
        _log(f"{mode} 已暂停。使用 {mode} --resume 继续，或运行 python run_gui.py")


def _cmd_import(args: argparse.Namespace, session, excel: str) -> None:
    _run_task(
        session,
        "import",
        excel=excel,
        out_excel=args.out_excel,
        resume=args.resume,
        dry_run=args.dry_run,
        skip_precheck=args.skip_precheck,
        start_index=args.start_index,
        pause_before_page=args.pause_before_page,
        close_browser=args.close_browser,
        persistent=not args.no_persistent,
    )


def _cmd_export(args: argparse.Namespace, session, excel: str) -> None:
    _run_task(
        session,
        "export",
        excel=excel,
        out_excel=args.out_excel,
        resume=args.resume,
        start_index=args.start_index,
        pause_before_page=args.pause_before_page,
        close_browser=args.close_browser,
        persistent=not args.no_persistent,
    )


def main() -> None:
    ap = argparse.ArgumentParser(description="workbook-studio — Excel/Web 导入导出")
    ap.add_argument("--session", default="config/session.yaml", help="会话配置")
    sub = ap.add_subparsers(dest="command", required=True)

    p_login = sub.add_parser("login", help="打开 Chrome 登录并保存登录态")
    p_login.add_argument("--close-browser", action="store_true")
    p_login.add_argument("--persistent", action="store_true", help="使用常驻 Chrome 配置目录")

    sub.add_parser("status", help="查看导入/导出任务进度")

    p_import = sub.add_parser("import", help="Excel → 网页（填写并提交）")
    p_import.add_argument("--excel", default="", help="录入 Excel 路径")
    p_import.add_argument("--out-excel", default="")
    p_import.add_argument("--dry-run", action="store_true")
    p_import.add_argument("--skip-precheck", action="store_true")
    p_import.add_argument("--start-index", type=int, default=0)
    p_import.add_argument("--resume", action="store_true")
    p_import.add_argument("--pause-before-page", action="store_true")
    p_import.add_argument("--close-browser", action="store_true")
    p_import.add_argument("--no-persistent", action="store_true", help="每次启动新浏览器实例")

    p_export = sub.add_parser("export", help="网页 → Excel（只读回填）")
    p_export.add_argument("--excel", default="")
    p_export.add_argument("--out-excel", default="")
    p_export.add_argument("--start-index", type=int, default=0)
    p_export.add_argument("--resume", action="store_true")
    p_export.add_argument("--pause-before-page", action="store_true")
    p_export.add_argument("--close-browser", action="store_true")
    p_export.add_argument("--no-persistent", action="store_true")

    args = ap.parse_args()
    session = load_session(args.session)

    if args.command == "login":
        _cmd_login(args, session)
    elif args.command == "status":
        _cmd_status(args, session)
    elif args.command == "import":
        excel = args.excel or session.excel_path
        if not excel:
            _log("请提供 --excel 或在 session.yaml 中配置 excel.path")
            sys.exit(2)
        _cmd_import(args, session, excel)
    elif args.command == "export":
        excel = args.excel or session.excel_path
        if not excel:
            _log("请提供 --excel 或在 session.yaml 中配置 excel.path")
            sys.exit(2)
        _cmd_export(args, session, excel)


if __name__ == "__main__":
    main()
