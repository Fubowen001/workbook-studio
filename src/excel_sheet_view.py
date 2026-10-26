from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter
from PySide6.QtCore import Qt, Signal, QEvent
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .config_model import FieldMapping, PageConfig, TableExportConfig, preserve_field_id, prune_binding_conflicts
from .browser_picker_panel import BrowserPickerPanel
from .page_urls import find_or_create_page_from_browser, resolve_page_url
from .url_params import merge_session_url_values
from .picker_bridge import PickerBridge, PickTarget
from .import_flow import ImportFlowStep, click_step, flow_steps_for_page
from .selector_builder import infer_field_type, normalize_pick_payload


class ExcelSheetView(QWidget):
    fields_changed = Signal(list, list, list)
    pages_changed = Signal(list)
    page_renamed = Signal(str, str)
    url_variables_changed = Signal(dict, list)
    confirm_step_added = Signal(object)
    run_import_requested = Signal()
    run_export_requested = Signal()
    log = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.excel_path = ""
        self.wb = None
        self.pages: list[PageConfig] = []
        self.import_fields: list[FieldMapping] = []
        self.export_fields: list[FieldMapping] = []
        self.table_exports: list[TableExportConfig] = []
        self.tables: dict[str, QTableWidget] = {}
        self._loading_table = False
        self._base_url = ""
        self._gameid = ""
        self._teamid = ""
        self._periodid = ""
        self._variables: dict[str, str] = {}
        self._page_scoped_variables: tuple[str, ...] = ()
        self._pick_direction = "import"
        self._binding_type = "field"
        self._pending_table_anchor: dict | None = None
        self._picker_bridge: PickerBridge | None = None
        self._excel_path = ""
        self._input_sheet = ""
        self._output_sheet = ""
        self._picking_confirm_step = False
        self._import_flow_steps: list[ImportFlowStep] = []
        self._persistent_browser_opener: Callable[[str], str] | None = None
        self._committed_page_name = ""

        self._build_ui()

    def set_persistent_browser_opener(self, opener: Callable[[str], str] | None) -> None:
        self._persistent_browser_opener = opener

    def eventFilter(self, watched, event) -> bool:
        if (
            hasattr(self, "_side_scroll")
            and watched is self._side_scroll.viewport()
            and event.type() == QEvent.Type.Resize
        ):
            self._clamp_side_panel_width()
        return super().eventFilter(watched, event)

    def _clamp_side_panel_width(self) -> None:
        if not hasattr(self, "_side_scroll") or not hasattr(self, "_side_content"):
            return
        width = self._side_scroll.viewport().width()
        if width > 0:
            self._side_content.setMaximumWidth(width)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._clamp_side_panel_width()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        top_wrap = QWidget()
        top_layout = QVBoxLayout(top_wrap)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(6)
        self.path_label = QLabel("未加载 Excel")
        path_row = QHBoxLayout()
        path_row.addWidget(self.path_label, 1)
        top_layout.addLayout(path_row)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        load_btn = QPushButton("读取 Excel")
        save_btn = QPushButton("保存 Excel")
        add_sheet_btn = QPushButton("新增 Sheet")
        del_sheet_btn = QPushButton("删除当前 Sheet")
        load_btn.clicked.connect(self.reload_workbook)
        save_btn.clicked.connect(self.save_workbook)
        add_sheet_btn.clicked.connect(self.add_sheet)
        del_sheet_btn.clicked.connect(self.delete_current_sheet)
        for btn in (load_btn, save_btn, add_sheet_btn, del_sheet_btn):
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setMinimumWidth(0)
            btn_row.addWidget(btn, 1)
        top_layout.addLayout(btn_row)
        root.addWidget(top_wrap)

        main_splitter = QSplitter()
        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(lambda _idx: self._show_selected_mapping())
        main_splitter.addWidget(self.tabs)

        self.browser_picker = BrowserPickerPanel(self)
        self.browser_picker.start_pick_requested.connect(self._start_pick_mode)
        self.browser_picker.stop_pick_requested.connect(self._stop_pick_mode)
        self.browser_picker.open_page_requested.connect(self._open_selected_page)

        side = QWidget()
        side.setObjectName("BindingSidePanel")
        side.setMinimumWidth(300)
        side.setMaximumWidth(400)
        side.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        side_outer = QVBoxLayout(side)
        side_outer.setContentsMargins(0, 0, 0, 0)

        side_scroll = QScrollArea()
        side_scroll.setWidgetResizable(True)
        side_scroll.setFrameShape(QFrame.Shape.NoFrame)
        side_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side_scroll.setSizeAdjustPolicy(QAbstractScrollArea.SizeAdjustPolicy.AdjustIgnored)
        side_content = QWidget()
        self._side_scroll = side_scroll
        self._side_content = side_content
        side_layout = QVBoxLayout(side_content)
        side_layout.setContentsMargins(8, 8, 8, 8)
        side_layout.setSpacing(14)

        header_card, header_layout = _binding_section("")
        self.cell_label = QLabel("未选择单元格")
        self.cell_label.setObjectName("SelectedCell")
        self.cell_meta_label = QLabel("选择左侧 Excel 单元格后开始配置")
        self.cell_meta_label.setProperty("role", "muted")
        self.cell_meta_label.setWordWrap(True)
        header_layout.addWidget(self.cell_label)
        header_layout.addWidget(self.cell_meta_label)
        side_layout.addWidget(header_card)

        task_card, task_layout = _binding_section("执行任务")
        task_hint = QLabel("录入与导出分开执行。默认自动确认弹框并按顺序填表、提交。")
        task_hint.setProperty("role", "muted")
        task_hint.setWordWrap(True)
        task_layout.addWidget(task_hint)
        task_btn_col = QVBoxLayout()
        task_btn_col.setSpacing(8)
        self.run_import_btn = QPushButton("执行录入")
        self.run_export_btn = QPushButton("执行导出")
        self.run_export_btn.setProperty("role", "secondary")
        self.run_import_btn.clicked.connect(self.run_import_requested.emit)
        self.run_export_btn.clicked.connect(self.run_export_requested.emit)
        for btn in (self.run_import_btn, self.run_export_btn):
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setMinimumWidth(0)
            task_btn_col.addWidget(btn)
        task_layout.addLayout(task_btn_col)
        side_layout.addWidget(task_card)

        bind_card, bind_layout = _binding_section("绑定设置")
        direction_wrap = QWidget()
        direction_row = QHBoxLayout(direction_wrap)
        direction_row.setContentsMargins(0, 0, 0, 0)
        direction_row.setSpacing(16)
        self.dir_import = QRadioButton("录入")
        self.dir_export = QRadioButton("导出")
        self.dir_import.setChecked(True)
        self._direction_group = QButtonGroup(self)
        self._direction_group.addButton(self.dir_import)
        self._direction_group.addButton(self.dir_export)
        self.dir_import.toggled.connect(lambda checked: self._set_pick_direction("import") if checked else None)
        self.dir_export.toggled.connect(lambda checked: self._set_pick_direction("export") if checked else None)
        direction_row.addWidget(QLabel("方向"))
        direction_row.addWidget(self.dir_import)
        direction_row.addWidget(self.dir_export)
        direction_row.addStretch()
        bind_layout.addWidget(direction_wrap)

        type_wrap = QWidget()
        type_row = QHBoxLayout(type_wrap)
        type_row.setContentsMargins(0, 0, 0, 0)
        type_row.setSpacing(16)
        self.type_field = QRadioButton("单值字段")
        self.type_table = QRadioButton("表格")
        self.type_field.setChecked(True)
        self._binding_type_group = QButtonGroup(self)
        self._binding_type_group.addButton(self.type_field)
        self._binding_type_group.addButton(self.type_table)
        self.type_field.toggled.connect(lambda checked: self._set_binding_type("field") if checked else None)
        self.type_table.toggled.connect(lambda checked: self._set_binding_type("table") if checked else None)
        type_row.addWidget(QLabel("类型"))
        type_row.addWidget(self.type_field)
        type_row.addWidget(self.type_table)
        type_row.addStretch()
        bind_layout.addWidget(type_wrap)

        self.binding_name_wrap = QWidget()
        binding_name_layout = QVBoxLayout(self.binding_name_wrap)
        binding_name_layout.setContentsMargins(0, 0, 0, 0)
        binding_name_layout.setSpacing(6)
        binding_name_layout.addWidget(QLabel("配置名称"))
        self.binding_label = QLineEdit()
        self.binding_label.setPlaceholderText("录入流程中显示，如：借款金额")
        _fit_side_panel_widget(self.binding_label)
        self.binding_label.editingFinished.connect(lambda: self._save_binding_from_form(auto=True))
        self.binding_label.textChanged.connect(lambda _text: self._update_picker_target_label())
        binding_name_layout.addWidget(self.binding_label)
        bind_layout.addWidget(self.binding_name_wrap)
        side_layout.addWidget(bind_card)

        page_card, page_layout = _binding_section("页面")
        page_layout.addWidget(QLabel("页面名称"))
        self.page_name_input = QLineEdit()
        self.page_name_input.setPlaceholderText("点选后自动识别，可修改名称")
        self.page_name_input.editingFinished.connect(self._commit_page_name_change)
        self.page_name_input.textChanged.connect(self._on_page_name_text_changed)
        _fit_side_panel_widget(self.page_name_input)
        page_layout.addWidget(self.page_name_input)
        self.page_url_label = QLabel("在浏览器打开业务页后自动识别")
        self.page_url_label.setWordWrap(True)
        self.page_url_label.setProperty("role", "muted")
        _fit_side_panel_widget(self.page_url_label)
        page_layout.addWidget(self.page_url_label)
        side_layout.addWidget(page_card)

        pick_card, pick_layout = _binding_section("网页点选")
        pick_hint = QLabel("录入项/表格需先选单元格；确认步骤可直接点选浏览器按钮（可跨 Tab）")
        pick_hint.setProperty("role", "muted")
        pick_hint.setWordWrap(True)
        pick_layout.addWidget(pick_hint)
        self.pick_status_label = QLabel("在业务站打开页面后，油猴脚本会自动上报当前标签页。")
        self.pick_status_label.setWordWrap(True)
        self.pick_status_label.setProperty("role", "muted")
        _fit_side_panel_widget(self.pick_status_label)
        pick_layout.addWidget(self.pick_status_label)
        self.pick_node_btn = QPushButton("选择录入项")
        self.pick_table_btn_side = QPushButton("选择表格起点")
        self.add_confirm_btn = QPushButton("添加确认步骤")
        self.add_confirm_btn.setProperty("role", "secondary")
        self.stop_pick_btn_side = QPushButton("停止点选")
        self.stop_pick_btn_side.setProperty("role", "secondary")
        for btn in (
            self.pick_node_btn,
            self.pick_table_btn_side,
            self.add_confirm_btn,
            self.stop_pick_btn_side,
        ):
            _fit_side_panel_widget(btn)
            btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.pick_node_btn.clicked.connect(lambda: self._start_pick_mode("element"))
        self.pick_table_btn_side.clicked.connect(lambda: self._start_pick_mode("table_anchor"))
        self.add_confirm_btn.clicked.connect(self._start_confirm_pick)
        self.stop_pick_btn_side.clicked.connect(self._stop_pick_mode)
        pick_layout.addWidget(self.pick_node_btn)
        pick_layout.addWidget(self.pick_table_btn_side)
        pick_layout.addWidget(self.add_confirm_btn)
        pick_layout.addWidget(self.stop_pick_btn_side)
        side_layout.addWidget(pick_card)

        self.field_group, field_layout = _binding_section("绑定详情")
        self.web_selector = QLineEdit()
        self.web_selector.setPlaceholderText("点选后自动填入选择器")
        _fit_side_panel_widget(self.web_selector)
        field_layout.addWidget(QLabel("网页选择器"))
        field_layout.addWidget(self.web_selector)
        field_layout.addWidget(QLabel("转换公式"))
        self.binding_transform = QLineEdit()
        self.binding_transform.setPlaceholderText("录入前换算，如 *100 或 percent（Excel 0.09→9）")
        _fit_side_panel_widget(self.binding_transform)
        self.binding_transform.editingFinished.connect(lambda: self._save_binding_from_form(auto=True))
        field_layout.addWidget(self.binding_transform)
        _fit_side_panel_widget(self.field_group)
        side_layout.addWidget(self.field_group)

        self.table_group, table_layout = _binding_section("绑定详情")
        self.table_selector = QLineEdit()
        self.table_selector.setPlaceholderText("点选表格起点后自动填入")
        _fit_side_panel_widget(self.table_selector)
        table_layout.addWidget(QLabel("表格选择器"))
        table_layout.addWidget(self.table_selector)

        table_layout.addWidget(QLabel("网页起点"))
        self.anchor_label = QLabel("—")
        self.anchor_label.setToolTip("在网页表格中点选的单元格；录入/导出从该格向右、向下直到表格末尾")
        self.anchor_label.setWordWrap(True)
        _fit_side_panel_widget(self.anchor_label)
        table_layout.addWidget(self.anchor_label)

        range_hint = QLabel("留空行数/列数则从起点扩展到表格末尾；填写后作为上限，并与网页表格、Excel 数据取较小值")
        range_hint.setProperty("role", "hint")
        range_hint.setWordWrap(True)
        table_layout.addWidget(range_hint)

        range_grid = QGridLayout()
        range_grid.setHorizontalSpacing(8)
        range_grid.setVerticalSpacing(8)
        self.row_count = QLineEdit()
        self.row_count.setPlaceholderText("留空=到表格末行")
        self.column_count = QLineEdit()
        self.column_count.setPlaceholderText("留空=到表格末列")
        for widget in (self.row_count, self.column_count):
            _fit_side_panel_widget(widget)
        range_grid.addWidget(QLabel("行数"), 0, 0)
        range_grid.addWidget(self.row_count, 0, 1)
        range_grid.addWidget(QLabel("列数"), 1, 0)
        range_grid.addWidget(self.column_count, 1, 1)
        range_grid.setColumnStretch(1, 1)
        table_layout.addLayout(range_grid)

        _fit_side_panel_widget(self.table_group)
        side_layout.addWidget(self.table_group)

        action_col = QVBoxLayout()
        action_col.setSpacing(8)
        save_bind_btn = QPushButton("保存绑定")
        clear_btn = QPushButton("清除绑定")
        clear_btn.setProperty("role", "secondary")
        save_bind_btn.clicked.connect(self._save_binding_from_form)
        clear_btn.clicked.connect(self.clear_selected_mapping)
        for btn in (save_bind_btn, clear_btn):
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setMinimumWidth(0)
            action_col.addWidget(btn)
        side_layout.addLayout(action_col)

        help_label = QLabel(
            "右键点选 · 蓝=录入 绿=导出 黄=双向 橙=表格"
        )
        help_label.setWordWrap(True)
        help_label.setProperty("role", "muted")
        _fit_side_panel_widget(help_label)
        self._help_label = help_label
        side_layout.addWidget(help_label)
        side_layout.addStretch()

        _fit_side_panel_widget(side_content)
        side_scroll.setWidget(side_content)
        side_scroll.viewport().installEventFilter(self)
        side_outer.addWidget(side_scroll)
        side.setStyleSheet(
            """
            #BindingSidePanel QFrame#BindingCard {
                background: white;
                border: 1px solid #d9dee8;
                border-radius: 12px;
            }
            #BindingSidePanel QLabel#SelectedCell {
                font-size: 18px;
                font-weight: 700;
                color: #172033;
            }
            #BindingSidePanel QLabel[role="card-title"] {
                font-size: 13px;
                font-weight: 700;
                color: #172033;
            }
            #BindingSidePanel QLabel[role="muted"] {
                color: #5c677d;
                font-size: 12px;
            }
            #BindingSidePanel QPushButton {
                min-width: 0;
            }
            #BindingSidePanel QLineEdit {
                min-width: 0;
            }
            #BindingSidePanel QLabel {
                min-width: 0;
            }
            #BindingSidePanel QPushButton[role="secondary"] {
                background: #eef2f8;
                color: #172033;
            }
            #BindingSidePanel QPushButton[role="secondary"]:hover {
                background: #dfe6f2;
            }
            """
        )
        self._apply_binding_type_ui()
        self._sync_binding_label_visibility()
        self._clamp_side_panel_width()

        main_splitter.addWidget(side)
        main_splitter.setStretchFactor(0, 4)
        main_splitter.setStretchFactor(1, 1)
        root.addWidget(main_splitter, 1)

    def set_session_context(
        self,
        *,
        base_url: str,
        gameid: str = "",
        teamid: str = "",
        periodid: str = "",
        variables: dict[str, str] | None = None,
        excel_path: str = "",
        input_sheet: str = "",
        output_sheet: str = "",
        page_scoped_variables: tuple[str, ...] | list[str] | None = None,
    ) -> None:
        self._base_url = base_url.strip().rstrip("/")
        self._gameid = gameid
        self._teamid = teamid
        self._periodid = periodid
        self._variables = dict(variables or {})
        self._page_scoped_variables = tuple(page_scoped_variables or ())
        self._excel_path = excel_path
        self._input_sheet = input_sheet
        self._output_sheet = output_sheet
        self._update_picker_target_label()

    def set_picker_bridge(self, bridge: PickerBridge) -> None:
        if self._picker_bridge is bridge:
            return
        if self._picker_bridge is not None:
            try:
                self._picker_bridge.pick_received.disconnect(self._on_html_pick)
                self._picker_bridge.active_tab_changed.disconnect(self._on_active_browser_tab)
                self._picker_bridge.status_changed.disconnect(self.pick_status_label.setText)
            except (TypeError, RuntimeError):
                pass
        self._picker_bridge = bridge
        bridge.pick_received.connect(self._on_html_pick)
        bridge.active_tab_changed.connect(self._on_active_browser_tab)
        bridge.status_changed.connect(self.pick_status_label.setText)
        self._help_label.setText(
            f"油猴脚本 · 桥接 127.0.0.1:{bridge.port} · 右键点选 · 蓝=录入 绿=导出 黄=双向 橙=表格"
        )
        self._update_picker_target_label()
        self._update_page_context_display()

    def _on_active_browser_tab(self, tab: dict) -> None:
        if not self.page_name_input.text().strip():
            self._resolve_page_from_pick(tab, silent=True)
        self._update_page_context_display()

    def _update_page_context_display(self) -> None:
        page = self._selected_page()
        if page:
            url = self._resolve_selected_page_url() or page.url_template or ""
            self.page_url_label.setText(url or "—")
            return
        tab = self._picker_bridge.active_browser_tab() if self._picker_bridge else {}
        page_url = str(tab.get("page_url") or "").strip()
        if page_url:
            title = str(tab.get("page_title") or "").strip()
            prefix = f"{title} · " if title else ""
            self.page_url_label.setText(f"{prefix}{page_url}")
        else:
            self.page_url_label.setText("在浏览器打开业务页后自动识别")

    def set_base_url(self, base_url: str) -> None:
        self._base_url = base_url.strip().rstrip("/")

    def _current_direction(self) -> str:
        if self.dir_export.isChecked():
            return "export"
        return "import"

    def _current_binding_type(self) -> str:
        return "table" if self.type_table.isChecked() else "field"

    def _selected_page(self) -> PageConfig | None:
        name = self.page_name_input.text().strip()
        for page in self.pages:
            if page.name == name:
                return page
        return None

    def _resolve_selected_page_url(self) -> str | None:
        page = self._selected_page()
        if not page:
            return None
        return resolve_page_url(
            page,
            base_url=self._base_url,
            gameid=self._gameid,
            teamid=self._teamid,
            periodid=self._periodid,
            variables=self._variables,
            input_sheet=getattr(self, "_input_sheet", ""),
            output_sheet=getattr(self, "_output_sheet", ""),
            excel_path=getattr(self, "_excel_path", self.excel_path),
        )

    def _build_pick_target(self) -> PickTarget | None:
        selected = self.selected_cell()
        if not selected:
            return None
        sheet, cell = selected
        return PickTarget(
            excel_sheet=sheet,
            excel_cell=cell,
            page_name=self.page_name_input.text().strip(),
            direction=self._current_direction(),
        )

    def _emit_pick_variable_updates(self, result, *, silent: bool) -> None:
        updates = dict(result.variable_updates)
        if result.variable_conflicts:
            lines = "\n".join(
                f"{key}: {self._variables.get(key, '(空)')} → {value}"
                for key, value in result.variable_conflicts.items()
            )
            reply = QMessageBox.question(
                self,
                "URL 参数冲突",
                f"以下参数与项目设置中的值不同，是否覆盖？\n\n{lines}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.Yes:
                updates.update(result.variable_conflicts)
        if not updates:
            return
        applied_diffs = [
            diff
            for diff in result.variable_diffs
            if any(diff.startswith(f"{key}:") for key in updates)
        ]
        self.url_variables_changed.emit(updates, applied_diffs)
        if applied_diffs and not silent:
            QMessageBox.information(
                self,
                "URL 参数已更新",
                "已同步到项目设置：\n" + "\n".join(applied_diffs),
            )

    def _update_page_url_label(self, page: PageConfig | None = None) -> None:
        self._update_page_context_display()

    def _session_values(self) -> dict[str, str]:
        return merge_session_url_values(
            base_url=self._base_url,
            gameid=self._gameid,
            teamid=self._teamid,
            periodid=self._periodid,
            input_sheet=getattr(self, "_input_sheet", ""),
            output_sheet=getattr(self, "_output_sheet", ""),
            excel_path=getattr(self, "_excel_path", self.excel_path),
            variables=self._variables,
        )

    def _resolve_page_from_pick(self, payload: dict, *, silent: bool = False) -> PageConfig | None:
        page_url = str(payload.get("page_url") or "").strip()
        if not page_url:
            return self._selected_page()
        preferred_page_name = self.page_name_input.text().strip()
        try:
            result = find_or_create_page_from_browser(
                self.pages,
                page_url,
                str(payload.get("page_title") or ""),
                preferred_page_name=preferred_page_name,
                session_values=self._session_values(),
                page_scoped_variables=self._page_scoped_variables,
            )
        except ValueError as exc:
            if not silent:
                QMessageBox.warning(self, "无效页面", str(exc))
            return None
        created = len(result.pages) > len(self.pages)
        self.pages = result.pages
        self._emit_pick_variable_updates(result, silent=silent)
        if created:
            self._refresh_pages()
        self._set_page_name_text(result.page.name)
        self._update_page_url_label(result.page)
        return result.page

    def _commit_pages(self) -> None:
        self.pages_changed.emit(list(self.pages))

    def _update_picker_target_label(self) -> None:
        selected = self.selected_cell()
        if not selected:
            self.cell_label.setText("未选择单元格")
            self.cell_meta_label.setText("选择左侧 Excel 单元格后开始配置")
            self._sync_pick_buttons_enabled()
            return
        sheet, cell = selected
        self.cell_label.setText(f"{sheet}!{cell}")
        page_name = self.page_name_input.text().strip() or "待识别"
        direction = {"import": "录入", "export": "导出"}[self._current_direction()]
        binding_type = "表格" if self._current_binding_type() == "table" else "单值"
        parts = [direction, binding_type]
        if self.dir_import.isChecked():
            name = self.binding_label.text().strip()
            if name:
                parts.append(name)
        parts.append(page_name)
        self.cell_meta_label.setText(" · ".join(parts))
        self._sync_pick_buttons_enabled()

    def _sync_pick_buttons_enabled(self) -> None:
        has_cell = self.selected_cell() is not None
        for btn in (
            self.pick_node_btn,
            self.pick_table_btn_side,
            self.stop_pick_btn_side,
        ):
            btn.setEnabled(has_cell)

    def _open_selected_page(self) -> None:
        page = self._selected_page()
        url: str | None = None
        page_name = ""
        if page:
            url = self._resolve_selected_page_url()
            page_name = page.name
        elif self._picker_bridge is not None:
            tab = self._picker_bridge.active_browser_tab()
            page_url = str(tab.get("page_url") or "").strip()
            if page_url:
                page = self._resolve_page_from_pick(tab, silent=True)
                if page:
                    url = page_url
                    page_name = page.name
        if not url:
            QMessageBox.warning(
                self,
                "无法打开",
                "请先在浏览器打开业务页，或在顶部「打开网站」进入业务站后再点选。",
            )
            return
        if self._persistent_browser_opener is not None:
            opened = self._persistent_browser_opener(url)
        else:
            opened = self.browser_picker.open_url(url)
        label = page_name or url
        self.log.emit(f"已在自动化浏览器中打开「{label}」：{url}（{opened}）")

    def _start_pick_mode(self, mode: str) -> None:
        if self._picker_bridge is None:
            QMessageBox.warning(self, "桥接未启动", "拾取桥接服务未启动，请重启应用")
            return
        if not self.selected_cell():
            QMessageBox.warning(self, "未选择单元格", "请先在左侧选择一个 Excel 单元格")
            return
        binding_type = self._current_binding_type()
        if mode == "element" and binding_type == "table":
            QMessageBox.information(self, "绑定类型", "当前为表格模式，请点「选择表格起点」")
            return
        if mode == "table_anchor" and binding_type == "field":
            QMessageBox.information(self, "绑定类型", "当前为单值字段模式，请点「选择录入项」")
            return
        target = self._build_pick_target()
        assert target is not None
        self._picker_bridge.set_mode(mode, target=target)
        hint = "选择录入项" if mode == "element" else "选择表格起点"
        self.log.emit(f"已开始{hint}：{target.excel_sheet}!{target.excel_cell}，请在浏览器中右键确认元素")

    def _stop_pick_mode(self) -> None:
        self._picking_confirm_step = False
        if self._picker_bridge:
            self._picker_bridge.stop_picking()
        self.log.emit("已停止浏览器点选")

    def _start_confirm_pick(self) -> None:
        if not self.dir_import.isChecked():
            QMessageBox.information(self, "录入专用", "确认步骤仅用于录入流程")
            return
        if self._picker_bridge is None:
            QMessageBox.warning(self, "桥接未启动", "拾取桥接服务未启动，请重启应用")
            return
        page_name = self.page_name_input.text().strip()
        if not page_name and self._picker_bridge is not None:
            tab = self._picker_bridge.active_browser_tab()
            page = self._resolve_page_from_pick(tab, silent=True)
            page_name = page.name if page else ""
        if not page_name:
            QMessageBox.warning(
                self,
                "缺少页面",
                "请先选择页面，或在浏览器中打开业务页后再添加确认步骤",
            )
            return
        self._picking_confirm_step = True
        self._picker_bridge.set_mode(
            "element",
            target=PickTarget(
                page_name=page_name,
                direction="import",
                pick_role="confirm",
            ),
        )
        self.log.emit(f"请为「{page_name}」在浏览器中右键点选确认/提交按钮（可切换 Tab）")

    def _handle_confirm_step_pick(self, raw: dict) -> None:
        self._picking_confirm_step = False
        if self._picker_bridge:
            self._picker_bridge.stop_picking()
        payload = normalize_pick_payload(raw)
        if payload.get("type") != "element":
            QMessageBox.warning(self, "点选无效", "请点选按钮或可点击元素")
            return
        page = self._resolve_page_from_pick(payload)
        if not page:
            if not str(payload.get("page_url") or "").strip():
                QMessageBox.warning(self, "缺少页面", "点选未返回页面 URL")
            return
        selector = str(payload.get("selector") or "").strip()
        if not selector:
            QMessageBox.warning(self, "缺少选择器", "点选未返回有效选择器")
            return
        label = (
            self.binding_label.text().strip()
            or str(payload.get("label") or "").strip()
            or "确认"
        )
        order = len(flow_steps_for_page(self._local_flow_steps(), page.name))
        step = click_step(page.name, selector, order=order, label=label)
        self._commit_pages()
        self.confirm_step_added.emit(step)
        self.log.emit(f"已添加确认步骤 [{label}] {selector} → {page.name}")

    def _local_flow_steps(self) -> list[ImportFlowStep]:
        return getattr(self, "_import_flow_steps", [])

    def set_import_flow_steps(self, flow: list[ImportFlowStep]) -> None:
        self._import_flow_steps = list(flow)

    def _set_pick_direction(self, direction: str) -> None:
        self._pick_direction = direction
        self._apply_binding_type_ui()
        self._sync_binding_label_visibility()
        self._update_picker_target_label()

    def _sync_binding_label_visibility(self) -> None:
        self.binding_name_wrap.setVisible(self.dir_import.isChecked())

    def _binding_label_for_save(self, sheet: str, cell: str, *, is_table: bool) -> str:
        if not self.dir_import.isChecked():
            return ""
        label = self.binding_label.text().strip()
        if label:
            return label
        if is_table:
            existing = _find_table_export(self.table_exports, sheet, cell)
            return existing.label if existing else ""
        existing = _find_cell_mapping(self.import_fields, sheet, cell)
        return existing.label if existing else ""

    def _binding_transform_for_save(self, sheet: str, cell: str) -> str:
        if not self.dir_import.isChecked():
            return ""
        transform = self.binding_transform.text().strip()
        if transform:
            return transform
        existing = _find_cell_mapping(self.import_fields, sheet, cell)
        return existing.transform if existing else ""

    def _set_binding_type(self, binding_type: str) -> None:
        self._binding_type = binding_type
        self._apply_binding_type_ui()
        self._update_picker_target_label()

    def _apply_binding_type_ui(self) -> None:
        is_table = self._current_binding_type() == "table"
        self.field_group.setVisible(not is_table)
        self.table_group.setVisible(is_table)
        self.pick_node_btn.setVisible(not is_table)
        self.pick_table_btn_side.setVisible(is_table)
        self.add_confirm_btn.setVisible(self.dir_import.isChecked())
        self._sync_pick_buttons_enabled()

    def _on_html_pick(self, raw: dict) -> None:
        if self._picking_confirm_step:
            self._handle_confirm_step_pick(raw)
            return
        if self._picker_bridge is not None and self._picker_bridge.target.pick_role == "confirm":
            return
        if not self.selected_cell():
            QMessageBox.warning(self, "未选择单元格", "请先在左侧选择一个 Excel 单元格")
            return
        payload = normalize_pick_payload(raw)
        page = self._resolve_page_from_pick(payload)
        if not page:
            if not str(payload.get("page_url") or "").strip():
                QMessageBox.warning(self, "缺少页面", "点选未返回页面 URL，请确认油猴脚本已更新并在业务站操作")
            return
        if payload["type"] == "table_anchor":
            self.type_table.setChecked(True)
            self.table_selector.setText(payload["table_selector"])
            self.anchor_label.setText(
                _format_table_anchor_label(
                    int(payload["anchor_row"]),
                    int(payload["anchor_col"]),
                    str(payload.get("tab_panel_label") or payload.get("tab_panel_id") or ""),
                )
            )
            self._pending_table_anchor = payload
            self._save_binding_from_form(auto=True, table_anchor=payload)
            if self._picker_bridge:
                self._picker_bridge.stop_picking()
            return
        kind = payload.get("kind") or self._pick_direction
        if kind == "import":
            self.dir_import.setChecked(True)
        else:
            self.dir_export.setChecked(True)
        self.type_field.setChecked(True)
        self.web_selector.setText(payload["selector"])
        self._pending_table_anchor = None
        self._save_binding_from_form(
            auto=True,
            pick_kind=kind,
            table_anchor=None,
            field_tag=str(payload.get("tag") or ""),
            field_type=str(payload.get("field_type") or ""),
        )
        if self._picker_bridge:
            self._picker_bridge.stop_picking()

    def _save_binding_from_form(
        self,
        *,
        auto: bool = False,
        pick_kind: str | None = None,
        table_anchor: dict | None = "USE_PENDING",
        field_tag: str = "",
        field_type: str = "",
    ) -> None:
        selected = self.selected_cell()
        if not selected:
            if not auto:
                QMessageBox.warning(self, "未选择单元格", "请先选择一个 Excel 单元格")
            return
        sheet, cell = selected
        page_name = self.page_name_input.text().strip()
        direction = pick_kind or ("import" if self.dir_import.isChecked() else "export")
        if self._current_binding_type() == "table":
            web = self.table_selector.text().strip()
            if not page_name:
                if not auto:
                    QMessageBox.warning(self, "缺少页面", "请先在浏览器点选以识别页面")
                return
            if not web:
                if not auto:
                    QMessageBox.warning(self, "缺少选择器", "请点选表格起点或在表单中填写表格选择器")
                return
            anchor = None if table_anchor == "USE_PENDING" else table_anchor
            if anchor is None and hasattr(self, "_pending_table_anchor"):
                anchor = getattr(self, "_pending_table_anchor", None)
            self.import_fields = [
                f for f in self.import_fields if not _same_cell(f, sheet, cell)
            ]
            self.export_fields = [
                f for f in self.export_fields if not _same_cell(f, sheet, cell)
            ]
            self.table_exports = _replace_table_export_for_cell(
                self.table_exports,
                TableExportConfig(
                    direction=direction,  # type: ignore[arg-type]
                    page_name=page_name,
                    table_selector=web,
                    anchor_row=int((anchor or {}).get("anchor_row") or 1),
                    anchor_col=int((anchor or {}).get("anchor_col") or 1),
                    excel_sheet=sheet,
                    start_cell=cell,
                    row_count=_safe_int(self.row_count.text()),
                    column_count=_safe_int(self.column_count.text()),
                    table_index=int((anchor or {}).get("table_index") or 0),
                    tab_panel_id=str((anchor or {}).get("tab_panel_id") or ""),
                    label=self._binding_label_for_save(sheet, cell, is_table=True),
                ).normalized(),
            )
            self._pending_table_anchor = None
            self._emit_fields()
            self._apply_marks()
            self._commit_pages()
            self.log.emit(f"已保存{'录入' if direction == 'import' else '导出'}表格绑定：{sheet}!{cell}")
            return
        web = self.web_selector.text().strip()
        if not page_name:
            if not auto:
                QMessageBox.warning(self, "缺少页面", "请先在浏览器点选以识别页面")
            return
        if not web:
            if not auto:
                QMessageBox.warning(self, "缺少选择器", "请填写网页选择器或在浏览器业务页中点选元素")
            return
        resolved_field_type = field_type or infer_field_type(field_tag, direction)
        mapping = preserve_field_id(
            FieldMapping(
                direction="import" if direction == "import" else "export",
                page_name=page_name,
                web=web,
                excel_sheet=sheet,
                excel_cell=cell,
                field_type=resolved_field_type,
                cast=None,
                default=None,
                required=False,
                enabled=True,
                label=self._binding_label_for_save(sheet, cell, is_table=False),
                transform=self._binding_transform_for_save(sheet, cell),
            ),
            self.import_fields if direction == "import" else self.export_fields,
        )
        if direction == "import":
            self.import_fields = _replace_cell_mapping(self.import_fields, mapping)
        else:
            self.export_fields = _replace_cell_mapping(self.export_fields, mapping)
        self.table_exports = [
            t
            for t in self.table_exports
            if not (
                t.excel_sheet == sheet
                and t.start_cell.upper() == cell.upper()
                and t.direction == direction
            )
        ]
        self._emit_fields()
        self._apply_marks()
        self._sync_pick_buttons_enabled()
        self._commit_pages()
        self.log.emit(f"已保存{'录入' if direction == 'import' else '导出'}绑定：{sheet}!{cell}")

    def load_project(
        self,
        excel_path: str,
        pages: list[PageConfig],
        import_fields: list[FieldMapping],
        export_fields: list[FieldMapping],
        table_exports: list[TableExportConfig] | None = None,
    ) -> None:
        self.excel_path = excel_path
        self.pages = pages
        self.import_fields, self.export_fields, self.table_exports = prune_binding_conflicts(
            list(import_fields),
            list(export_fields),
            [t.normalized() for t in (table_exports or [])],
        )
        self._refresh_pages()
        self.reload_workbook()
        self._update_picker_target_label()

    def reload_workbook(self) -> None:
        if not self.excel_path:
            self.path_label.setText("未配置业务 Excel 路径")
            return
        path = Path(self.excel_path)
        if not path.exists():
            self.path_label.setText(f"Excel 不存在：{path}")
            return
        self.wb = load_workbook(path)
        self.path_label.setText(str(path))
        self._rebuild_tabs()
        self.log.emit(f"已读取 Excel：{path}")

    def save_workbook(self) -> None:
        if self.wb is None or not self.excel_path:
            return
        self._sync_current_table_to_workbook()
        self.wb.save(self.excel_path)
        self.log.emit(f"已保存 Excel：{self.excel_path}")

    def add_sheet(self) -> None:
        if self.wb is None:
            self.wb = Workbook()
        name, ok = QInputDialog.getText(self, "新增 Sheet", "Sheet 名称：")
        if not ok or not name.strip():
            return
        name = name.strip()
        if name in self.wb.sheetnames:
            QMessageBox.warning(self, "新增失败", f"Sheet 已存在：{name}")
            return
        self._sync_current_table_to_workbook()
        self.wb.create_sheet(name)
        self._rebuild_tabs(select_sheet=name)
        self.save_workbook()
        self.log.emit(f"已新增 Sheet：{name}")

    def delete_current_sheet(self) -> None:
        if self.wb is None or not self.wb.sheetnames:
            return
        sheet = self.current_sheet()
        if not sheet:
            return
        if len(self.wb.sheetnames) == 1:
            QMessageBox.warning(self, "删除失败", "至少保留一个 Sheet")
            return
        if QMessageBox.question(self, "确认删除", f"删除 Sheet：{sheet}？") != QMessageBox.StandardButton.Yes:
            return
        del self.wb[sheet]
        self.import_fields = [f for f in self.import_fields if f.excel_sheet != sheet]
        self.export_fields = [f for f in self.export_fields if f.excel_sheet != sheet]
        self._emit_fields()
        self._rebuild_tabs()
        self.save_workbook()
        self.log.emit(f"已删除 Sheet：{sheet}")

    def current_sheet(self) -> str:
        return self.tabs.tabText(self.tabs.currentIndex()) if self.tabs.currentIndex() >= 0 else ""

    def selected_cell(self) -> tuple[str, str] | None:
        sheet = self.current_sheet()
        table = self.tables.get(sheet)
        if not table:
            return None
        row = table.currentRow()
        col = table.currentColumn()
        if row < 0 or col < 0:
            return None
        return sheet, f"{get_column_letter(col + 1)}{row + 1}"

    def mark_selected(self, direction: str) -> None:
        selected = self.selected_cell()
        if not selected:
            return
        sheet, cell = selected
        page_name = self.page_name_input.text().strip()
        web = self.web_selector.text().strip()
        if not page_name:
            QMessageBox.warning(self, "缺少页面", "请先选择页面")
            return
        if not web:
            QMessageBox.warning(self, "缺少网页选择器", "请填写网页选择器")
            return
        mapping = preserve_field_id(
            FieldMapping(
                direction=direction,  # type: ignore[arg-type]
                page_name=page_name,
                web=web,
                excel_sheet=sheet,
                excel_cell=cell,
                field_type="text",
                cast=None,
                default=None,
                required=False,
                enabled=True,
            ),
            self.import_fields if direction == "import" else self.export_fields,
        )
        if direction == "import":
            self.import_fields = _replace_cell_mapping(self.import_fields, mapping)
        else:
            self.export_fields = _replace_cell_mapping(self.export_fields, mapping)
        self._emit_fields()
        self._apply_marks()
        self.log.emit(f"已标记 {sheet}!{cell} 为{'录入' if direction == 'import' else '导出'}")

    def clear_selected_mapping(self) -> None:
        selected = self.selected_cell()
        if not selected:
            return
        sheet, cell = selected
        self.import_fields = [f for f in self.import_fields if not _same_cell(f, sheet, cell)]
        self.export_fields = [f for f in self.export_fields if not _same_cell(f, sheet, cell)]
        self.table_exports = [
            t
            for t in self.table_exports
            if not (t.excel_sheet == sheet and t.start_cell.upper() == cell.upper())
        ]
        self._emit_fields()
        self._apply_marks()
        self._show_selected_mapping()
        self.log.emit(f"已清除标记：{sheet}!{cell}")

    def bind_candidate(
        self,
        candidate_kind: str,
        page_name: str,
        selector: str,
        field_type: str,
        *,
        cast: str | None = "str",
    ) -> bool:
        selected = self.selected_cell()
        if not selected:
            QMessageBox.warning(self, "未选择单元格", "请先在左侧 Excel 中选择一个单元格")
            return False
        sheet, cell = selected
        if candidate_kind == "table":
            self.table_exports = _replace_table_export_for_cell(
                self.table_exports,
                TableExportConfig(
                    direction="export",
                    page_name=page_name,
                    table_selector=selector,
                    anchor_row=1,
                    anchor_col=1,
                    excel_sheet=sheet,
                    start_cell=cell,
                ),
            )
            self._emit_fields()
            self._apply_marks()
            self.log.emit(f"已关联表格 {selector} -> {sheet}!{cell}")
            return True
        mapping = preserve_field_id(
            FieldMapping(
                direction=candidate_kind,  # type: ignore[arg-type]
                page_name=page_name,
                web=selector,
                excel_sheet=sheet,
                excel_cell=cell,
                field_type=field_type,
                cast=cast,
                enabled=True,
            ),
            self.import_fields if candidate_kind == "import" else self.export_fields,
        )
        if candidate_kind == "import":
            self.import_fields = _replace_cell_mapping(self.import_fields, mapping)
        else:
            self.export_fields = _replace_cell_mapping(self.export_fields, mapping)
        self._emit_fields()
        self._apply_marks()
        self._show_selected_mapping()
        label = "录入" if candidate_kind == "import" else "导出"
        self.log.emit(f"已关联{label} {selector} -> {sheet}!{cell}")
        return True

    def project_fields(self) -> tuple[list[FieldMapping], list[FieldMapping], list[TableExportConfig]]:
        return self.import_fields, self.export_fields, self.table_exports

    def update_project_fields(
        self,
        import_fields: list[FieldMapping],
        export_fields: list[FieldMapping],
        table_exports: list[TableExportConfig] | None = None,
    ) -> None:
        self.import_fields = list(import_fields)
        self.export_fields = list(export_fields)
        if table_exports is not None:
            self.table_exports = list(table_exports)
        self._apply_marks()

    def update_pages(self, pages: list[PageConfig]) -> None:
        self.pages = pages
        self._refresh_pages()
        self._update_picker_target_label()

    def _rebuild_tabs(self, select_sheet: str | None = None) -> None:
        self.tabs.clear()
        self.tables.clear()
        if self.wb is None:
            return
        for ws in self.wb.worksheets:
            table = self._table_from_sheet(ws)
            self.tables[ws.title] = table
            self.tabs.addTab(table, ws.title)
        if select_sheet and select_sheet in self.tables:
            self.tabs.setCurrentIndex(list(self.tables).index(select_sheet))
        self._apply_marks()

    def _table_from_sheet(self, ws) -> QTableWidget:
        rows = max(ws.max_row, 20)
        cols = max(ws.max_column, 10)
        table = QTableWidget(rows, cols)
        table.setAlternatingRowColors(True)
        table.setHorizontalHeaderLabels([get_column_letter(i + 1) for i in range(cols)])
        table.setVerticalHeaderLabels([str(i + 1) for i in range(rows)])
        table.currentCellChanged.connect(lambda *_args: self._show_selected_mapping())
        table.itemChanged.connect(lambda _item: None if self._loading_table else None)
        self._loading_table = True
        try:
            for row in range(rows):
                for col in range(cols):
                    value = ws.cell(row=row + 1, column=col + 1).value
                    item = QTableWidgetItem("" if value is None else str(value))
                    item.setData(Qt.ItemDataRole.UserRole, ws.cell(row=row + 1, column=col + 1).coordinate)
                    table.setItem(row, col, item)
        finally:
            self._loading_table = False
        return table

    def _sync_current_table_to_workbook(self) -> None:
        if self.wb is None:
            return
        for sheet, table in self.tables.items():
            ws = self.wb[sheet]
            for row in range(table.rowCount()):
                for col in range(table.columnCount()):
                    item = table.item(row, col)
                    value = "" if item is None else item.text()
                    ws.cell(row=row + 1, column=col + 1).value = value if value != "" else None

    def _apply_marks(self) -> None:
        for sheet, table in self.tables.items():
            for row in range(table.rowCount()):
                for col in range(table.columnCount()):
                    item = table.item(row, col)
                    if item:
                        item.setBackground(QColor("white"))

        import_cells = {(f.excel_sheet, f.excel_cell) for f in self.import_fields if f.enabled}
        export_cells = {(f.excel_sheet, f.excel_cell) for f in self.export_fields if f.enabled}
        table_cells = {(t.excel_sheet, t.start_cell) for t in self.table_exports if t.enabled}
        for sheet, cell in import_cells | export_cells | table_cells:
            table = self.tables.get(sheet)
            if table is None:
                continue
            row, col = _cell_to_row_col(cell)
            _ensure_table_size(table, row + 1, col + 1)
            item = table.item(row, col)
            if item is None:
                item = QTableWidgetItem("")
                table.setItem(row, col, item)
            if (sheet, cell) in import_cells and (sheet, cell) in export_cells:
                item.setBackground(QColor("#fff3bf"))
            elif (sheet, cell) in import_cells:
                item.setBackground(QColor("#d8e8ff"))
            elif (sheet, cell) in export_cells:
                item.setBackground(QColor("#d9f7df"))
            elif (sheet, cell) in table_cells:
                item.setBackground(QColor("#ffe8cc"))

    def _show_selected_mapping(self) -> None:
        selected = self.selected_cell()
        if not selected:
            self._update_picker_target_label()
            return
        sheet, cell = selected
        table = _find_table_export(self.table_exports, sheet, cell)
        mapping = _find_cell_mapping(self.import_fields, sheet, cell) or _find_cell_mapping(
            self.export_fields, sheet, cell
        )
        if table:
            self._direction_group.blockSignals(True)
            self._binding_type_group.blockSignals(True)
            try:
                if table.direction == "import":
                    self.dir_import.setChecked(True)
                else:
                    self.dir_export.setChecked(True)
                self.type_table.setChecked(True)
            finally:
                self._direction_group.blockSignals(False)
                self._binding_type_group.blockSignals(False)
            self._apply_binding_type_ui()
            self._set_page_name_text(table.page_name)
            self.table_selector.setText(table.table_selector)
            self.anchor_label.setText(
                _format_table_anchor_label(table.anchor_row, table.anchor_col, table.tab_panel_id)
            )
            self.row_count.setText(str(table.row_count or ""))
            self.column_count.setText(str(table.column_count or ""))
            self.binding_label.setText(table.label if table.direction == "import" else "")
            self.binding_transform.clear()
            self._sync_binding_label_visibility()
            self._update_page_url_label()
            self._update_picker_target_label()
            self._clamp_side_panel_width()
            return
        if mapping:
            self._direction_group.blockSignals(True)
            self._binding_type_group.blockSignals(True)
            try:
                if mapping.direction == "import":
                    self.dir_import.setChecked(True)
                else:
                    self.dir_export.setChecked(True)
                self.type_field.setChecked(True)
            finally:
                self._direction_group.blockSignals(False)
                self._binding_type_group.blockSignals(False)
            self._apply_binding_type_ui()
            self._set_page_name_text(mapping.page_name)
            self.web_selector.setText(mapping.web)
            self.binding_label.setText(mapping.label if mapping.direction == "import" else "")
            self.binding_transform.setText(mapping.transform if mapping.direction == "import" else "")
            self._sync_binding_label_visibility()
            self._update_page_url_label()
            self._update_picker_target_label()
            self._clamp_side_panel_width()
            return
        self.type_field.setChecked(True)
        self._apply_binding_type_ui()
        self.web_selector.clear()
        self.table_selector.clear()
        self.anchor_label.setText("-")
        self.binding_label.clear()
        self.binding_transform.clear()
        self._sync_binding_label_visibility()
        self._update_page_url_label()
        self._update_picker_target_label()

    def _set_page_name_text(self, name: str) -> None:
        text = name.strip()
        self.page_name_input.blockSignals(True)
        self.page_name_input.setText(text)
        self.page_name_input.blockSignals(False)
        self._committed_page_name = text

    def _refresh_pages(self) -> None:
        current = self.page_name_input.text().strip()
        if current and any(page.name == current for page in self.pages):
            self._committed_page_name = current

    def _on_page_name_text_changed(self, _text: str) -> None:
        self._update_page_url_label()
        self._update_picker_target_label()

    def _commit_page_name_change(self) -> None:
        new_name = self.page_name_input.text().strip()
        old_name = self._committed_page_name.strip()
        if not new_name:
            if old_name:
                self._set_page_name_text(old_name)
            return
        if old_name == new_name:
            return
        if any(page.name == new_name for page in self.pages if page.name != old_name):
            QMessageBox.warning(self, "页面名称冲突", f"页面名称已存在：{new_name}")
            self._set_page_name_text(old_name)
            return
        if old_name:
            self.page_renamed.emit(old_name, new_name)
        self._committed_page_name = new_name
        self._update_page_url_label()
        self._update_picker_target_label()

    def _emit_fields(self) -> None:
        self.import_fields, self.export_fields, self.table_exports = prune_binding_conflicts(
            self.import_fields,
            self.export_fields,
            self.table_exports,
        )
        self.fields_changed.emit(self.import_fields, self.export_fields, self.table_exports)


def _fit_side_panel_widget(widget: QWidget) -> None:
    widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    widget.setMinimumWidth(0)


def _format_table_anchor_label(row: int, col: int, tab_panel: str) -> str:
    base = f"第{row}行第{col}列起 → 右下至表末"
    if tab_panel:
        return f"{base} · Tab {tab_panel}"
    return base


def _binding_section(title: str) -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("BindingCard")
    _fit_side_panel_widget(frame)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(14, 12, 14, 12)
    layout.setSpacing(10)
    if title:
        heading = QLabel(title)
        heading.setProperty("role", "card-title")
        layout.addWidget(heading)
    return frame, layout


def _replace_table_export_for_cell(exports: list[TableExportConfig], mapping: TableExportConfig) -> list[TableExportConfig]:
    result = [
        item
        for item in exports
        if not (
            item.excel_sheet == mapping.excel_sheet
            and item.start_cell.upper() == mapping.start_cell.upper()
            and item.direction == mapping.direction
        )
    ]
    result.append(mapping)
    return result


def _replace_table_export(exports: list[TableExportConfig], mapping: TableExportConfig) -> list[TableExportConfig]:
    result = [
        item
        for item in exports
        if not (item.page_name == mapping.page_name and item.table_selector == mapping.table_selector)
    ]
    result.append(mapping)
    return result


def _find_table_export(exports: list[TableExportConfig], sheet: str, cell: str) -> TableExportConfig | None:
    for item in exports:
        if item.excel_sheet == sheet and item.start_cell.upper() == cell.upper():
            return item
    return None


def _same_cell(field: FieldMapping, sheet: str, cell: str) -> bool:
    return field.excel_sheet == sheet and field.excel_cell.upper() == cell.upper()


def _replace_cell_mapping(fields: list[FieldMapping], mapping: FieldMapping) -> list[FieldMapping]:
    result = [f for f in fields if not _same_cell(f, mapping.excel_sheet, mapping.excel_cell)]
    result.append(mapping)
    return result


def _find_cell_mapping(fields: list[FieldMapping], sheet: str, cell: str) -> FieldMapping | None:
    for field in fields:
        if _same_cell(field, sheet, cell):
            return field
    return None


def _cell_to_row_col(cell: str) -> tuple[int, int]:
    col_letters = ""
    row_digits = ""
    for char in cell.upper():
        if char.isalpha():
            col_letters += char
        elif char.isdigit():
            row_digits += char
    col = 0
    for char in col_letters:
        col = col * 26 + (ord(char) - ord("A") + 1)
    row = int(row_digits or "1")
    return row - 1, col - 1


def _ensure_table_size(table: QTableWidget, rows: int, cols: int) -> None:
    if table.rowCount() < rows:
        old_count = table.rowCount()
        table.setRowCount(rows)
        for row in range(old_count, rows):
            table.setVerticalHeaderItem(row, QTableWidgetItem(str(row + 1)))
    if table.columnCount() < cols:
        old_count = table.columnCount()
        table.setColumnCount(cols)
        for col in range(old_count, cols):
            table.setHorizontalHeaderItem(col, QTableWidgetItem(get_column_letter(col + 1)))


def _safe_int(value: str, default: int = 0) -> int:
    try:
        return int((value or "").strip())
    except ValueError:
        return default
