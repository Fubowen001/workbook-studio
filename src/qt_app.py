from __future__ import annotations

import os
import queue
import sys
import threading
from collections.abc import Callable
from dataclasses import replace
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .bizwar_browser import PersistentBrowser
from .bizwar_runner import TaskRunControl, execute_task_loop
from .bizwar_state import TaskState, load_task_state
from .bizwar_web import BizwarContext, UserAction
from .config_model import (
    ProjectConfig,
    merge_pages_list,
    page_delete_blockers,
    prune_binding_conflicts,
    prune_rules_for_bindings,
    prune_unused_pages,
    unused_page_names,
)
from .rule_editor import RuleEditor
from .config_store import (
    export_config_template,
    load_project,
    load_project_for_excel,
    load_project_from_excel,
    profile_path_for_excel,
    save_project_profile,
)
from .excel_sheet_view import ExcelSheetView
from .field_editor import PageOverridePanel, PageTable
from .url_params_editor import UrlParamsTable
from .url_params import (
    apply_variable_updates,
    merge_session_url_values,
    render_url_template,
    strip_page_scoped_from_variables,
    unified_param_display_keys,
)
from .page_urls import resolve_page_url
from .import_flow import (
    rename_page_references,
    renumber_flow_by_page,
    sync_export_flow_from_bindings,
    sync_flow_from_bindings,
)
from .import_flow_editor import ImportFlowEditor
from .export_flow_editor import ExportFlowEditor
from .picker_bridge import PickerBridge
from .system_browser import BROWSER_LABELS, list_browser_choices


class UiBridge(QObject):
    log = Signal(str)
    browser_status = Signal(str)
    task_status = Signal(str)
    waiting_action = Signal(str)
    task_done = Signal()
    task_paused = Signal()
    task_resumed = Signal()
    error = Signal(str)


class BizwarQtApp(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("workbook-studio")
        self.resize(1280, 820)
        self.setMinimumSize(1050, 680)

        self.project = load_project().normalized()
        self.browser = PersistentBrowser(self.project.session.chrome_profile)
        self.picker_bridge = PickerBridge()
        self.picker_bridge.start()
        self.bridge = UiBridge()
        self.action_queue: queue.Queue[UserAction] = queue.Queue()
        self.browser_jobs: queue.Queue[Callable[[], None]] = queue.Queue()
        self.browser_thread = threading.Thread(target=self._browser_loop, daemon=True)
        self.browser_thread.start()
        self.worker: threading.Thread | None = None
        self._task_running = False
        self._task_paused = False
        self._run_control: TaskRunControl | None = None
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
        self.chrome_label.setText("本机浏览器：配置点选与自动任务均使用下方所选浏览器；关闭程序后浏览器保持打开")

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
        self.chrome_label = QLabel("本机浏览器：未打开")
        self.game_label = QLabel("Game: -")
        excel_btn = QPushButton("选择/导入 Excel")
        open_btn = QPushButton("打开网站")
        login_btn = QPushButton("检查登录")
        save_btn = QPushButton("保存当前 Excel 配置")
        import_run_btn = QPushButton("执行录入")
        export_run_btn = QPushButton("执行导出")
        excel_btn.clicked.connect(self._browse_excel)
        open_btn.clicked.connect(self.open_browser)
        login_btn.clicked.connect(self.check_login)
        save_btn.clicked.connect(self.save_all)
        import_run_btn.clicked.connect(lambda: self.start_task("import", False))
        export_run_btn.clicked.connect(lambda: self.start_task("export", False))
        top_layout.addWidget(QLabel("workbook-studio"))
        top_layout.addStretch()
        top_layout.addWidget(self.game_label)
        top_layout.addSpacing(16)
        top_layout.addWidget(self.chrome_label)
        top_layout.addWidget(excel_btn)
        top_layout.addWidget(open_btn)
        top_layout.addWidget(login_btn)
        top_layout.addWidget(save_btn)
        top_layout.addWidget(import_run_btn)
        top_layout.addWidget(export_run_btn)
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
            "录入规则",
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
        self._build_rules_page()
        self._build_export_page()
        self._build_run_page()
        self._build_config_io_page()

        bottom = QFrame()
        bottom.setObjectName("BottomPanel")
        bottom_layout = QVBoxLayout(bottom)
        bottom_layout.setContentsMargins(12, 8, 12, 12)
        action_row = QHBoxLayout()
        self.action_hint = QLabel("出错暂停时可用「重试」；「退出」取消当次任务")
        action_row.addWidget(self.action_hint)
        action_row.addStretch()
        for label, action in [
            ("重试 R", "retry"),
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
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        scroll_body = QWidget()
        scroll_layout = QVBoxLayout(scroll_body)
        scroll_layout.setContentsMargins(0, 0, 8, 0)
        scroll_layout.setSpacing(14)

        basic_card = _section_card("基础配置")
        basic_grid = QGridLayout()
        basic_grid.setHorizontalSpacing(16)
        basic_grid.setVerticalSpacing(10)
        basic_grid.setColumnStretch(1, 1)
        basic_grid.setColumnStretch(3, 1)

        self.base_url = QLineEdit()
        self.entry_url = QLineEdit()
        self.entry_url.setPlaceholderText("{base_url}/games/welcome?gameid={gameid}&teamid={teamid}")
        self.excel_path = QLineEdit()
        self.out_excel_path = QLineEdit()
        self.input_sheet = QLineEdit()
        self.output_sheet = QLineEdit()
        self.picker_browser = QComboBox()
        for key, label in list_browser_choices():
            self.picker_browser.addItem(label, key)
        self.operation_interval = QDoubleSpinBox()
        self.operation_interval.setRange(0, 10)
        self.operation_interval.setDecimals(2)
        self.operation_interval.setValue(0)
        self.operation_interval.hide()

        basic_grid.addWidget(_field_label("站点地址"), 0, 0)
        basic_grid.addWidget(self.base_url, 0, 1, 1, 3)
        basic_grid.addWidget(_field_label("入口 URL"), 1, 0)
        basic_grid.addWidget(self.entry_url, 1, 1, 1, 3)
        basic_grid.addWidget(_field_label("业务 Excel"), 2, 0)
        basic_grid.addWidget(_path_row(self.excel_path, self._browse_excel, "选择/导入"), 2, 1, 1, 3)
        basic_grid.addWidget(_field_label("导出保存路径"), 3, 0)
        basic_grid.addWidget(_path_row(self.out_excel_path, self._browse_out_excel), 3, 1, 1, 3)
        basic_grid.addWidget(_field_label("默认录入 Sheet"), 4, 0)
        basic_grid.addWidget(self.input_sheet, 4, 1)
        basic_grid.addWidget(_field_label("默认回填 Sheet"), 4, 2)
        basic_grid.addWidget(self.output_sheet, 4, 3)
        basic_grid.addWidget(_field_label("本机浏览器"), 5, 0)
        basic_grid.addWidget(self.picker_browser, 5, 1, 1, 3)
        browser_hint = QLabel(
            "自动任务使用本机 Chrome/Edge；登录态保存在 state/chrome_profile（首次登录后永久有效）。"
            "若要用日常浏览器的登录态，在 config/session.yaml 设置 use_daily_chrome: true（需先关闭 Chrome）。"
        )
        browser_hint.setWordWrap(True)
        browser_hint.setProperty("role", "muted")
        basic_grid.addWidget(browser_hint, 7, 0, 1, 4)
        basic_card.layout().addLayout(basic_grid)
        scroll_layout.addWidget(basic_card)

        params_card = _section_card("比赛 / URL 参数")
        params_layout = params_card.layout()
        params_hint = QLabel("换比赛时修改全局参数；页面级参数（如 part）在各页面 URL 中独立保存。")
        params_hint.setWordWrap(True)
        params_hint.setProperty("role", "muted")
        params_layout.addWidget(params_hint)

        self.url_params_table = UrlParamsTable()
        self.url_params_table.setMinimumHeight(280)
        params_layout.addWidget(self.url_params_table)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(8)
        self.preset_combo = QComboBox()
        self.preset_combo.setEditable(False)
        self.preset_combo.setMinimumWidth(180)
        save_preset_btn = QPushButton("保存为预设")
        apply_preset_btn = QPushButton("应用预设")
        save_preset_btn.setProperty("variant", "secondary")
        apply_preset_btn.setProperty("variant", "secondary")
        save_preset_btn.clicked.connect(self._save_variable_preset)
        apply_preset_btn.clicked.connect(self._apply_variable_preset)
        preset_row.addWidget(QLabel("参数预设"))
        preset_row.addWidget(self.preset_combo, 1)
        preset_row.addWidget(save_preset_btn)
        preset_row.addWidget(apply_preset_btn)
        params_layout.addLayout(preset_row)
        scroll_layout.addWidget(params_card)

        preview_card = _section_card("URL 预览")
        preview_layout = preview_card.layout()
        preview_hint = QLabel("根据当前参数渲染出的实际链接，便于核对是否指向正确比赛。")
        preview_hint.setWordWrap(True)
        preview_hint.setProperty("role", "muted")
        preview_layout.addWidget(preview_hint)
        self.url_preview = QListWidget()
        self.url_preview.setObjectName("UrlPreviewList")
        self.url_preview.setMinimumHeight(120)
        self.url_preview.setMaximumHeight(220)
        self.url_preview.setAlternatingRowColors(True)
        preview_layout.addWidget(self.url_preview)
        scroll_layout.addWidget(preview_card)
        scroll_layout.addStretch()

        scroll.setWidget(scroll_body)
        page_layout.addWidget(scroll)
        self.stack.addWidget(page)

    def _build_pages_page(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(
            QLabel(
                "仅显示有录入/导出步骤的页面。URL 使用模板 + 项目设置中的 URL 参数；"
                "换比赛时只需修改项目设置里的参数值。"
            )
        )
        pages_toolbar = QHBoxLayout()
        self.cleanup_pages_btn = QPushButton("清理未使用页面")
        self.cleanup_pages_btn.setProperty("role", "secondary")
        self.cleanup_pages_btn.clicked.connect(self._cleanup_unused_pages)
        pages_toolbar.addWidget(self.cleanup_pages_btn)
        pages_toolbar.addStretch()
        layout.addLayout(pages_toolbar)
        self.page_table = PageTable()
        layout.addWidget(self.page_table)
        override_label = QLabel("页面参数覆盖（高级）")
        override_label.setProperty("role", "section")
        layout.addWidget(override_label)
        self.page_override = PageOverridePanel()
        layout.addWidget(self.page_override)
        self.page_table.page_selected.connect(self._on_page_table_selected)
        self.page_override.changed.connect(self._on_page_override_changed)
        self.page_override.unified_changed.connect(self._on_page_unified_changed)
        self.stack.addWidget(page)

    def _build_excel_sheet_page(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        intro = QHBoxLayout()
        intro.addWidget(
            QLabel("按 Excel Sheet 展示业务表。选中单元格后，直接在 live 业务网站中点选元素完成绑定。"),
            1,
        )
        choose_btn = QPushButton("选择/导入 Excel")
        choose_btn.clicked.connect(self._browse_excel)
        intro.addWidget(choose_btn)
        layout.addLayout(intro)
        self.excel_sheet_view = ExcelSheetView()
        self.excel_sheet_view.set_picker_bridge(self.picker_bridge)
        self.excel_sheet_view.fields_changed.connect(self._on_sheet_fields_changed)
        self.excel_sheet_view.pages_changed.connect(self._on_sheet_pages_changed)
        self.excel_sheet_view.page_renamed.connect(self._on_import_flow_page_renamed)
        self.excel_sheet_view.url_variables_changed.connect(self._on_url_variables_changed)
        self.excel_sheet_view.confirm_step_added.connect(self._on_excel_confirm_step_added)
        self.excel_sheet_view.log.connect(self._append_log)
        self.excel_sheet_view.run_import_requested.connect(lambda: self.start_task("import", False))
        self.excel_sheet_view.run_export_requested.connect(lambda: self.start_task("export", False))
        self.excel_sheet_view.set_persistent_browser_opener(self._open_url_in_automation_browser)
        layout.addWidget(self.excel_sheet_view)
        self.stack.addWidget(page)

    def _build_import_page(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("录入流程：按页面编排步骤顺序；确认步骤在流程中独立配置。"))
        self.import_flow_editor = ImportFlowEditor()
        self.import_flow_editor.set_picker_bridge(self.picker_bridge)
        self.import_flow_editor.flow_changed.connect(self._on_import_flow_changed)
        self.import_flow_editor.pages_changed.connect(self._on_import_flow_pages_changed)
        self.import_flow_editor.page_renamed.connect(self._on_import_flow_page_renamed)
        self.import_flow_editor.url_variables_changed.connect(self._on_url_variables_changed)
        self.import_flow_editor.cleanup_unused_pages.connect(self._cleanup_unused_pages)
        self.import_flow_editor.bindings_updated.connect(self._on_import_flow_bindings_updated)
        layout.addWidget(self.import_flow_editor, 1)
        self.stack.addWidget(page)

    def _build_rules_page(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.rule_editor = RuleEditor()
        self.rule_editor.rules_changed.connect(self._on_rules_changed)
        layout.addWidget(self.rule_editor)
        self.stack.addWidget(page)

    def _build_export_page(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("导出流程：按页面编排步骤顺序；绑定请在 Excel Sheet 配置中点选。"))
        self.export_flow_editor = ExportFlowEditor()
        self.export_flow_editor.flow_changed.connect(self._on_export_flow_changed)
        self.export_flow_editor.pages_changed.connect(self._on_export_flow_pages_changed)
        self.export_flow_editor.page_renamed.connect(self._on_export_flow_page_renamed)
        self.export_flow_editor.cleanup_unused_pages.connect(self._cleanup_unused_pages)
        self.export_flow_editor.bindings_updated.connect(self._on_export_flow_bindings_updated)
        layout.addWidget(self.export_flow_editor, 1)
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
        status_card.layout().addLayout(status_layout)
        layout.addWidget(status_card)

        option_card = _card("运行选项")
        option_layout = QVBoxLayout()
        option_checks = QHBoxLayout()
        self.dry_run = QCheckBox("录入时只填写不提交")
        self.import_manual_dialog = QCheckBox("录入时手动确认弹框")
        self.skip_precheck = QCheckBox("跳过前序完成校验")
        self.pause_before_page = QCheckBox("每页开始前暂停")
        option_checks.addWidget(self.dry_run)
        option_checks.addWidget(self.import_manual_dialog)
        option_checks.addWidget(self.skip_precheck)
        option_checks.addWidget(self.pause_before_page)
        option_checks.addStretch()
        option_layout.addLayout(option_checks)
        self.run_operation_interval = QDoubleSpinBox()
        self.run_operation_interval.setRange(0, 10)
        self.run_operation_interval.setValue(0)
        self.run_operation_interval.hide()
        start_row = QHBoxLayout()
        start_row.addWidget(QLabel("录入起始页面"))
        self.import_start_page = QComboBox()
        self.import_start_page.setMinimumWidth(160)
        self.import_start_page.setToolTip("选择从哪一页开始执行录入；默认从头执行")
        start_row.addWidget(self.import_start_page)
        start_row.addSpacing(12)
        start_row.addWidget(QLabel("录入截止页面"))
        self.import_end_page = QComboBox()
        self.import_end_page.setMinimumWidth(160)
        self.import_end_page.setToolTip("选择录入执行到哪一页结束（含该页）；默认直到最后")
        start_row.addWidget(self.import_end_page)
        start_row.addStretch()
        option_layout.addLayout(start_row)
        export_range_row = QHBoxLayout()
        export_range_row.addWidget(QLabel("导出起始页面"))
        self.export_start_page = QComboBox()
        self.export_start_page.setMinimumWidth(160)
        self.export_start_page.setToolTip("选择从哪一页开始执行导出；默认从头执行")
        export_range_row.addWidget(self.export_start_page)
        export_range_row.addSpacing(12)
        export_range_row.addWidget(QLabel("导出截止页面"))
        self.export_end_page = QComboBox()
        self.export_end_page.setMinimumWidth(160)
        self.export_end_page.setToolTip("选择导出执行到哪一页结束（含该页）；默认直到最后")
        export_range_row.addWidget(self.export_end_page)
        export_range_row.addStretch()
        option_layout.addLayout(export_range_row)
        option_card.layout().addLayout(option_layout)
        layout.addWidget(option_card)
        layout.addWidget(
            QLabel("录入与导出互不影响：开始录入只跑录入绑定；开始导出只跑导出绑定。")
        )

        control_row = QHBoxLayout()
        control_row.addWidget(QLabel("任务控制"))
        self.pause_task_btn = QPushButton("暂停任务")
        self.resume_task_btn = QPushButton("继续任务")
        self.pause_task_btn.setToolTip("当前页完成后暂停；可用「继续任务」接着跑")
        self.resume_task_btn.setToolTip("恢复已暂停的任务（同一轮运行内）")
        self.pause_task_btn.clicked.connect(self._pause_running_task)
        self.resume_task_btn.clicked.connect(self._resume_running_task)
        control_row.addWidget(self.pause_task_btn)
        control_row.addWidget(self.resume_task_btn)
        control_row.addStretch()
        layout.addLayout(control_row)

        buttons = QHBoxLayout()
        import_group = QVBoxLayout()
        import_group.addWidget(QLabel("录入任务"))
        import_btns = QHBoxLayout()
        for label, resume in [("开始录入", False), ("继续录入", True)]:
            btn = QPushButton(label)
            btn.clicked.connect(lambda checked=False, r=resume: self.start_task("import", r))
            import_btns.addWidget(btn)
        import_group.addLayout(import_btns)
        export_group = QVBoxLayout()
        export_group.addWidget(QLabel("导出任务"))
        export_btns = QHBoxLayout()
        for label, resume in [("开始导出", False), ("继续导出", True)]:
            btn = QPushButton(label)
            btn.clicked.connect(lambda checked=False, r=resume: self.start_task("export", r))
            export_btns.addWidget(btn)
        export_group.addLayout(export_btns)
        buttons.addLayout(import_group)
        buttons.addSpacing(24)
        buttons.addLayout(export_group)
        buttons.addStretch()
        layout.addLayout(buttons)
        layout.addStretch()
        self._update_task_control_buttons()
        self.stack.addWidget(page)

    def _build_config_io_page(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        card = _card("Excel 配置导入/导出")
        card_layout = QVBoxLayout()
        card_layout.addWidget(QLabel("支持 Excel 配置批量导入/导出；页面点选请在「Excel Sheet 配置」中直接连接业务网站完成。"))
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
        card.layout().addLayout(card_layout)
        layout.addWidget(card)
        layout.addStretch()
        self.stack.addWidget(page)

    def _connect_bridge(self) -> None:
        self.bridge.log.connect(self._append_log)
        self.bridge.browser_status.connect(self.chrome_label.setText)
        self.bridge.task_status.connect(self._append_log)
        self.bridge.waiting_action.connect(self._show_waiting_action)
        self.bridge.task_done.connect(self._on_task_done)
        self.bridge.task_paused.connect(self._on_task_paused)
        self.bridge.task_resumed.connect(self._on_task_resumed)
        self.bridge.error.connect(lambda msg: QMessageBox.critical(self, "错误", msg))

    def _load_project_to_ui(self) -> None:
        was_ready = self._autosave_ready
        self._autosave_ready = False
        self.project = self.project.normalized()
        s = self.project.session
        self.base_url.setText(s.base_url)
        self.entry_url.setText(s.entry_url)
        self.excel_path.setText(s.excel_path)
        self.out_excel_path.setText(s.out_excel_path)
        self.input_sheet.setText(s.input_sheet)
        self.output_sheet.setText(s.output_sheet)
        channel = s.browser_channel or "chrome"
        picker_preset = _browser_channel_to_picker_preset(channel)
        picker_idx = self.picker_browser.findData(picker_preset)
        self.picker_browser.setCurrentIndex(picker_idx if picker_idx >= 0 else 0)
        self.excel_sheet_view.browser_picker.set_browser(picker_preset)
        self._load_url_params_to_table(s)
        self._reload_preset_combo(s.variable_presets)
        self._set_operation_interval(s.operation_interval_sec)
        self._reload_pages_table()
        self._refresh_import_flow_editor()
        self._refresh_export_flow_editor()
        self._refresh_rule_editor()
        self.excel_sheet_view.load_project(
            s.excel_path,
            self.project.pages,
            self.project.import_fields,
            self.project.export_fields,
            self.project.table_exports,
        )
        self._sync_session_context_to_views()
        self._refresh_url_preview()
        self.game_label.setText(self._session_summary_label())
        self._refresh_run_start_pages()
        self._autosave_ready = was_ready

    def _session_summary_label(self) -> str:
        values = self.project._session_url_values()
        gameid = values.get("gameid") or "-"
        periodid = values.get("periodid") or "-"
        return f"Game: {gameid} / Period: {periodid}"

    def _refresh_url_param_ui(self) -> None:
        active_names = self.project.import_page_names() | self.project.export_page_names()
        page_scoped = self.project.session.page_scoped_variables
        key_order = unified_param_display_keys(
            self.project.pages,
            self.project.session.variables,
            active_page_names=active_names,
            page_scoped_variables=page_scoped,
        )
        values = merge_session_url_values(
            base_url=self.project.session.base_url,
            gameid=self.project.session.gameid,
            teamid=self.project.session.teamid,
            periodid=self.project.session.periodid,
            input_sheet=self.project.session.input_sheet,
            output_sheet=self.project.session.output_sheet,
            excel_path=self.project.session.excel_path,
            out_excel_path=self.project.session.out_excel_path,
            variables=strip_page_scoped_from_variables(
                self.project.session.variables,
                page_scoped,
            ),
        )
        display = {key: values.get(key, "") for key in key_order}
        for key in page_scoped:
            if key not in display:
                display[key] = ""
        if self._autosave_ready:
            current = self.url_params_table.variables()
            for key in current:
                if key not in display:
                    display[key] = current[key]
                else:
                    display[key] = current.get(key, display[key])
            for key in self.url_params_table.page_scoped_keys():
                if key not in display:
                    display[key] = ""
        self.url_params_table.load_variables(
            display,
            key_order=key_order + [k for k in page_scoped if k not in key_order],
            page_scoped=page_scoped,
        )

    def _load_url_params_to_table(self, session) -> None:
        self._refresh_url_param_ui()

    def _reload_pages_table(self) -> None:
        managed = self.project.pages_for_management()
        self.page_table.set_delete_blocker(
            lambda name: page_delete_blockers(self.project, name)
        )
        self.page_table.load_pages(
            self.project.pages,
            managed_names={page.name for page in managed},
        )
        row = self.page_table.table.currentRow()
        if row >= 0:
            self.page_table._emit_page_selected()
        else:
            self.page_override.clear()

    def _on_page_table_selected(self, page) -> None:
        if page is None:
            self.page_override.clear()
            return
        values = self.project._session_url_values()
        for project_page in self.project.pages:
            if project_page.name == page.name:
                self.page_override.load_page(project_page, values)
                return
        self.page_override.load_page(page, values)

    def _on_page_override_changed(self) -> None:
        page_name = self.page_override.page_name()
        if not page_name:
            return
        use_custom = self.page_override.enable_check.isChecked()
        url_variables = self.page_override.override_state()[1] if use_custom else {}
        pages = []
        updated_page = None
        for page in self.project.pages:
            if page.name == page_name:
                updated_page = replace(
                    page,
                    use_custom_variables=use_custom,
                    url_variables=url_variables,
                )
                pages.append(updated_page)
            else:
                pages.append(page)
        if updated_page is None:
            return
        self.project = replace(self.project, pages=pages)
        self.page_table.update_page_metadata(updated_page)
        self.excel_sheet_view.update_pages(pages)
        if not use_custom:
            self._on_page_unified_changed(self.page_override.unified_values_from_table())
        else:
            self._refresh_url_preview()
            self._schedule_autosave()

    def _on_page_unified_changed(self, updates: dict[str, str]) -> None:
        if not updates:
            return
        session = apply_variable_updates(
            self.project.session,
            updates,
            page_scoped_variables=self.project.session.page_scoped_variables,
        )
        self.project = replace(self.project, session=session)
        self._load_url_params_to_table(session)
        self._sync_session_context_to_views()
        self._refresh_url_preview()
        self.game_label.setText(self._session_summary_label())
        self._schedule_autosave()

    def _variables_from_table(self) -> dict[str, str]:
        table_vars = self.url_params_table.variables()
        page_scoped = self.url_params_table.page_scoped_keys()
        merged = strip_page_scoped_from_variables(
            self.project.session.variables,
            page_scoped,
        )
        for key, value in table_vars.items():
            stripped = value.strip()
            if stripped:
                merged[key] = stripped
            elif key not in merged:
                merged[key] = ""
        return merged

    def _page_scoped_from_table(self) -> tuple[str, ...]:
        return tuple(self.url_params_table.page_scoped_keys())

    def _sync_session_context_to_views(self) -> None:
        s = self.project.session
        values = self.project._session_url_values()
        self.excel_sheet_view.set_session_context(
            base_url=s.base_url,
            gameid=values.get("gameid", ""),
            teamid=values.get("teamid", ""),
            periodid=values.get("periodid", ""),
            variables=s.variables,
            excel_path=s.excel_path,
            input_sheet=s.input_sheet,
            output_sheet=s.output_sheet,
            page_scoped_variables=s.page_scoped_variables,
        )
        self.import_flow_editor.set_session_context(
            base_url=s.base_url,
            gameid=values.get("gameid", ""),
            teamid=values.get("teamid", ""),
            periodid=values.get("periodid", ""),
            variables=s.variables,
            excel_path=s.excel_path,
            input_sheet=s.input_sheet,
            output_sheet=s.output_sheet,
            page_scoped_variables=s.page_scoped_variables,
        )

    def _reload_preset_combo(self, presets: dict[str, dict[str, str]]) -> None:
        current = self.preset_combo.currentText()
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        self.preset_combo.addItem("（选择预设）", "")
        for name in sorted(presets):
            self.preset_combo.addItem(name, name)
        index = self.preset_combo.findData(current)
        self.preset_combo.setCurrentIndex(index if index >= 0 else 0)
        self.preset_combo.blockSignals(False)

    def _refresh_url_preview(self) -> None:
        s = self.project.session
        values = self.project._session_url_values()
        self.url_preview.clear()
        entry = self.entry_url.text().strip() or s.entry_url
        if entry:
            try:
                url = render_url_template(entry, values)
                self._add_preview_item("入口", url)
            except RuntimeError as exc:
                self._add_preview_item("入口", f"无法渲染：{exc}")
        for page in self.project.pages_for_management():
            if not page.enabled:
                continue
            try:
                url = resolve_page_url(
                    page,
                    base_url=s.base_url,
                    gameid=values.get("gameid", ""),
                    teamid=values.get("teamid", ""),
                    periodid=values.get("periodid", ""),
                    variables=s.variables,
                    input_sheet=s.input_sheet,
                    output_sheet=s.output_sheet,
                    excel_path=s.excel_path,
                    out_excel_path=s.out_excel_path,
                )
                label = page.name
                if page.use_custom_variables:
                    overridden = [key for key, value in page.url_variables.items() if str(value).strip()]
                    if overridden:
                        label = f"{page.name}（覆盖: {', '.join(overridden)}）"
                self._add_preview_item(label, url)
            except RuntimeError as exc:
                self._add_preview_item(page.name, f"无法渲染：{exc}")
        if self.url_preview.count() == 0:
            item = QListWidgetItem("暂无页面 URL 预览")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.url_preview.addItem(item)

    def _add_preview_item(self, label: str, url: str) -> None:
        item = QListWidgetItem(f"{label}\n{url}")
        item.setToolTip(url)
        self.url_preview.addItem(item)

    def _on_url_variables_changed(self, updates: dict[str, str], diffs: list[str]) -> None:
        if not updates:
            return
        session = apply_variable_updates(
            self.project.session,
            updates,
            page_scoped_variables=self.project.session.page_scoped_variables,
        )
        self.project = replace(self.project, session=session)
        self._load_url_params_to_table(session)
        self._sync_session_context_to_views()
        self._refresh_url_preview()
        self.game_label.setText(self._session_summary_label())
        self._schedule_autosave()

    def _save_variable_preset(self) -> None:
        from PySide6.QtWidgets import QInputDialog

        name, ok = QInputDialog.getText(self, "保存参数预设", "预设名称：")
        if not ok:
            return
        name = name.strip()
        if not name:
            return
        presets = dict(self.project.session.variable_presets)
        presets[name] = self.url_params_table.variables()
        session = replace(self.project.session, variable_presets=presets)
        self.project = replace(self.project, session=session)
        self._reload_preset_combo(presets)
        self._schedule_autosave()
        self._append_log(f"已保存 URL 参数预设：{name}")

    def _apply_variable_preset(self) -> None:
        name = self.preset_combo.currentData() or ""
        if not name:
            QMessageBox.information(self, "选择预设", "请先选择一个参数预设")
            return
        preset = self.project.session.variable_presets.get(str(name))
        if not preset:
            return
        self.url_params_table.set_variables(preset, merge=False)
        self._schedule_autosave()
        self._refresh_url_preview()
        self._append_log(f"已应用 URL 参数预设：{name}")

    def _bindings_from_ui(self) -> tuple[list, list, list]:
        """Excel Sheet 视图持有最新的点选绑定，优先作为真源。

        若 Sheet 视图尚未加载/误变成空绑定，而内存项目里仍有录入/导出绑定，
        则回退到项目绑定，避免 normalized() 把 flow 里的 fill/table 步骤冲掉。
        """
        project_import = list(self.project.import_fields)
        project_export = list(self.project.export_fields)
        project_tables = list(self.project.table_exports)
        if not hasattr(self, "excel_sheet_view"):
            return project_import, project_export, project_tables

        import_fields, export_fields, table_exports = self.excel_sheet_view.project_fields()
        import_fields = list(import_fields)
        export_fields = list(export_fields)
        table_exports = list(table_exports)

        def _has_import(fields: list, tables: list) -> bool:
            if fields:
                return True
            return any(getattr(t, "direction", "") == "import" for t in tables)

        def _has_export(fields: list, tables: list) -> bool:
            if fields:
                return True
            return any(getattr(t, "direction", "") == "export" for t in tables)

        if not _has_import(import_fields, table_exports) and _has_import(project_import, project_tables):
            import_fields = project_import
            table_exports = [
                *([t for t in table_exports if getattr(t, "direction", "") != "import"]),
                *([t for t in project_tables if getattr(t, "direction", "") == "import"]),
            ]
        if not _has_export(export_fields, table_exports) and _has_export(project_export, project_tables):
            export_fields = project_export
            table_exports = [
                *([t for t in table_exports if getattr(t, "direction", "") != "export"]),
                *([t for t in project_tables if getattr(t, "direction", "") == "export"]),
            ]
        return import_fields, export_fields, table_exports

    def _project_from_ui(self) -> ProjectConfig:
        variables = self._variables_from_table()
        session = replace(
            self.project.session,
            base_url=self.base_url.text().strip().rstrip("/"),
            gameid=variables.get("gameid", ""),
            teamid=variables.get("teamid", ""),
            periodid=variables.get("periodid", ""),
            excel_path=self.excel_path.text().strip(),
            out_excel_path=self.out_excel_path.text().strip(),
            input_sheet=self.input_sheet.text().strip() or "录入",
            output_sheet=self.output_sheet.text().strip() or "回填",
            browser_channel=_picker_preset_to_browser_channel(
                self.picker_browser.currentData() or "default"
            ),
            variables=variables,
            entry_url=self.entry_url.text().strip(),
            operation_interval_sec=self._operation_interval_value(),
            page_scoped_variables=self._page_scoped_from_table(),
        )
        from .url_params import sync_session_game_aliases

        session = sync_session_game_aliases(session)
        import_fields, export_fields, table_exports = self._bindings_from_ui()
        import_flow = self.import_flow_editor.flow()
        if not import_flow and self.project.import_flow:
            import_flow = list(self.project.import_flow)
        export_flow = self.export_flow_editor.flow()
        if not export_flow and self.project.export_flow:
            export_flow = list(self.project.export_flow)
        project = ProjectConfig(
            session=session,
            pages=self.page_table.pages(),
            import_fields=import_fields,
            export_fields=export_fields,
            table_exports=table_exports,
            import_flow=import_flow,
            export_flow=export_flow,
            rules=self.rule_editor.rules(),
            binding_rule_combine=self.rule_editor.binding_rule_combine(),
        ).normalized()
        self.project = project
        self._sync_session_context_to_views()
        self._refresh_url_preview()
        self.game_label.setText(self._session_summary_label())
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

    def _picker_browser_settings(self) -> tuple[str, str]:
        preset = self.picker_browser.currentData() or "default"
        if preset == "custom":
            _, custom = self.excel_sheet_view.browser_picker.browser_settings()
            return preset, custom
        return preset, ""

    def _sync_browser_profile(self, project: ProjectConfig) -> None:
        profile_dir = project.session.chrome_profile
        if self.browser.profile_dir != profile_dir:
            self.browser.detach()
            self.browser.profile_dir = profile_dir

    def _open_url_in_automation_browser(self, url: str) -> str:
        project = self._project_from_ui()
        preset, custom = self._picker_browser_settings()
        self._sync_browser_profile(project)
        self.browser.navigate(
            url,
            preset=preset,
            custom_path=custom,
            use_daily_profile=project.session.use_daily_chrome,
        )
        profile_note = (
            "日常 Chrome 配置"
            if project.session.use_daily_chrome
            else f"配置目录 {self.browser.profile_dir}"
        )
        browser_label = BROWSER_LABELS.get(preset, preset)
        status = f"本机浏览器：已连接（{browser_label}）· {profile_note}"
        self.chrome_label.setText(status)
        return browser_label

    def open_browser(self) -> None:
        """Open target site in the same browser used by automation tasks."""
        try:
            project = self._project_from_ui()
            url = _first_target_url(project)
            browser_label = self._open_url_in_automation_browser(url)
            self._append_log(f"已在自动化浏览器中打开：{url}（{browser_label}）")
            self._append_log("与录入/导出任务共用同一浏览器与配置目录，登录态会自动保留。")
        except Exception as exc:
            QMessageBox.critical(self, "打开失败", str(exc))

    def check_login(self) -> None:
        """Open site in the automation browser; login state persists in profile."""
        try:
            project = self._project_from_ui()
            url = _first_target_url(project)
            browser_label = self._open_url_in_automation_browser(url)
            self._append_log(f"已在自动化浏览器中打开：{url}（{browser_label}）")
            self._append_log("请在此浏览器中确认登录；关闭程序后浏览器窗口会保持打开。")
        except Exception as exc:
            QMessageBox.critical(self, "打开失败", str(exc))

    def start_task(self, mode: str, resume: bool) -> None:
        if self._task_running:
            QMessageBox.warning(self, "任务运行中", "已有任务正在运行")
            return
        self._drain_action_queue()
        self.project = self._project_from_ui()
        if mode == "import":
            if not self.project.import_page_names():
                QMessageBox.warning(
                    self,
                    "无录入绑定",
                    "当前 Excel 没有录入绑定。\n请先在 Sheet 配置中标记「录入」单值或表格。",
                )
                return
        elif not self.project.export_page_names():
            QMessageBox.warning(
                self,
                "无导出绑定",
                "当前 Excel 没有导出绑定。\n请先在 Sheet 配置中标记「导出」单值或表格。",
            )
            return
        errors = self.project.validate()
        if errors:
            QMessageBox.warning(self, "配置校验失败", "\n".join(errors[:12]))
            return
        save_project_profile(self.project)

        preset, custom = self._picker_browser_settings()
        if preset == "firefox":
            QMessageBox.warning(
                self,
                "浏览器不支持自动化",
                "Firefox 暂不支持自动录入/导出。\n请在项目设置中将本机浏览器改为 Chrome 或 Edge。",
            )
            return
        if preset == "default":
            from .system_browser import resolve_chromium_executable

            if not resolve_chromium_executable("default", custom):
                QMessageBox.warning(
                    self,
                    "缺少 Chromium 浏览器",
                    "自动录入/导出需要本机安装 Chrome 或 Edge。\n"
                    "请在项目设置中指定浏览器，或安装 Chrome / Edge 后重试。",
                )
                return

        state_path = self.project.session.import_state if mode == "import" else self.project.session.export_state
        state = load_task_state(state_path) if resume else None
        excel_path = self.project.session.excel_path
        configured_out = (self.project.session.out_excel_path or "").strip()
        if configured_out and excel_path and (
            os.path.normcase(os.path.abspath(configured_out))
            != os.path.normcase(os.path.abspath(excel_path))
        ):
            out_excel_path = configured_out
        else:
            out_excel_path = excel_path
        if not state or state.mode != mode:
            state = TaskState(
                mode=mode,  # type: ignore[arg-type]
                excel_path=excel_path,
                out_excel_path=out_excel_path,
            )
        else:
            state.excel_path = excel_path
            state.out_excel_path = out_excel_path

        pages = self.project.to_import_pages() if mode == "import" else self.project.to_export_pages()
        if not pages:
            QMessageBox.warning(self, "无可执行页面", f"{'录入' if mode == 'import' else '导出'}绑定未匹配到任何页面。")
            return
        if not resume:
            start_combo = self.import_start_page if mode == "import" else self.export_start_page
            start_name = str(start_combo.currentData() or "")
            if start_name:
                start_idx = next((idx for idx, page in enumerate(pages) if page.name == start_name), 0)
                state.current_index = start_idx
        end_combo = self.import_end_page if mode == "import" else self.export_end_page
        end_name = str(end_combo.currentData() or "")
        end_index = len(pages) - 1
        if end_name:
            end_index = next(
                (idx for idx, page in enumerate(pages) if page.name == end_name),
                end_index,
            )
        if state.current_index > end_index:
            QMessageBox.warning(
                self,
                "页面范围无效",
                "起始页面不能晚于截止页面。\n请调整录入/导出的起始页与截止页。",
            )
            return
        values = self.project._session_url_values()
        ctx = BizwarContext(
            base_url=self.project.session.base_url,
            gameid=values.get("gameid", ""),
            teamid=values.get("teamid", ""),
            periodid=values.get("periodid", ""),
        )
        auto_dialogs = not (mode == "import" and self.import_manual_dialog.isChecked())
        interval_sec = self.project.session.operation_interval_sec
        run_control = TaskRunControl()
        run_control.set_hooks(
            on_paused=self.bridge.task_paused.emit,
            on_resumed=self.bridge.task_resumed.emit,
        )
        self._run_control = run_control
        self._task_paused = False
        self._task_running = True
        self._update_task_control_buttons()
        self.action_hint.setText("任务运行中：可点「暂停任务」；当前页完成后会暂停")

        def work() -> None:
            try:
                page = self.browser.open(
                    preset=preset,
                    custom_path=custom,
                    use_daily_profile=self.project.session.use_daily_chrome,
                )
                profile_note = (
                    "日常 Chrome 配置"
                    if self.project.session.use_daily_chrome
                    else f"配置目录 {self.browser.profile_dir}"
                )
                browser_label = BROWSER_LABELS.get(preset, preset)
                self.bridge.browser_status.emit(f"本机浏览器：已连接（{browser_label}）")
                self.bridge.log.emit(
                    f"已连接本机浏览器（{browser_label}），登录态：{profile_note}。"
                    "首次使用请登录一次，之后会自动保留。"
                )
                self.bridge.log.emit(f"操作间隔：{interval_sec} 秒")
                if mode == "import":
                    self.bridge.log.emit(
                        "开始录入任务：按页面顺序执行；自动确认弹框并提交（可在运行选项中改为手动）"
                    )
                    if not resume and state.current_index > 0 and state.current_index < len(pages):
                        self.bridge.log.emit(
                            f"从页面「{pages[state.current_index].name}」开始（第 {state.current_index + 1}/{len(pages)} 页）"
                        )
                else:
                    self.bridge.log.emit("开始导出任务：仅执行导出绑定")
                    if not resume and state.current_index > 0 and state.current_index < len(pages):
                        self.bridge.log.emit(
                            f"从页面「{pages[state.current_index].name}」开始（第 {state.current_index + 1}/{len(pages)} 页）"
                        )
                if end_index < len(pages) - 1:
                    self.bridge.log.emit(
                        f"截止页面「{pages[end_index].name}」（第 {end_index + 1}/{len(pages)} 页）"
                    )
                result = execute_task_loop(
                    page,
                    page.context,
                    self.project.session,
                    ctx,
                    state,
                    pages,
                    self.project.table_exports,
                    dry_run=self.dry_run.isChecked() if mode == "import" else False,
                    skip_precheck=self.skip_precheck.isChecked() or self.dry_run.isChecked(),
                    pause_before_page=self.pause_before_page.isChecked(),
                    pause_before_submit=False,
                    auto_accept_dialogs=auto_dialogs,
                    log=self.bridge.log.emit,
                    ask_action=self._ask_action,
                    import_fields=self.project.import_fields,
                    rules=self.project.rules,
                    binding_rule_combine=self.project.binding_rule_combine,
                    end_index=end_index,
                    run_control=run_control,
                )
                self.bridge.log.emit(f"任务结束：{result.status}")
                self.bridge.task_done.emit()
            except Exception as exc:
                self.bridge.error.emit(str(exc))
                self.bridge.task_done.emit()
            finally:
                self._task_running = False
                self._task_paused = False
                self._run_control = None

        self._run_browser_job(work)

    def _ask_action(self, message: str | None) -> UserAction:
        self.bridge.waiting_action.emit(message or "等待人工确认")
        return self.action_queue.get()

    def _drain_action_queue(self) -> None:
        while True:
            try:
                self.action_queue.get_nowait()
            except queue.Empty:
                break

    def _send_action(self, action: str) -> None:
        if action == "quit":
            self._cancel_running_task()
            return
        if not self._task_running:
            self._append_log("当前没有运行中的任务")
            return
        self.action_queue.put(action)  # type: ignore[arg-type]
        self.action_hint.setText(f"已发送操作：{action}")

    def _cancel_running_task(self) -> None:
        if not self._task_running:
            self._append_log("当前没有运行中的任务可取消")
            return
        if self._run_control is not None:
            self._run_control.request_cancel()
        # Unblock ask_action waiters (error / pause-before-page).
        self.action_queue.put("quit")  # type: ignore[arg-type]
        self.action_hint.setText("已请求取消当次任务")
        self._append_log("已请求取消当次任务")

    def _show_waiting_action(self, message: str) -> None:
        self.action_hint.setText(f"任务暂停：{message}")
        self._append_log(f"任务暂停：{message}")

    def _pause_running_task(self) -> None:
        if not self._task_running or self._run_control is None:
            self._append_log("当前没有运行中的任务可暂停")
            return
        if self._task_paused:
            self._append_log("任务已处于暂停状态")
            return
        self._run_control.request_pause()
        self.action_hint.setText("已请求暂停：当前页完成后暂停")
        self._append_log("已请求暂停：将在当前页完成后暂停")
        self._update_task_control_buttons()

    def _resume_running_task(self) -> None:
        if not self._task_running or self._run_control is None:
            self._append_log("当前没有可继续的运行中任务；若已退出，请用「继续录入/继续导出」")
            return
        self._run_control.request_resume()
        self.action_hint.setText("已请求继续任务")
        self._append_log("已请求继续任务")

    def _on_task_paused(self) -> None:
        self._task_paused = True
        self.action_hint.setText("任务已暂停：点击「继续任务」从当前页继续")
        self._update_task_control_buttons()
        self._refresh_task_status()

    def _on_task_resumed(self) -> None:
        self._task_paused = False
        self.action_hint.setText("任务运行中：可点「暂停任务」；当前页完成后会暂停")
        self._update_task_control_buttons()
        self._refresh_task_status()

    def _on_task_done(self) -> None:
        self._task_running = False
        self._task_paused = False
        self._run_control = None
        self.action_hint.setText("出错暂停时可用「重试」；「退出」取消当次任务")
        self._update_task_control_buttons()
        self._refresh_task_status()

    def _update_task_control_buttons(self) -> None:
        if not hasattr(self, "pause_task_btn"):
            return
        running = self._task_running
        paused = self._task_paused
        self.pause_task_btn.setEnabled(running and not paused)
        self.resume_task_btn.setEnabled(running and paused)

    def _refresh_task_status(self) -> None:
        project = self._project_from_ui()
        import_total = len(project.to_import_pages())
        export_total = len(project.to_export_pages())
        self.import_status.setText(_format_state("导入", project.session.import_state, import_total))
        self.export_status.setText(_format_state("导出", project.session.export_state, export_total))

    def _on_url_params_changed(self) -> None:
        self._refresh_url_preview()
        self.game_label.setText(self._session_summary_label())
        self._schedule_autosave()

    def _append_log(self, text: str) -> None:
        self.log_text.append(text)

    def _switch_page(self, index: int) -> None:
        if hasattr(self, "excel_sheet_view") and self.nav.item(index).text() == "Excel Sheet 配置":
            project = self._project_from_ui()
            if self.excel_sheet_view.excel_path != project.session.excel_path:
                self.excel_sheet_view.load_project(
                    project.session.excel_path,
                    project.pages,
                    project.import_fields,
                    project.export_fields,
                    project.table_exports,
                )
            else:
                self.excel_sheet_view.update_pages(project.pages)
            self._sync_session_context_to_views()
        if hasattr(self, "import_flow_editor") and self.nav.item(index).text() == "录入项配置":
            self._refresh_import_flow_editor()
        if hasattr(self, "export_flow_editor") and self.nav.item(index).text() == "导出项配置":
            self._refresh_export_flow_editor()
        if hasattr(self, "rule_editor") and self.nav.item(index).text() == "录入规则":
            self._refresh_rule_editor()
        if self.nav.item(index).text() == "项目设置":
            self._refresh_url_preview()
        if self.nav.item(index).text() == "页面管理":
            self._reload_pages_table()
        if self.nav.item(index).text() == "任务运行":
            self._refresh_run_start_pages()
        preset = self.picker_browser.currentData() or "default"
        _, custom = self.excel_sheet_view.browser_picker.browser_settings()
        self.excel_sheet_view.browser_picker.set_browser(preset, custom)
        self.stack.setCurrentIndex(index)

    def _on_sheet_fields_changed(self, import_fields: list, export_fields: list, table_exports: list) -> None:
        import_fields, export_fields, table_exports = prune_binding_conflicts(
            import_fields, export_fields, table_exports
        )
        self.project.import_fields = import_fields
        self.project.export_fields = export_fields
        self.project.table_exports = table_exports
        self.project.import_flow = sync_flow_from_bindings(
            self.project.import_flow,
            import_fields,
            [t for t in table_exports if t.direction == "import"],
        )
        self.project.export_flow = sync_export_flow_from_bindings(
            self.project.export_flow,
            export_fields,
            [t for t in table_exports if t.direction == "export"],
        )
        valid_ids = {field.id for field in import_fields if field.id}
        self.project.rules, self.project.binding_rule_combine = prune_rules_for_bindings(
            self.project.rules,
            self.project.binding_rule_combine,
            valid_ids,
        )
        self._refresh_import_flow_editor()
        self._refresh_export_flow_editor()
        self._refresh_rule_editor()
        self._reload_pages_table()
        self._refresh_run_start_pages()
        self._schedule_autosave()

    def _refresh_import_flow_editor(self) -> None:
        self.excel_sheet_view.set_import_flow_steps(self.project.import_flow)
        self.import_flow_editor.set_bindings_context(
            self.project.import_fields,
            self.project.table_exports,
        )
        self.import_flow_editor.load(
            self.project.pages_for_management(),
            self.project.import_flow,
            import_fields=self.project.import_fields,
            table_exports=self.project.table_exports,
        )

    def _refresh_export_flow_editor(self) -> None:
        self.export_flow_editor.set_bindings_context(
            self.project.export_fields,
            self.project.table_exports,
        )
        self.export_flow_editor.load(
            self.project.pages_for_management(),
            self.project.export_flow,
            export_fields=self.project.export_fields,
            table_exports=self.project.table_exports,
        )

    def _refresh_run_start_pages(self) -> None:
        if not hasattr(self, "import_start_page"):
            return
        project = self.project
        import_start = self.import_start_page.currentData()
        import_end = self.import_end_page.currentData()
        export_start = self.export_start_page.currentData()
        export_end = self.export_end_page.currentData()

        self.import_start_page.blockSignals(True)
        self.import_start_page.clear()
        self.import_start_page.addItem("（从头开始）", "")
        for page in project.to_import_pages():
            self.import_start_page.addItem(page.name, page.name)
        import_start_idx = self.import_start_page.findData(import_start)
        self.import_start_page.setCurrentIndex(import_start_idx if import_start_idx >= 0 else 0)
        self.import_start_page.blockSignals(False)

        self.import_end_page.blockSignals(True)
        self.import_end_page.clear()
        self.import_end_page.addItem("（直到最后）", "")
        for page in project.to_import_pages():
            self.import_end_page.addItem(page.name, page.name)
        import_end_idx = self.import_end_page.findData(import_end)
        self.import_end_page.setCurrentIndex(import_end_idx if import_end_idx >= 0 else 0)
        self.import_end_page.blockSignals(False)

        self.export_start_page.blockSignals(True)
        self.export_start_page.clear()
        self.export_start_page.addItem("（从头开始）", "")
        for page in project.to_export_pages():
            self.export_start_page.addItem(page.name, page.name)
        export_start_idx = self.export_start_page.findData(export_start)
        self.export_start_page.setCurrentIndex(export_start_idx if export_start_idx >= 0 else 0)
        self.export_start_page.blockSignals(False)

        self.export_end_page.blockSignals(True)
        self.export_end_page.clear()
        self.export_end_page.addItem("（直到最后）", "")
        for page in project.to_export_pages():
            self.export_end_page.addItem(page.name, page.name)
        export_end_idx = self.export_end_page.findData(export_end)
        self.export_end_page.setCurrentIndex(export_end_idx if export_end_idx >= 0 else 0)
        self.export_end_page.blockSignals(False)

    def _cleanup_unused_pages(self) -> None:
        self.project = self._project_from_ui()
        removed = unused_page_names(self.project)
        if not removed:
            QMessageBox.information(self, "无需清理", "没有未使用的页面。")
            return
        preview = "\n".join(f"· {name}" for name in removed[:20])
        if len(removed) > 20:
            preview += f"\n… 等共 {len(removed)} 个"
        reply = QMessageBox.question(
            self,
            "清理未使用页面",
            f"以下页面没有录入/导出步骤，将被删除：\n\n{preview}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.project, removed = prune_unused_pages(self.project)
        self._load_project_to_ui()
        self._schedule_autosave()
        self._append_log(f"已清理 {len(removed)} 个未使用页面：{', '.join(removed)}")

    def _refresh_rule_editor(self) -> None:
        if not hasattr(self, "rule_editor"):
            return
        book = getattr(self.excel_sheet_view, "wb", None)
        self.rule_editor.set_workbook(book)
        self.rule_editor.load(
            self.project.pages,
            self.project.import_fields,
            self.project.import_flow,
            rules=self.project.rules,
            binding_rule_combine=self.project.binding_rule_combine,
        )

    def _on_rules_changed(self, rules: list, binding_rule_combine: dict) -> None:
        self.project.rules = list(rules)
        self.project.binding_rule_combine = dict(binding_rule_combine)
        self._schedule_autosave()

    def _on_excel_confirm_step_added(self, step) -> None:
        flow = list(self.project.import_flow)
        flow.append(step)
        self.project.import_flow = renumber_flow_by_page(flow)
        self._refresh_import_flow_editor()
        self._schedule_autosave()
        self._append_log(f"录入流程已添加确认步骤：{step.display_title()} → {step.page_name}")

    def _on_import_flow_changed(self, flow: list) -> None:
        self.project.import_flow = list(flow)
        self._schedule_autosave()

    def _on_import_flow_bindings_updated(
        self, import_fields: list, table_exports: list
    ) -> None:
        import_fields, export_fields, table_exports = prune_binding_conflicts(
            import_fields,
            self.project.export_fields,
            table_exports,
        )
        self.project.import_fields = import_fields
        self.project.table_exports = table_exports
        valid_ids = {field.id for field in import_fields if field.id}
        self.project.rules, self.project.binding_rule_combine = prune_rules_for_bindings(
            self.project.rules,
            self.project.binding_rule_combine,
            valid_ids,
        )
        self.excel_sheet_view.update_pages(self.project.pages)
        self.excel_sheet_view.update_project_fields(
            import_fields, self.project.export_fields, table_exports
        )
        self._reload_pages_table()
        self._refresh_import_flow_editor()
        self._refresh_rule_editor()
        self._refresh_run_start_pages()
        self._schedule_autosave()

    def _on_import_flow_pages_changed(self, pages: list) -> None:
        self.project.pages = merge_pages_list(self.project.pages, pages)
        self._reload_pages_table()
        self.excel_sheet_view.update_pages(self.project.pages)
        self._refresh_run_start_pages()
        self._schedule_autosave()

    def _on_import_flow_page_renamed(self, old_name: str, new_name: str) -> None:
        (
            pages,
            import_fields,
            export_fields,
            table_exports,
            import_flow,
            export_flow,
        ) = rename_page_references(
            pages=self.project.pages,
            import_fields=self.project.import_fields,
            export_fields=self.project.export_fields,
            table_exports=self.project.table_exports,
            import_flow=self.project.import_flow,
            export_flow=self.project.export_flow,
            old_name=old_name,
            new_name=new_name,
        )
        self.project.pages = pages
        self.project.import_fields = import_fields
        self.project.export_fields = export_fields
        self.project.table_exports = table_exports
        self.project.import_flow = import_flow
        self.project.export_flow = export_flow
        self._reload_pages_table()
        self.excel_sheet_view.update_pages(pages)
        self.excel_sheet_view.update_project_fields(import_fields, export_fields, table_exports)
        if self.excel_sheet_view.page_name_input.text().strip() == old_name:
            self.excel_sheet_view._set_page_name_text(new_name)
        self._refresh_import_flow_editor()
        self._refresh_export_flow_editor()
        self._refresh_rule_editor()
        self._schedule_autosave()
        self._append_log(f"已重命名页面：{old_name} → {new_name}")

    def _on_export_flow_changed(self, flow: list) -> None:
        self.project.export_flow = list(flow)
        self._schedule_autosave()

    def _on_export_flow_bindings_updated(
        self, export_fields: list, table_exports: list
    ) -> None:
        import_fields, export_fields, table_exports = prune_binding_conflicts(
            self.project.import_fields,
            export_fields,
            table_exports,
        )
        self.project.export_fields = export_fields
        self.project.table_exports = table_exports
        self.project.import_fields = import_fields
        self.excel_sheet_view.update_pages(self.project.pages)
        self.excel_sheet_view.update_project_fields(
            import_fields, export_fields, table_exports
        )
        self._reload_pages_table()
        self._refresh_export_flow_editor()
        self._refresh_run_start_pages()
        self._schedule_autosave()

    def _on_export_flow_pages_changed(self, pages: list) -> None:
        self.project.pages = merge_pages_list(self.project.pages, pages)
        self._reload_pages_table()
        self.excel_sheet_view.update_pages(self.project.pages)
        self._refresh_run_start_pages()
        self._schedule_autosave()

    def _on_export_flow_page_renamed(self, old_name: str, new_name: str) -> None:
        (
            pages,
            import_fields,
            export_fields,
            table_exports,
            import_flow,
            export_flow,
        ) = rename_page_references(
            pages=self.project.pages,
            import_fields=self.project.import_fields,
            export_fields=self.project.export_fields,
            table_exports=self.project.table_exports,
            import_flow=self.project.import_flow,
            export_flow=self.project.export_flow,
            old_name=old_name,
            new_name=new_name,
        )
        self.project.pages = pages
        self.project.import_fields = import_fields
        self.project.export_fields = export_fields
        self.project.table_exports = table_exports
        self.project.import_flow = import_flow
        self.project.export_flow = export_flow
        self._reload_pages_table()
        self.excel_sheet_view.update_pages(pages)
        self.excel_sheet_view.update_project_fields(import_fields, export_fields, table_exports)
        self._refresh_import_flow_editor()
        self._refresh_export_flow_editor()
        self._schedule_autosave()
        self._append_log(f"已重命名页面：{old_name} → {new_name}")

    def _on_sheet_pages_changed(self, pages: list) -> None:
        self.project.pages = merge_pages_list(self.project.pages, pages)
        self._reload_pages_table()
        self.excel_sheet_view.update_pages(self.project.pages)
        self._refresh_url_param_ui()
        self._refresh_url_preview()
        self._refresh_run_start_pages()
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

    def _browser_loop(self) -> None:
        while True:
            job = self.browser_jobs.get()
            try:
                job()
            except Exception as exc:
                self.bridge.error.emit(str(exc))

    def _run_browser_job(self, job: Callable[[], None]) -> None:
        self.browser_jobs.put(job)

    def _set_operation_interval(self, value: float) -> None:
        for spin in (self.operation_interval, self.run_operation_interval):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)

    def _operation_interval_value(self) -> float:
        return float(self.operation_interval.value())

    def _sync_operation_interval_from_project(self, *_args) -> None:
        value = self.operation_interval.value()
        self.run_operation_interval.blockSignals(True)
        self.run_operation_interval.setValue(value)
        self.run_operation_interval.blockSignals(False)
        self._schedule_autosave()

    def _sync_operation_interval_from_run(self, *_args) -> None:
        value = self.run_operation_interval.value()
        self.operation_interval.blockSignals(True)
        self.operation_interval.setValue(value)
        self.operation_interval.blockSignals(False)
        self._schedule_autosave()

    def _setup_shortcuts(self) -> None:
        for key, action in [("R", "retry"), ("Q", "quit")]:
            shortcut = QAction(self)
            shortcut.setShortcut(key)
            shortcut.triggered.connect(lambda checked=False, value=action: self._send_action(value))
            self.addAction(shortcut)

    def _connect_autosave_signals(self) -> None:
        for line in [
            self.base_url,
            self.entry_url,
            self.excel_path,
            self.out_excel_path,
            self.input_sheet,
            self.output_sheet,
        ]:
            line.textEdited.connect(self._schedule_autosave)
        self.picker_browser.currentIndexChanged.connect(self._on_picker_browser_changed)
        self.operation_interval.valueChanged.connect(self._sync_operation_interval_from_project)
        self.run_operation_interval.valueChanged.connect(self._sync_operation_interval_from_run)
        self.url_params_table.changed.connect(self._on_url_params_changed)

        for table in [self.page_table.table]:
            table.itemChanged.connect(lambda _item: self._schedule_autosave())
            table.model().rowsInserted.connect(lambda *_args: self._schedule_autosave())
            table.model().rowsRemoved.connect(lambda *_args: self._schedule_autosave())
        self.page_table.changed.connect(self._schedule_autosave)

    def _on_picker_browser_changed(self) -> None:
        preset = self.picker_browser.currentData() or "default"
        custom = ""
        if preset == "custom":
            _, custom = self.excel_sheet_view.browser_picker.browser_settings()
        self.excel_sheet_view.browser_picker.set_browser(preset, custom)
        self._schedule_autosave()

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
            self.game_label.setText(self._session_summary_label())
            if profile_path:
                self._append_log(f"配置已自动保存：{profile_path}")
        except Exception as exc:
            self._append_log(f"自动保存失败：{exc}")

    def _load_excel_profile(self, excel_path: str) -> None:
        base_project = self._project_from_ui()
        self.project = load_project_for_excel(excel_path, base_project=base_project).normalized()
        self._load_project_to_ui()
        self._append_log(f"已导入 Excel：{excel_path}")
        self._append_log(f"当前配置文件：{profile_path_for_excel(excel_path)}")
        if not self.project.pages:
            self._append_log("当前 Excel 还没有页面配置，请到「页面管理」新增页面。")
            self.nav.setCurrentRow(2)

    def closeEvent(self, event) -> None:  # noqa: N802
        self.picker_bridge.stop()
        self.browser.detach()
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
            }
            QFrame#SubCard {
                background: #f8fafc;
                border: 1px solid #e2e8f0;
                border-radius: 10px;
            }
            QLabel[role="card-title"] {
                font-size: 15px;
                font-weight: 700;
                color: #172033;
            }
            QLabel[role="section"] {
                font-size: 13px;
                font-weight: 600;
                color: #334155;
            }
            QLabel[role="field-label"] {
                color: #475569;
                font-weight: 600;
                min-width: 96px;
            }
            QLabel[role="muted"] {
                color: #64748b;
                font-size: 12px;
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
            QPushButton[variant="secondary"] {
                background: #eef2ff;
                color: #2f6fed;
                border: 1px solid #c7d7fe;
            }
            QPushButton[variant="secondary"]:hover { background: #dbe4ff; }
            QLineEdit, QTextEdit, QComboBox, QDoubleSpinBox {
                background: white;
                border: 1px solid #ccd3df;
                border-radius: 8px;
                padding: 6px 8px;
                min-height: 20px;
            }
            QTableWidget#UrlParamsTable {
                background: white;
                border: 1px solid #ccd3df;
                border-radius: 8px;
                gridline-color: #e8edf4;
            }
            QTableWidget#UrlParamsTable::item {
                padding: 4px 8px;
                border: none;
            }
            QTableWidget#UrlParamsTable::item:selected {
                background: #dbe8ff;
                color: #172033;
            }
            QTableWidget#UrlParamsTable QComboBox {
                padding: 2px 6px;
                min-height: 18px;
                border-radius: 6px;
            }
            QListWidget#UrlPreviewList {
                background: #f8fafc;
                border: 1px solid #ccd3df;
                border-radius: 8px;
                padding: 4px;
            }
            QListWidget#UrlPreviewList::item {
                padding: 8px 10px;
                border-radius: 6px;
            }
            QHeaderView::section {
                background: #edf2fb;
                padding: 8px;
                border: 0;
                font-weight: 600;
            }
            QScrollArea {
                background: transparent;
                border: none;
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


def _section_card(title: str) -> QFrame:
    frame = QFrame()
    frame.setObjectName("Card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(10)
    label = QLabel(title)
    label.setProperty("role", "card-title")
    layout.addWidget(label)
    return frame


def _field_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setProperty("role", "field-label")
    label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return label


def _format_state(label: str, path: str, total: int) -> str:
    state = load_task_state(path)
    if not state:
        return f"{label}：未开始（共 {total} 页）"
    current = total if state.status == "done" else min(state.current_index + 1, total)
    return f"{label}：{state.status}，第 {current}/{total} 页，已完成 {len(state.completed_parts)} 页"


def _uses_generic_urls(project: ProjectConfig) -> bool:
    return any(page.enabled and bool(page.url_template or page.url) for page in project.pages)


def _first_target_url(project: ProjectConfig) -> str:
    session = project.session
    entry = session.entry_url.strip()
    values = project._session_url_values()
    if entry:
        try:
            return render_url_template(entry, values)
        except RuntimeError:
            pass
    for page in sorted(project.pages_for_management(), key=lambda item: item.order):
        if not page.enabled:
            continue
        try:
            return resolve_page_url(
                page,
                base_url=session.base_url,
                gameid=values.get("gameid", ""),
                teamid=values.get("teamid", ""),
                periodid=values.get("periodid", ""),
                variables=session.variables,
                input_sheet=session.input_sheet,
                output_sheet=session.output_sheet,
                excel_path=session.excel_path,
                out_excel_path=session.out_excel_path,
            )
        except RuntimeError:
            continue
    return session.base_url.rstrip("/") + "/"


def _browser_channel_to_picker_preset(channel: str) -> str:
    mapping = {"chrome": "chrome", "msedge": "msedge", "firefox": "firefox"}
    return mapping.get(channel or "chrome", "default")


def _picker_preset_to_browser_channel(preset: str) -> str:
    mapping = {
        "chrome": "chrome",
        "msedge": "msedge",
        "firefox": "firefox",
        "custom": "chrome",
        "default": "chrome",
    }
    return mapping.get(preset or "default", "chrome")


def main() -> None:
    app = QApplication(sys.argv)
    window = BizwarQtApp()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
