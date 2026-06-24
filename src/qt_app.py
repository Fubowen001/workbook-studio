from __future__ import annotations

import queue
import sys
import threading
from dataclasses import replace
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .bizwar_browser import PersistentBrowser
from .bizwar_runner import execute_task_loop
from .bizwar_state import TaskState, load_task_state
from .bizwar_web import BizwarContext, UserAction, goto_and_wait, is_logged_in
from .config_model import ProjectConfig
from .config_store import (
    export_config_template,
    load_project,
    load_project_for_excel,
    load_project_from_excel,
    profile_path_for_excel,
    save_project_profile,
)
from .excel_sheet_view import ExcelSheetView
from .field_editor import FieldTable, PageTable


class UiBridge(QObject):
    log = Signal(str)
    browser_status = Signal(str)
    task_status = Signal(str)
    waiting_action = Signal(str)
    task_done = Signal()
    error = Signal(str)


class BizwarQtApp(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("workbook-studio")
        self.resize(1280, 820)
        self.setMinimumSize(1050, 680)

        self.project = load_project()
        self.browser = PersistentBrowser(self.project.session.chrome_profile)
        self.bridge = UiBridge()
        self.action_queue: queue.Queue[UserAction] = queue.Queue()
        self.worker: threading.Thread | None = None
        self._autosave_ready = False
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setSingleShot(True)
        self._autosave_timer.timeout.connect(self._auto_save_project)

        self._build_ui()
        self._connect_bridge()
        self._load_project_to_ui()
        self._refresh_task_status()
        self._apply_style()
        self._setup_shortcuts()
        self._connect_autosave_signals()
        self._autosave_ready = True
        self._auto_open_browser()

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        top = QFrame()
        top.setObjectName("TopBar")
        top_layout = QHBoxLayout(top)
        top_layout.setContentsMargins(16, 10, 16, 10)
        self.chrome_label = QLabel("Chrome: 未打开")
        self.game_label = QLabel("Game: -")
        excel_btn = QPushButton("选择/导入 Excel")
        open_btn = QPushButton("打开 Chrome")
        login_btn = QPushButton("检查登录")
        save_btn = QPushButton("保存当前 Excel 配置")
        excel_btn.clicked.connect(self._browse_excel)
        open_btn.clicked.connect(self.open_browser)
        login_btn.clicked.connect(self.check_login)
        save_btn.clicked.connect(self.save_all)
        top_layout.addWidget(QLabel("workbook-studio"))
        top_layout.addStretch()
        top_layout.addWidget(self.game_label)
        top_layout.addSpacing(16)
        top_layout.addWidget(self.chrome_label)
        top_layout.addWidget(excel_btn)
        top_layout.addWidget(open_btn)
        top_layout.addWidget(login_btn)
        top_layout.addWidget(save_btn)
        root_layout.addWidget(top)

        body = QHBoxLayout()
        body.setContentsMargins(12, 12, 12, 8)
        self.nav = QListWidget()
        self.nav.setObjectName("SideNav")
        self.nav.setFixedWidth(180)
        for name in [
            "项目设置",
            "Excel Sheet 配置",
            "页面管理",
            "录入项配置",
            "导出项配置",
            "任务运行",
            "配置导入",
        ]:
            self.nav.addItem(QListWidgetItem(name))
        self.nav.currentRowChanged.connect(self._switch_page)
        body.addWidget(self.nav)

        self.stack = QStackedWidget()
        body.addWidget(self.stack, 1)
        root_layout.addLayout(body, 1)

        self._build_project_page()
        self._build_excel_sheet_page()
        self._build_pages_page()
        self._build_import_page()
        self._build_export_page()
        self._build_run_page()
        self._build_config_io_page()

        bottom = QFrame()
        bottom.setObjectName("BottomPanel")
        bottom_layout = QVBoxLayout(bottom)
        bottom_layout.setContentsMargins(12, 8, 12, 12)
        action_row = QHBoxLayout()
        self.action_hint = QLabel("任务遇到问题时，在 Chrome 处理后点击按钮继续")
        action_row.addWidget(self.action_hint)
        action_row.addStretch()
        for label, action in [
            ("重试 R", "retry"),
            ("继续 C", "continue"),
            ("手动完成 D", "done"),
            ("跳过 S", "skip"),
            ("退出 Q", "quit"),
        ]:
            btn = QPushButton(label)
            btn.clicked.connect(lambda checked=False, value=action: self._send_action(value))
            action_row.addWidget(btn)
        bottom_layout.addLayout(action_row)
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setFixedHeight(150)
        bottom_layout.addWidget(self.log_text)
        root_layout.addWidget(bottom)

        self.nav.setCurrentRow(0)

    def _build_project_page(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        form_card = _card("项目设置")
        form = QFormLayout()
        self.base_url = QLineEdit()
        self.gameid = QLineEdit()
        self.teamid = QLineEdit()
        self.periodid = QLineEdit()
        self.excel_path = QLineEdit()
        self.out_excel_path = QLineEdit()
        self.input_sheet = QLineEdit()
        self.output_sheet = QLineEdit()
        self.browser_channel = QLineEdit()
        form.addRow("站点地址", self.base_url)
        form.addRow("BizWar Game ID（可选）", self.gameid)
        form.addRow("BizWar Team ID（可选）", self.teamid)
        form.addRow("BizWar Period ID（可选）", self.periodid)
        form.addRow("业务 Excel", _path_row(self.excel_path, self._browse_excel, "选择/导入"))
        form.addRow("导出保存路径", _path_row(self.out_excel_path, self._browse_out_excel))
        form.addRow("默认录入 Sheet", self.input_sheet)
        form.addRow("默认回填 Sheet", self.output_sheet)
        form.addRow("浏览器通道", self.browser_channel)
        form_card.layout().addItem(form)
        layout.addWidget(form_card)
        layout.addStretch()
        self.stack.addWidget(page)

    def _build_pages_page(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("页面可以使用标准 part，也可以填写完整 URL。填写 URL 时会优先使用 URL。"))
        self.page_table = PageTable()
        layout.addWidget(self.page_table)
        self.stack.addWidget(page)

    def _build_excel_sheet_page(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        intro = QHBoxLayout()
        intro.addWidget(
            QLabel(
                "按 Excel Sheet 展示业务表。先选择 Excel，然后选中单元格，在右侧标记为录入或导出。"
            ),
            1,
        )
        choose_btn = QPushButton("选择/导入 Excel")
        choose_btn.clicked.connect(self._browse_excel)
        intro.addWidget(choose_btn)
        layout.addLayout(intro)
        self.excel_sheet_view = ExcelSheetView()
        self.excel_sheet_view.fields_changed.connect(self._on_sheet_fields_changed)
        self.excel_sheet_view.log.connect(self._append_log)
        layout.addWidget(self.excel_sheet_view)
        self.stack.addWidget(page)

    def _build_import_page(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("录入项：从 Excel 的指定 sheet/cell 读取，再写入网页选择器。"))
        self.import_table = FieldTable("import")
        layout.addWidget(self.import_table)
        self.stack.addWidget(page)

    def _build_export_page(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("导出项：从网页选择器读取，再写入 Excel 的指定 sheet/cell。"))
        self.export_table = FieldTable("export")
        layout.addWidget(self.export_table)
        self.stack.addWidget(page)

    def _build_run_page(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        status_card = _card("任务状态")
        status_layout = QVBoxLayout()
        self.import_status = QLabel("导入：-")
        self.export_status = QLabel("导出：-")
        status_layout.addWidget(self.import_status)
        status_layout.addWidget(self.export_status)
        status_card.layout().addItem(status_layout)
        layout.addWidget(status_card)

        option_card = _card("运行选项")
        option_layout = QHBoxLayout()
        self.dry_run = QCheckBox("只填写不提交")
        self.skip_precheck = QCheckBox("跳过前序完成校验")
        self.pause_before_page = QCheckBox("每页开始前暂停")
        option_layout.addWidget(self.dry_run)
        option_layout.addWidget(self.skip_precheck)
        option_layout.addWidget(self.pause_before_page)
        option_layout.addStretch()
        option_card.layout().addItem(option_layout)
        layout.addWidget(option_card)

        buttons = QHBoxLayout()
        for label, mode, resume in [
            ("开始导入", "import", False),
            ("继续导入", "import", True),
            ("开始导出", "export", False),
            ("继续导出", "export", True),
        ]:
            btn = QPushButton(label)
            btn.clicked.connect(lambda checked=False, m=mode, r=resume: self.start_task(m, r))
            buttons.addWidget(btn)
        buttons.addStretch()
        layout.addLayout(buttons)
        layout.addStretch()
        self.stack.addWidget(page)

    def _build_config_io_page(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        card = _card("Excel 配置导入/导出")
        card_layout = QVBoxLayout()
        card_layout.addWidget(QLabel("支持三张配置 sheet：页面配置、录入配置、导出配置。"))
        btn_row = QHBoxLayout()
        import_btn = QPushButton("从 Excel 导入配置")
        export_btn = QPushButton("导出配置模板 Excel")
        validate_btn = QPushButton("校验配置")
        import_btn.clicked.connect(self.import_config_from_excel)
        export_btn.clicked.connect(self.export_config_excel)
        validate_btn.clicked.connect(self.validate_config)
        btn_row.addWidget(import_btn)
        btn_row.addWidget(export_btn)
        btn_row.addWidget(validate_btn)
        btn_row.addStretch()
        card_layout.addLayout(btn_row)
        card.layout().addItem(card_layout)
        layout.addWidget(card)
        layout.addStretch()
        self.stack.addWidget(page)

    def _connect_bridge(self) -> None:
        self.bridge.log.connect(self._append_log)
        self.bridge.browser_status.connect(self.chrome_label.setText)
        self.bridge.task_status.connect(self._append_log)
        self.bridge.waiting_action.connect(self._show_waiting_action)
        self.bridge.task_done.connect(self._refresh_task_status)
        self.bridge.error.connect(lambda msg: QMessageBox.critical(self, "错误", msg))

    def _load_project_to_ui(self) -> None:
        was_ready = self._autosave_ready
        self._autosave_ready = False
        s = self.project.session
        self.base_url.setText(s.base_url)
        self.gameid.setText(s.gameid)
        self.teamid.setText(s.teamid)
        self.periodid.setText(s.periodid)
        self.excel_path.setText(s.excel_path)
        self.out_excel_path.setText(s.out_excel_path)
        self.input_sheet.setText(s.input_sheet)
        self.output_sheet.setText(s.output_sheet)
        self.browser_channel.setText(s.browser_channel or "chrome")
        self.page_table.load_pages(self.project.pages)
        self.import_table.load_fields(self.project.import_fields)
        self.export_table.load_fields(self.project.export_fields)
        self.excel_sheet_view.load_project(
            s.excel_path,
            self.project.pages,
            self.project.import_fields,
            self.project.export_fields,
        )
        self.game_label.setText(f"Game: {s.gameid or '-'} / Period: {s.periodid or '-'}")
        self._autosave_ready = was_ready

    def _project_from_ui(self) -> ProjectConfig:
        session = replace(
            self.project.session,
            base_url=self.base_url.text().strip().rstrip("/"),
            gameid=self.gameid.text().strip(),
            teamid=self.teamid.text().strip(),
            periodid=self.periodid.text().strip(),
            excel_path=self.excel_path.text().strip(),
            out_excel_path=self.out_excel_path.text().strip(),
            input_sheet=self.input_sheet.text().strip() or "录入",
            output_sheet=self.output_sheet.text().strip() or "回填",
            browser_channel=self.browser_channel.text().strip() or "chrome",
        )
        project = ProjectConfig(
            session=session,
            pages=self.page_table.pages(),
            import_fields=self.import_table.fields(),
            export_fields=self.export_table.fields(),
        )
        self.excel_sheet_view.update_pages(project.pages)
        self.excel_sheet_view.update_project_fields(project.import_fields, project.export_fields)
        return project

    def save_all(self) -> None:
        self.project = self._project_from_ui()
        errors = self.project.validate()
        if errors:
            if QMessageBox.question(
                self,
                "配置有问题",
                "发现配置问题，仍然保存吗？\n\n" + "\n".join(errors[:8]),
            ) != QMessageBox.StandardButton.Yes:
                return
        profile_path = save_project_profile(self.project)
        self._load_project_to_ui()
        self._append_log(f"配置已保存：{profile_path or '未选择 Excel，仅保存会话'}")

    def validate_config(self) -> None:
        self.project = self._project_from_ui()
        errors = self.project.validate()
        if errors:
            QMessageBox.warning(self, "配置校验", "\n".join(errors[:20]))
        else:
            QMessageBox.information(self, "配置校验", "配置校验通过")

    def import_config_from_excel(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择配置 Excel", "", "Excel (*.xlsx)")
        if not path:
            return
        self.project = load_project_from_excel(path, base_project=self._project_from_ui())
        self._load_project_to_ui()
        self._schedule_autosave()
        self._append_log(f"已从 Excel 导入配置：{path}")

    def export_config_excel(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出配置模板",
            "dataSources/workbook_config_template.xlsx",
            "Excel (*.xlsx)",
        )
        if not path:
            return
        export_config_template(self._project_from_ui(), path)
        self._append_log(f"配置模板已导出：{path}")

    def open_browser(self) -> None:
        def work() -> None:
            try:
                project = self._project_from_ui()
                page = self.browser.open(project.session.browser_channel)
                goto_and_wait(page, _first_target_url(project))
                if _uses_generic_urls(project):
                    status = "Chrome: 已打开；如目标网站需要登录，请在浏览器中手动完成"
                else:
                    status = "Chrome: 已打开，已登录" if is_logged_in(page) else "Chrome: 已打开，未登录"
                self.bridge.browser_status.emit(status)
                self.bridge.log.emit(status)
            except Exception as exc:
                self.bridge.error.emit(str(exc))

        threading.Thread(target=work, daemon=True).start()

    def check_login(self) -> None:
        def work() -> None:
            try:
                if not self.browser.is_open:
                    self.browser.open(self._project_from_ui().session.browser_channel)
                project = self._project_from_ui()
                page = self.browser.get_page()
                goto_and_wait(page, _first_target_url(project))
                if _uses_generic_urls(project):
                    status = "通用网站：请以浏览器页面实际状态为准，登录态会随 Chrome 配置保留"
                else:
                    status = "登录状态：已登录" if is_logged_in(page) else "登录状态：未登录"
                self.bridge.log.emit(status)
            except Exception as exc:
                self.bridge.error.emit(str(exc))

        threading.Thread(target=work, daemon=True).start()

    def start_task(self, mode: str, resume: bool) -> None:
        if self.worker and self.worker.is_alive():
            QMessageBox.warning(self, "任务运行中", "已有任务正在运行")
            return
        self.project = self._project_from_ui()
        errors = self.project.validate()
        if errors:
            QMessageBox.warning(self, "配置校验失败", "\n".join(errors[:12]))
            return
        save_project_profile(self.project)

        state_path = self.project.session.import_state if mode == "import" else self.project.session.export_state
        state = load_task_state(state_path) if resume else None
        if not state or state.mode != mode:
            state = TaskState(
                mode=mode,  # type: ignore[arg-type]
                excel_path=self.project.session.excel_path,
                out_excel_path=self.project.session.out_excel_path or self.project.session.excel_path,
            )
        else:
            state.excel_path = self.project.session.excel_path
            state.out_excel_path = self.project.session.out_excel_path or self.project.session.excel_path

        pages = self.project.to_import_pages() if mode == "import" else self.project.to_export_pages()
        ctx = BizwarContext(
            base_url=self.project.session.base_url,
            gameid=self.project.session.gameid,
            teamid=self.project.session.teamid,
            periodid=self.project.session.periodid,
        )

        def work() -> None:
            try:
                page = self.browser.open(self.project.session.browser_channel)
                self.bridge.browser_status.emit("Chrome: 已打开")
                self.bridge.log.emit(f"开始{'导入' if mode == 'import' else '导出'}任务")
                result = execute_task_loop(
                    page,
                    page.context,
                    self.project.session,
                    ctx,
                    state,
                    pages,
                    dry_run=self.dry_run.isChecked() if mode == "import" else False,
                    skip_precheck=self.skip_precheck.isChecked() or self.dry_run.isChecked(),
                    pause_before_page=self.pause_before_page.isChecked(),
                    log=self.bridge.log.emit,
                    ask_action=self._ask_action,
                )
                self.bridge.log.emit(f"任务结束：{result.status}")
                self.bridge.task_done.emit()
            except Exception as exc:
                self.bridge.error.emit(str(exc))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def _ask_action(self, message: str | None) -> UserAction:
        self.bridge.waiting_action.emit(message or "等待人工确认")
        return self.action_queue.get()

    def _send_action(self, action: str) -> None:
        self.action_queue.put(action)  # type: ignore[arg-type]
        self.action_hint.setText(f"已发送操作：{action}")

    def _show_waiting_action(self, message: str) -> None:
        self.action_hint.setText(f"任务暂停：{message}")
        self._append_log(f"任务暂停：{message}")

    def _refresh_task_status(self) -> None:
        project = self._project_from_ui()
        self.import_status.setText(_format_state("导入", project.session.import_state, len(project.pages)))
        self.export_status.setText(_format_state("导出", project.session.export_state, len(project.pages)))

    def _append_log(self, text: str) -> None:
        self.log_text.append(text)

    def _switch_page(self, index: int) -> None:
        if hasattr(self, "excel_sheet_view") and self.nav.item(index).text() == "Excel Sheet 配置":
            project = self._project_from_ui()
            self.excel_sheet_view.load_project(
                project.session.excel_path,
                project.pages,
                project.import_fields,
                project.export_fields,
            )
        self.stack.setCurrentIndex(index)

    def _on_sheet_fields_changed(self, import_fields: list, export_fields: list) -> None:
        self.import_table.load_fields(import_fields)
        self.export_table.load_fields(export_fields)
        self.project.import_fields = import_fields
        self.project.export_fields = export_fields
        self._schedule_autosave()

    def _browse_excel(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择业务 Excel", "", "Excel (*.xlsx)")
        if path:
            self._load_excel_profile(path)

    def _browse_out_excel(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "选择导出保存路径", "", "Excel (*.xlsx)")
        if path:
            self.out_excel_path.setText(path)
            self._schedule_autosave()

    def _auto_open_browser(self) -> None:
        self.open_browser()

    def _setup_shortcuts(self) -> None:
        for key, action in [("R", "retry"), ("C", "continue"), ("D", "done"), ("S", "skip"), ("Q", "quit")]:
            shortcut = QAction(self)
            shortcut.setShortcut(key)
            shortcut.triggered.connect(lambda checked=False, value=action: self._send_action(value))
            self.addAction(shortcut)

    def _connect_autosave_signals(self) -> None:
        for line in [
            self.base_url,
            self.gameid,
            self.teamid,
            self.periodid,
            self.excel_path,
            self.out_excel_path,
            self.input_sheet,
            self.output_sheet,
            self.browser_channel,
        ]:
            line.textEdited.connect(self._schedule_autosave)

        for table in [self.page_table.table, self.import_table.table, self.export_table.table]:
            table.itemChanged.connect(lambda _item: self._schedule_autosave())
            table.model().rowsInserted.connect(lambda *_args: self._schedule_autosave())
            table.model().rowsRemoved.connect(lambda *_args: self._schedule_autosave())
        for editor in [self.page_table, self.import_table, self.export_table]:
            editor.changed.connect(self._schedule_autosave)

    def _schedule_autosave(self) -> None:
        if not self._autosave_ready:
            return
        self._autosave_timer.start(800)

    def _auto_save_project(self) -> None:
        if not self._autosave_ready:
            return
        try:
            self.project = self._project_from_ui()
            profile_path = save_project_profile(self.project)
            self.game_label.setText(
                f"Game: {self.project.session.gameid or '-'} / Period: {self.project.session.periodid or '-'}"
            )
            if profile_path:
                self._append_log(f"配置已自动保存：{profile_path}")
        except Exception as exc:
            self._append_log(f"自动保存失败：{exc}")

    def _load_excel_profile(self, excel_path: str) -> None:
        base_project = self._project_from_ui()
        self.project = load_project_for_excel(excel_path, base_project=base_project)
        self._load_project_to_ui()
        self._append_log(f"已导入 Excel：{excel_path}")
        self._append_log(f"当前配置文件：{profile_path_for_excel(excel_path)}")
        if not self.project.pages:
            self._append_log("当前 Excel 还没有页面配置，请到「页面管理」新增页面。")
            self.nav.setCurrentRow(2)

    def closeEvent(self, event) -> None:  # noqa: N802
        self.browser.close()
        event.accept()

    def _apply_style(self) -> None:
        self.setStyleSheet(
            """
            QMainWindow { background: #f5f7fb; }
            #TopBar { background: #172033; color: white; }
            #TopBar QLabel { color: white; font-weight: 600; }
            #SideNav {
                background: white;
                border: 1px solid #d9dee8;
                border-radius: 10px;
                padding: 8px;
            }
            #SideNav::item { padding: 12px; border-radius: 8px; }
            #SideNav::item:selected { background: #2f6fed; color: white; }
            #BottomPanel {
                background: white;
                border-top: 1px solid #d9dee8;
            }
            QFrame#Card {
                background: white;
                border: 1px solid #d9dee8;
                border-radius: 12px;
                padding: 12px;
            }
            QPushButton {
                background: #2f6fed;
                color: white;
                border: 0;
                border-radius: 8px;
                padding: 8px 12px;
                font-weight: 600;
            }
            QPushButton:hover { background: #245bd0; }
            QLineEdit, QTextEdit, QTableWidget {
                background: white;
                border: 1px solid #ccd3df;
                border-radius: 8px;
                padding: 6px;
            }
            QHeaderView::section {
                background: #edf2fb;
                padding: 8px;
                border: 0;
                font-weight: 600;
            }
            """
        )


def _path_row(line: QLineEdit, callback, button_text: str = "浏览") -> QWidget:
    widget = QWidget()
    layout = QHBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    btn = QPushButton(button_text)
    btn.clicked.connect(callback)
    layout.addWidget(line, 1)
    layout.addWidget(btn)
    return widget


def _card(title: str) -> QFrame:
    frame = QFrame()
    frame.setObjectName("Card")
    layout = QVBoxLayout(frame)
    label = QLabel(title)
    label.setStyleSheet("font-size: 16px; font-weight: 700;")
    layout.addWidget(label)
    return frame


def _format_state(label: str, path: str, total: int) -> str:
    state = load_task_state(path)
    if not state:
        return f"{label}：未开始（共 {total} 页）"
    current = total if state.status == "done" else min(state.current_index + 1, total)
    return f"{label}：{state.status}，第 {current}/{total} 页，已完成 {len(state.completed_parts)} 页"


def _uses_generic_urls(project: ProjectConfig) -> bool:
    return any(page.enabled and bool(page.url) for page in project.pages)


def _first_target_url(project: ProjectConfig) -> str:
    for page in sorted(project.pages, key=lambda item: item.order):
        if page.enabled and page.url:
            return page.url
    return project.session.base_url.rstrip("/") + "/"


def main() -> None:
    app = QApplication(sys.argv)
    window = BizwarQtApp()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
