from __future__ import annotations

import queue
import threading
import tkinter as tk
from dataclasses import replace
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import Any

from src.bizwar_browser import PersistentBrowser
from src.bizwar_config import (
    ExportField,
    ExportPage,
    ImportField,
    ImportPage,
    SessionConfig,
    load_export_config,
    load_import_config,
    load_session,
    save_export_config,
    save_import_config,
    save_session,
)
from src.bizwar_excel import CellRef
from src.bizwar_runner import execute_task_loop
from src.bizwar_state import TaskState, load_task_state, save_task_state
from src.bizwar_web import BizwarContext, UserAction, ensure_logged_in, goto_and_wait, is_logged_in


class BizwarGuiApp:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("workbook-studio")
        self.root.geometry("1100x720")
        self.root.minsize(900, 600)

        self.session = load_session()
        self.import_pages = load_import_config(
            self.session.import_config_path, input_sheet=self.session.input_sheet
        )
        self.export_pages = load_export_config(
            self.session.export_config_path, output_sheet=self.session.output_sheet
        )

        self.browser = PersistentBrowser(self.session.chrome_profile)
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.action_queue: queue.Queue[UserAction] = queue.Queue()
        self.worker: threading.Thread | None = None
        self._waiting_action = False

        self._vars: dict[str, tk.Variable] = {}
        self._build_ui()
        self._load_session_form()
        self._refresh_import_list()
        self._refresh_export_list()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(120, self._poll_log)
        self.root.after(500, self._auto_open_browser)
        self.root.after(600, self._select_first_pages)
        self.root.after(800, self._refresh_task_status)
        self._bind_shortcuts()

    def _build_ui(self) -> None:
        top = ttk.Frame(self.root, padding=8)
        top.pack(fill=tk.X)

        self.browser_status = ttk.Label(top, text="浏览器：未打开")
        self.browser_status.pack(side=tk.LEFT)

        ttk.Button(top, text="打开 Chrome", command=self._open_browser).pack(side=tk.LEFT, padx=6)
        ttk.Button(top, text="检查登录", command=self._check_login).pack(side=tk.LEFT, padx=2)
        ttk.Button(top, text="保存全部配置", command=self._save_all).pack(side=tk.RIGHT)

        notebook = ttk.Notebook(self.root)
        notebook.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)

        self._build_session_tab(notebook)
        self._build_import_tab(notebook)
        self._build_export_tab(notebook)
        self._build_run_tab(notebook)

        action_bar = ttk.LabelFrame(self.root, text="遇到问题时的操作", padding=6)
        action_bar.pack(fill=tk.X, padx=8, pady=4)

        for label, action in [
            ("重试 (R)", "retry"),
            ("继续 (C)", "continue"),
            ("手动完成 (D)", "done"),
            ("跳过 (S)", "skip"),
            ("退出任务 (Q)", "quit"),
        ]:
            ttk.Button(
                action_bar,
                text=label,
                command=lambda a=action: self._send_action(a),  # type: ignore[arg-type]
            ).pack(side=tk.LEFT, padx=4)

        self.action_hint = ttk.Label(action_bar, text="任务暂停后，在浏览器处理问题，再点上方按钮继续")
        self.action_hint.pack(side=tk.LEFT, padx=12)

        log_frame = ttk.LabelFrame(self.root, text="运行日志", padding=4)
        log_frame.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))

        self.log_text = scrolledtext.ScrolledText(log_frame, height=10, state=tk.DISABLED)
        self.log_text.pack(fill=tk.BOTH, expand=True)

    def _build_session_tab(self, notebook: ttk.Notebook) -> None:
        frame = ttk.Frame(notebook, padding=10)
        notebook.add(frame, text="会话设置")

        fields = [
            ("站点地址", "base_url"),
            ("Game ID", "gameid"),
            ("Team ID", "teamid"),
            ("Period ID", "periodid"),
            ("录入 Sheet", "input_sheet"),
            ("回填 Sheet", "output_sheet"),
            ("Excel 路径", "excel_path"),
            ("导出保存路径", "out_excel_path"),
            ("浏览器", "browser_channel"),
        ]
        for i, (label, key) in enumerate(fields):
            ttk.Label(frame, text=label).grid(row=i, column=0, sticky=tk.W, pady=3)
            var = tk.StringVar()
            self._vars[key] = var
            entry = ttk.Entry(frame, textvariable=var, width=60)
            entry.grid(row=i, column=1, sticky=tk.EW, pady=3, padx=6)
            if key in ("excel_path", "out_excel_path"):
                ttk.Button(frame, text="浏览…", command=lambda k=key: self._browse_file(k)).grid(
                    row=i, column=2, padx=4
                )
        frame.columnconfigure(1, weight=1)

    def _build_import_tab(self, notebook: ttk.Notebook) -> None:
        frame = ttk.Frame(notebook, padding=8)
        notebook.add(frame, text="导入配置")

        left = ttk.Frame(frame)
        left.pack(side=tk.LEFT, fill=tk.Y)
        ttk.Label(left, text="页面列表").pack(anchor=tk.W)
        self.import_list = tk.Listbox(left, width=22, height=16)
        self.import_list.pack(fill=tk.Y, pady=4)
        self.import_list.bind("<<ListboxSelect>>", self._on_import_select)
        btn_row = ttk.Frame(left)
        btn_row.pack(fill=tk.X)
        ttk.Button(btn_row, text="新增", command=self._add_import_page).pack(side=tk.LEFT, padx=2)
        ttk.Button(btn_row, text="删除", command=self._del_import_page).pack(side=tk.LEFT, padx=2)

        right = ttk.LabelFrame(frame, text="页面详情", padding=8)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=8)
        self.imp_name = self._labeled_entry(right, "名称", 0)
        self.imp_part = self._labeled_entry(right, "part", 1)
        self.imp_submit = self._labeled_entry(right, "提交按钮", 2)
        self.imp_confirm = tk.BooleanVar()
        ttk.Checkbutton(right, text="确认页（无需填写）", variable=self.imp_confirm).grid(
            row=3, column=0, columnspan=2, sticky=tk.W, pady=4
        )

        ttk.Label(right, text="字段映射").grid(row=4, column=0, sticky=tk.NW, pady=4)
        cols = ("web", "excel", "cast")
        self.import_fields = ttk.Treeview(right, columns=cols, show="headings", height=8)
        for c, w in zip(cols, (280, 80, 80)):
            self.import_fields.heading(c, text=c)
            self.import_fields.column(c, width=w)
        self.import_fields.grid(row=4, column=1, sticky=tk.NSEW, pady=4)
        field_btns = ttk.Frame(right)
        field_btns.grid(row=5, column=1, sticky=tk.W)
        ttk.Button(field_btns, text="添加字段", command=self._add_import_field).pack(side=tk.LEFT, padx=2)
        ttk.Button(field_btns, text="删除字段", command=self._del_import_field).pack(side=tk.LEFT, padx=2)
        ttk.Button(field_btns, text="保存当前页", command=self._save_import_page).pack(side=tk.LEFT, padx=8)
        right.columnconfigure(1, weight=1)
        right.rowconfigure(4, weight=1)

    def _build_export_tab(self, notebook: ttk.Notebook) -> None:
        frame = ttk.Frame(notebook, padding=8)
        notebook.add(frame, text="导出配置")

        left = ttk.Frame(frame)
        left.pack(side=tk.LEFT, fill=tk.Y)
        ttk.Label(left, text="页面列表").pack(anchor=tk.W)
        self.export_list = tk.Listbox(left, width=22, height=16)
        self.export_list.pack(fill=tk.Y, pady=4)
        self.export_list.bind("<<ListboxSelect>>", self._on_export_select)
        btn_row = ttk.Frame(left)
        btn_row.pack(fill=tk.X)
        ttk.Button(btn_row, text="新增", command=self._add_export_page).pack(side=tk.LEFT, padx=2)
        ttk.Button(btn_row, text="删除", command=self._del_export_page).pack(side=tk.LEFT, padx=2)

        right = ttk.LabelFrame(frame, text="页面详情", padding=8)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=8)
        self.exp_name = self._labeled_entry(right, "名称", 0)
        self.exp_part = self._labeled_entry(right, "part", 1)

        ttk.Label(right, text="字段映射").grid(row=2, column=0, sticky=tk.NW, pady=4)
        cols = ("web", "excel", "cast", "type")
        self.export_fields = ttk.Treeview(right, columns=cols, show="headings", height=10)
        for c, w in zip(cols, (240, 70, 70, 80)):
            self.export_fields.heading(c, text=c)
            self.export_fields.column(c, width=w)
        self.export_fields.grid(row=2, column=1, sticky=tk.NSEW, pady=4)
        field_btns = ttk.Frame(right)
        field_btns.grid(row=3, column=1, sticky=tk.W)
        ttk.Button(field_btns, text="添加字段", command=self._add_export_field).pack(side=tk.LEFT, padx=2)
        ttk.Button(field_btns, text="删除字段", command=self._del_export_field).pack(side=tk.LEFT, padx=2)
        ttk.Button(field_btns, text="保存当前页", command=self._save_export_page).pack(side=tk.LEFT, padx=8)
        right.columnconfigure(1, weight=1)
        right.rowconfigure(2, weight=1)

    def _build_run_tab(self, notebook: ttk.Notebook) -> None:
        frame = ttk.Frame(notebook, padding=12)
        notebook.add(frame, text="任务运行")

        self.dry_run = tk.BooleanVar()
        self.skip_precheck = tk.BooleanVar()
        self.pause_before = tk.BooleanVar()
        ttk.Checkbutton(frame, text="只填写不提交（dry-run）", variable=self.dry_run).pack(anchor=tk.W)
        ttk.Checkbutton(frame, text="跳过前序完成校验", variable=self.skip_precheck).pack(anchor=tk.W)
        ttk.Checkbutton(frame, text="每页开始前暂停", variable=self.pause_before).pack(anchor=tk.W)

        btns = ttk.Frame(frame)
        btns.pack(fill=tk.X, pady=12)
        ttk.Button(btns, text="开始导入", command=lambda: self._start_task("import", resume=False)).pack(
            side=tk.LEFT, padx=4
        )
        ttk.Button(btns, text="继续导入", command=lambda: self._start_task("import", resume=True)).pack(
            side=tk.LEFT, padx=4
        )
        ttk.Button(btns, text="开始导出", command=lambda: self._start_task("export", resume=False)).pack(
            side=tk.LEFT, padx=4
        )
        ttk.Button(btns, text="继续导出", command=lambda: self._start_task("export", resume=True)).pack(
            side=tk.LEFT, padx=4
        )

        self.progress_label = ttk.Label(frame, text="就绪")
        self.progress_label.pack(anchor=tk.W, pady=4)

        self.import_status_label = ttk.Label(frame, text="导入进度：—")
        self.import_status_label.pack(anchor=tk.W)
        self.export_status_label = ttk.Label(frame, text="导出进度：—")
        self.export_status_label.pack(anchor=tk.W)

        ttk.Button(frame, text="刷新进度", command=self._refresh_task_status).pack(anchor=tk.W, pady=6)

    def _labeled_entry(self, parent: ttk.LabelFrame, label: str, row: int) -> tk.StringVar:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky=tk.W, pady=3)
        var = tk.StringVar()
        ttk.Entry(parent, textvariable=var, width=50).grid(row=row, column=1, sticky=tk.EW, pady=3)
        return var

    def _bind_shortcuts(self) -> None:
        for key, action in [
            ("r", "retry"), ("c", "continue"), ("d", "done"), ("s", "skip"), ("q", "quit"),
        ]:
            self.root.bind(f"<{key}>", lambda e, a=action: self._send_action(a))  # type: ignore[arg-type]
            self.root.bind(f"<{key.upper()}>", lambda e, a=action: self._send_action(a))  # type: ignore[arg-type]

    def _auto_open_browser(self) -> None:
        if not self.browser.is_open:
            self._append_log("正在自动打开 Chrome…")
            self._open_browser()

    def _select_first_pages(self) -> None:
        if self.import_pages:
            self.import_list.selection_set(0)
            self._on_import_select()
        if self.export_pages:
            self.export_list.selection_set(0)
            self._on_export_select()

    def _format_task_status(self, mode: str, path: str, total: int) -> str:
        state = load_task_state(path)
        label = "导入" if mode == "import" else "导出"
        if not state or state.mode != mode:
            return f"{label}进度：未开始（共 {total} 页）"
        done = len(state.completed_parts)
        cur = state.current_index + 1 if state.status != "done" else total
        extra = f"，上次错误：{state.last_error}" if state.last_error else ""
        return f"{label}进度：{state.status}，第 {min(cur, total)}/{total} 页，已完成 {done} 页{extra}"

    def _refresh_task_status(self) -> None:
        imp_total = len(self.import_pages)
        exp_total = len(self.export_pages)
        self.import_status_label.configure(
            text=self._format_task_status("import", self.session.import_state, imp_total)
        )
        self.export_status_label.configure(
            text=self._format_task_status("export", self.session.export_state, exp_total)
        )

    def _load_session_form(self) -> None:
        s = self.session
        mapping = {
            "base_url": s.base_url,
            "gameid": s.gameid,
            "teamid": s.teamid,
            "periodid": s.periodid,
            "input_sheet": s.input_sheet,
            "output_sheet": s.output_sheet,
            "excel_path": s.excel_path,
            "out_excel_path": s.out_excel_path,
            "browser_channel": s.browser_channel or "chrome",
        }
        for k, v in mapping.items():
            self._vars[k].set(v)

    def _session_from_form(self) -> SessionConfig:
        s = self.session
        channel = self._vars["browser_channel"].get().strip() or None
        return replace(
            s,
            base_url=self._vars["base_url"].get().strip().rstrip("/"),
            gameid=self._vars["gameid"].get().strip(),
            teamid=self._vars["teamid"].get().strip(),
            periodid=self._vars["periodid"].get().strip(),
            input_sheet=self._vars["input_sheet"].get().strip() or "录入",
            output_sheet=self._vars["output_sheet"].get().strip() or "回填",
            excel_path=self._vars["excel_path"].get().strip(),
            out_excel_path=self._vars["out_excel_path"].get().strip(),
            browser_channel=channel,
        )

    def _browse_file(self, key: str) -> None:
        path = filedialog.askopenfilename(filetypes=[("Excel", "*.xlsx"), ("All", "*.*")])
        if path:
            self._vars[key].set(path)

    def _append_log(self, msg: str) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, msg + "\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _poll_log(self) -> None:
        while True:
            try:
                msg = self.log_queue.get_nowait()
            except queue.Empty:
                break
            self._append_log(msg)
        self.root.after(120, self._poll_log)

    def _log(self, msg: str) -> None:
        self.log_queue.put(msg)

    def _send_action(self, action: UserAction) -> None:
        if self._waiting_action:
            self.action_queue.put(action)
        else:
            self._append_log(f"[提示] 当前没有等待中的任务（已点击 {action}）")

    def _ask_action(self, error: str | None) -> UserAction:
        self._waiting_action = True
        self.root.after(0, lambda: self.action_hint.configure(
            text=f"任务已暂停：{error or '等待确认'} — 请在浏览器处理后点击上方按钮"
        ))
        action = self.action_queue.get()
        self._waiting_action = False
        self.root.after(0, lambda: self.action_hint.configure(
            text="任务暂停后，在浏览器处理问题，再点上方按钮继续"
        ))
        return action

    def _open_browser(self) -> None:
        if self.worker and self.worker.is_alive():
            messagebox.showwarning("提示", "任务运行中，请稍后再打开浏览器")
            return

        def work() -> None:
            try:
                self._log("正在打开 Chrome（浏览器将保持打开）…")
                session = self._session_from_form()
                page = self.browser.open(session.browser_channel)
                goto_and_wait(page, session.base_url + "/")
                if is_logged_in(page):
                    self._log("已检测到登录状态")
                else:
                    self._log("未登录，请在浏览器中手动登录")
                self.root.after(0, lambda: self.browser_status.configure(text="浏览器：已打开"))
            except Exception as e:
                self._log(f"打开浏览器失败：{e}")
                self.root.after(0, lambda: messagebox.showerror("错误", str(e)))

        threading.Thread(target=work, daemon=True).start()

    def _check_login(self) -> None:
        if not self.browser.is_open:
            messagebox.showinfo("提示", "请先点击「打开 Chrome」")
            return

        def work() -> None:
            try:
                page = self.browser.get_page()
                session = self._session_from_form()
                goto_and_wait(page, session.base_url + "/")
                if is_logged_in(page):
                    self._log("登录状态：已登录")
                else:
                    self._log("登录状态：未登录，请在浏览器中登录")
            except Exception as e:
                self._log(f"检查登录失败：{e}")

        threading.Thread(target=work, daemon=True).start()

    def _save_all(self) -> None:
        self.session = self._session_from_form()
        self._sync_import_pages_from_form()
        self._sync_export_pages_from_form()
        save_session(self.session)
        save_import_config(self.session.import_config_path, self.import_pages)
        save_export_config(self.session.export_config_path, self.export_pages)
        self._append_log("全部配置已保存")
        messagebox.showinfo("保存成功", "配置已写入 config/ 目录")

    def _refresh_import_list(self) -> None:
        self.import_list.delete(0, tk.END)
        for p in self.import_pages:
            self.import_list.insert(tk.END, p.name)

    def _refresh_export_list(self) -> None:
        self.export_list.delete(0, tk.END)
        for p in self.export_pages:
            self.export_list.insert(tk.END, p.name)

    def _selected_import_index(self) -> int | None:
        sel = self.import_list.curselection()
        return int(sel[0]) if sel else None

    def _selected_export_index(self) -> int | None:
        sel = self.export_list.curselection()
        return int(sel[0]) if sel else None

    def _on_import_select(self, _event: Any = None) -> None:
        idx = self._selected_import_index()
        if idx is None:
            return
        p = self.import_pages[idx]
        self.imp_name.set(p.name)
        self.imp_part.set(p.part)
        self.imp_submit.set(p.submit)
        self.imp_confirm.set(p.confirm_only)
        for item in self.import_fields.get_children():
            self.import_fields.delete(item)
        for f in p.fields:
            self.import_fields.insert("", tk.END, values=(f.web, f.excel.cell, f.cast or ""))

    def _on_export_select(self, _event: Any = None) -> None:
        idx = self._selected_export_index()
        if idx is None:
            return
        p = self.export_pages[idx]
        self.exp_name.set(p.name)
        self.exp_part.set(p.part)
        for item in self.export_fields.get_children():
            self.export_fields.delete(item)
        for f in p.fields:
            self.export_fields.insert("", tk.END, values=(f.web, f.excel.cell, f.cast or "", f.field_type))

    def _import_fields_from_tree(self) -> list[ImportField]:
        sheet = self._vars["input_sheet"].get().strip() or "录入"
        fields: list[ImportField] = []
        for item in self.import_fields.get_children():
            web, excel, cast = self.import_fields.item(item, "values")
            fields.append(
                ImportField(
                    web=str(web),
                    excel=CellRef(sheet=sheet, cell=str(excel)),
                    cast=str(cast) if cast else None,
                )
            )
        return fields

    def _export_fields_from_tree(self) -> list[ExportField]:
        sheet = self._vars["output_sheet"].get().strip() or "回填"
        fields: list[ExportField] = []
        for item in self.export_fields.get_children():
            web, excel, cast, ftype = self.export_fields.item(item, "values")
            fields.append(
                ExportField(
                    web=str(web),
                    excel=CellRef(sheet=sheet, cell=str(excel)),
                    cast=str(cast) if cast else None,
                    field_type=str(ftype) if ftype else "input",
                )
            )
        return fields

    def _save_import_page(self) -> None:
        idx = self._selected_import_index()
        if idx is None:
            messagebox.showinfo("提示", "请先选择页面")
            return
        self.import_pages[idx] = ImportPage(
            name=self.imp_name.get().strip(),
            part=self.imp_part.get().strip(),
            submit=self.imp_submit.get().strip(),
            fields=self._import_fields_from_tree(),
            confirm_only=self.imp_confirm.get(),
        )
        self._refresh_import_list()
        self.import_list.selection_set(idx)

    def _save_export_page(self) -> None:
        idx = self._selected_export_index()
        if idx is None:
            messagebox.showinfo("提示", "请先选择页面")
            return
        self.export_pages[idx] = ExportPage(
            name=self.exp_name.get().strip(),
            part=self.exp_part.get().strip(),
            fields=self._export_fields_from_tree(),
        )
        self._refresh_export_list()
        self.export_list.selection_set(idx)

    def _sync_import_pages_from_form(self) -> None:
        if self._selected_import_index() is not None:
            self._save_import_page()

    def _sync_export_pages_from_form(self) -> None:
        if self._selected_export_index() is not None:
            self._save_export_page()

    def _add_import_page(self) -> None:
        self.import_pages.append(
            ImportPage(name="新页面", part="part_id", submit="提交", fields=[])
        )
        self._refresh_import_list()
        self.import_list.selection_clear(0, tk.END)
        self.import_list.selection_set(len(self.import_pages) - 1)
        self._on_import_select()

    def _del_import_page(self) -> None:
        idx = self._selected_import_index()
        if idx is None:
            return
        if messagebox.askyesno("确认", "删除当前导入页面？"):
            del self.import_pages[idx]
            self._refresh_import_list()

    def _add_export_page(self) -> None:
        self.export_pages.append(ExportPage(name="新页面", part="part_id", fields=[]))
        self._refresh_export_list()
        self.export_list.selection_clear(0, tk.END)
        self.export_list.selection_set(len(self.export_pages) - 1)
        self._on_export_select()

    def _del_export_page(self) -> None:
        idx = self._selected_export_index()
        if idx is None:
            return
        if messagebox.askyesno("确认", "删除当前导出页面？"):
            del self.export_pages[idx]
            self._refresh_export_list()

    def _add_import_field(self) -> None:
        web = self._simple_input("网页选择器", "#decision_xxx")
        if not web:
            return
        excel = self._simple_input("Excel 单元格", "B2") or "B2"
        cast = self._simple_input("类型 cast（可空）", "float") or ""
        self.import_fields.insert("", tk.END, values=(web, excel, cast))

    def _del_import_field(self) -> None:
        sel = self.import_fields.selection()
        for item in sel:
            self.import_fields.delete(item)

    def _add_export_field(self) -> None:
        web = self._simple_input("网页选择器", "#decision_xxx")
        if not web:
            return
        excel = self._simple_input("Excel 单元格", "B2") or "B2"
        cast = self._simple_input("类型 cast（可空）", "float") or ""
        ftype = self._simple_input("字段类型", "input") or "input"
        self.export_fields.insert("", tk.END, values=(web, excel, cast, ftype))

    def _del_export_field(self) -> None:
        sel = self.export_fields.selection()
        for item in sel:
            self.export_fields.delete(item)

    def _simple_input(self, title: str, default: str = "") -> str | None:
        dlg = tk.Toplevel(self.root)
        dlg.title(title)
        dlg.transient(self.root)
        dlg.grab_set()
        var = tk.StringVar(value=default)
        ttk.Label(dlg, text=title, padding=8).pack()
        ttk.Entry(dlg, textvariable=var, width=40).pack(padx=12, pady=4)
        result: dict[str, str | None] = {"value": None}

        def ok() -> None:
            result["value"] = var.get().strip()
            dlg.destroy()

        ttk.Button(dlg, text="确定", command=ok).pack(pady=8)
        dlg.wait_window()
        return result["value"]

    def _start_task(self, mode: str, *, resume: bool) -> None:
        if self.worker and self.worker.is_alive():
            messagebox.showwarning("提示", "已有任务在运行")
            return

        self.session = self._session_from_form()
        if not self.session.gameid or not self.session.teamid or not self.session.periodid:
            messagebox.showerror("错误", "请填写 Game / Team / Period ID")
            return
        if not self.session.excel_path:
            messagebox.showerror("错误", "请填写 Excel 路径")
            return

        self._sync_import_pages_from_form()
        self._sync_export_pages_from_form()
        save_session(self.session)
        save_import_config(self.session.import_config_path, self.import_pages)
        save_export_config(self.session.export_config_path, self.export_pages)

        state_path = self.session.import_state if mode == "import" else self.session.export_state
        state = load_task_state(state_path) if resume else None
        if state and state.mode == mode and resume:
            self._log(f"恢复 {mode} 任务，从第 {state.current_index + 1} 页继续")
            state.excel_path = self.session.excel_path
            state.out_excel_path = self.session.out_excel_path or self.session.excel_path
        else:
            state = TaskState(
                mode=mode,  # type: ignore[arg-type]
                excel_path=self.session.excel_path,
                out_excel_path=self.session.out_excel_path or self.session.excel_path,
            )

        pages = self.import_pages if mode == "import" else self.export_pages
        ctx = BizwarContext(
            base_url=self.session.base_url,
            gameid=self.session.gameid,
            teamid=self.session.teamid,
            periodid=self.session.periodid,
        )

        def work() -> None:
            try:
                page = self.browser.open(self.session.browser_channel)
                ctx_browser = page.context
                self.root.after(0, lambda: self.browser_status.configure(text="浏览器：已打开"))
                self._log(f"开始 {mode} 任务…")

                result = execute_task_loop(
                    page,
                    ctx_browser,
                    self.session,
                    ctx,
                    state,
                    pages,
                    dry_run=self.dry_run.get() if mode == "import" else False,
                    skip_precheck=self.skip_precheck.get() or self.dry_run.get(),
                    pause_before_page=self.pause_before.get(),
                    log=self._log,
                    ask_action=self._ask_action,
                )
                self._log(f"任务结束：{result.status}")
                self.root.after(0, self._refresh_task_status)
                self.root.after(
                    0,
                    lambda: self.progress_label.configure(
                        text=f"{'导入' if mode == 'import' else '导出'}：{result.status}（已完成 {len(result.completed_parts)} 页）"
                    ),
                )
            except Exception as e:
                self._log(f"任务异常：{e}")
                self.root.after(0, lambda: messagebox.showerror("任务失败", str(e)))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def _on_close(self) -> None:
        if messagebox.askokcancel("退出", "关闭程序？浏览器也会一并关闭。"):
            self.browser.close()
            self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    BizwarGuiApp().run()


if __name__ == "__main__":
    main()
