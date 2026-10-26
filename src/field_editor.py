from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .config_model import FieldMapping, PageConfig, TableExportConfig, preserve_field_metadata
from .table_layout import apply_table_column_layout, set_item_tooltip_from_text, style_combo_for_cell
from .url_params import template_placeholders


class EditableTable(QWidget):
    headers: list[str] = []
    changed = Signal()

    def __init__(self, *, show_toolbar: bool = True) -> None:
        super().__init__()
        self._show_toolbar = show_toolbar
        self.table = QTableWidget(0, len(self.headers))
        self.table.setHorizontalHeaderLabels(self.headers)
        self._configure_table_columns()
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        if not show_toolbar:
            self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)

        layout = QVBoxLayout(self)
        layout.addWidget(self.table)
        if not show_toolbar:
            return

        add_btn = QPushButton("新增")
        del_btn = QPushButton("删除")
        up_btn = QPushButton("上移")
        down_btn = QPushButton("下移")
        add_btn.clicked.connect(self.add_empty_row)
        del_btn.clicked.connect(self.delete_selected_rows)
        up_btn.clicked.connect(lambda: self.move_selected(-1))
        down_btn.clicked.connect(lambda: self.move_selected(1))

        buttons = QHBoxLayout()
        buttons.addWidget(add_btn)
        buttons.addWidget(del_btn)
        buttons.addWidget(up_btn)
        buttons.addWidget(down_btn)
        buttons.addStretch()
        layout.addLayout(buttons)

    def add_empty_row(self) -> None:
        self.table.insertRow(self.table.rowCount())
        self.changed.emit()

    def delete_selected_rows(self) -> None:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)
        if rows:
            self.changed.emit()

    def move_selected(self, delta: int) -> None:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()})
        if len(rows) != 1:
            return
        row = rows[0]
        target = row + delta
        if target < 0 or target >= self.table.rowCount():
            return
        values = [self._text(row, col) for col in range(self.table.columnCount())]
        widgets = [self._widget_value(row, col) for col in range(self.table.columnCount())]
        target_values = [self._text(target, col) for col in range(self.table.columnCount())]
        target_widgets = [self._widget_value(target, col) for col in range(self.table.columnCount())]
        self._set_row_values(row, target_values, target_widgets)
        self._set_row_values(target, values, widgets)
        self.table.selectRow(target)
        self.changed.emit()

    def _configure_table_columns(self) -> None:
        apply_table_column_layout(
            self.table,
            [QHeaderView.ResizeMode.Stretch] * len(self.headers),
        )

    def _set_item(self, row: int, col: int, value: object) -> None:
        item = QTableWidgetItem("" if value is None else str(value))
        set_item_tooltip_from_text(item)
        self.table.setItem(row, col, item)

    def _text(self, row: int, col: int) -> str:
        item = self.table.item(row, col)
        return "" if item is None else item.text().strip()

    def _set_combo(self, row: int, col: int, values: list[str], current: str) -> None:
        combo = QComboBox()
        combo.addItems(values)
        if current:
            index = combo.findText(current)
            if index < 0:
                combo.addItem(current)
                index = combo.findText(current)
            combo.setCurrentIndex(index)
        combo.currentTextChanged.connect(lambda _text: self.changed.emit())
        style_combo_for_cell(combo)
        self.table.setCellWidget(row, col, combo)

    def _set_check(self, row: int, col: int, checked: bool) -> None:
        check = QCheckBox()
        check.setChecked(checked)
        check.setStyleSheet("margin-left: 10px;")
        check.stateChanged.connect(lambda _state: self.changed.emit())
        self.table.setCellWidget(row, col, check)

    def _widget_value(self, row: int, col: int) -> object:
        widget = self.table.cellWidget(row, col)
        if isinstance(widget, QComboBox):
            return widget.currentText()
        if isinstance(widget, QCheckBox):
            return widget.isChecked()
        return self._text(row, col)

    def _set_row_values(self, row: int, values: list[str], widgets: list[object]) -> None:
        for col, value in enumerate(widgets):
            widget = self.table.cellWidget(row, col)
            if isinstance(widget, QComboBox):
                widget.setCurrentText(str(value))
            elif isinstance(widget, QCheckBox):
                widget.setChecked(bool(value))
            else:
                self._set_item(row, col, values[col])


class PageTable(EditableTable):
    page_selected = Signal(object)

    BASIC_HEADERS = [
        "启用",
        "顺序",
        "页面名称",
        "页面ID",
        "URL 模板",
        "确认页",
    ]
    ADVANCED_HEADERS = [
        "part",
        "提交按钮",
        "提交模式",
        "提交选择器",
        "等待模式",
        "等待选择器",
        "成功模式",
        "成功选择器/文本",
        "跳过前序校验",
    ]

    def __init__(self) -> None:
        self._show_advanced = False
        self._all_pages: dict[str, PageConfig] = {}
        self._managed_names: set[str] = set()
        self._delete_blocker: Callable[[str], list[str]] | None = None
        super().__init__()
        toggle_row = QHBoxLayout()
        self.advanced_toggle = QCheckBox("显示高级选项")
        self.advanced_toggle.toggled.connect(self._toggle_advanced)
        toggle_row.addWidget(self.advanced_toggle)
        toggle_row.addStretch()
        self.layout().insertLayout(1, toggle_row)
        self.table.itemSelectionChanged.connect(self._emit_page_selected)
        self._configure_page_table_columns()

    def _configure_page_table_columns(self) -> None:
        if self._show_advanced:
            modes = (
                [QHeaderView.ResizeMode.Fixed] * 2
                + [QHeaderView.ResizeMode.Interactive] * 2
                + [QHeaderView.ResizeMode.Stretch]
                + [QHeaderView.ResizeMode.Fixed]
                + [QHeaderView.ResizeMode.Interactive] * 3
                + [QHeaderView.ResizeMode.Fixed] * 3
                + [QHeaderView.ResizeMode.Interactive]
                + [QHeaderView.ResizeMode.Fixed]
            )
            widths = {
                0: 52,
                1: 56,
                2: 120,
                3: 96,
                5: 64,
                9: 108,
                11: 108,
                13: 108,
                15: 64,
            }
        else:
            modes = [
                QHeaderView.ResizeMode.Fixed,
                QHeaderView.ResizeMode.Fixed,
                QHeaderView.ResizeMode.Interactive,
                QHeaderView.ResizeMode.Interactive,
                QHeaderView.ResizeMode.Stretch,
                QHeaderView.ResizeMode.Fixed,
            ]
            widths = {0: 52, 1: 56, 2: 132, 3: 96, 5: 64}
        apply_table_column_layout(self.table, modes, widths=widths)

    def set_delete_blocker(self, blocker: Callable[[str], list[str]] | None) -> None:
        self._delete_blocker = blocker

    def update_page_metadata(self, page: PageConfig) -> None:
        self._all_pages[page.name] = page

    def _emit_page_selected(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            self.page_selected.emit(None)
            return
        name = self._text(row, 2).strip()
        if not name:
            self.page_selected.emit(None)
            return
        for page in self.pages():
            if page.name == name:
                self.page_selected.emit(page)
                return
        self.page_selected.emit(self._all_pages.get(name))

    def _with_stored_metadata(self, page: PageConfig) -> PageConfig:
        previous = self._all_pages.get(page.name)
        if not previous:
            return page
        return PageConfig(
            enabled=page.enabled,
            order=page.order,
            name=page.name,
            page_key=page.page_key or previous.page_key,
            url=page.url,
            url_template=page.url_template or previous.url_template,
            confirm_only=page.confirm_only,
            part=page.part or previous.part,
            submit=page.submit or previous.submit,
            submit_mode=page.submit_mode or previous.submit_mode,
            submit_selector=page.submit_selector or previous.submit_selector,
            wait_mode=page.wait_mode or previous.wait_mode,
            wait_selector=page.wait_selector or previous.wait_selector,
            success_mode=page.success_mode or previous.success_mode,
            success_selector=page.success_selector or previous.success_selector,
            skip_precheck=page.skip_precheck,
            url_variables=dict(previous.url_variables),
            use_custom_variables=previous.use_custom_variables,
        )

    @property
    def headers(self) -> list[str]:
        if self._show_advanced:
            return self.BASIC_HEADERS + self.ADVANCED_HEADERS
        return list(self.BASIC_HEADERS)

    def _toggle_advanced(self, checked: bool) -> None:
        self._show_advanced = checked
        merged = self.pages()
        self._all_pages = {page.name: page for page in merged}
        self.table.setColumnCount(len(self.headers))
        self.table.setHorizontalHeaderLabels(self.headers)
        self._configure_page_table_columns()
        self.load_pages(list(self._all_pages.values()), managed_names=self._managed_names or None)

    def load_pages(self, pages: list[PageConfig], *, managed_names: set[str] | None = None) -> None:
        self._all_pages = {page.name: page for page in pages}
        self._managed_names = managed_names or {page.name for page in pages}
        shown = [page for page in pages if page.name in self._managed_names]
        self.table.setColumnCount(len(self.headers))
        self.table.setHorizontalHeaderLabels(self.headers)
        self._configure_page_table_columns()
        self.table.setRowCount(0)
        for page in sorted(shown, key=lambda item: item.order):
            self.add_page(page)

    def delete_selected_rows(self) -> None:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()}, reverse=True)
        if not rows:
            return
        names = [self._text(row, 2).strip() for row in rows if self._text(row, 2).strip()]
        if self._delete_blocker:
            blocked_sections: list[str] = []
            for name in names:
                reasons = self._delete_blocker(name)
                if reasons:
                    detail = "\n".join(f"  · {reason}" for reason in reasons)
                    blocked_sections.append(f"「{name}」\n{detail}")
            if blocked_sections:
                QMessageBox.warning(
                    self,
                    "无法删除",
                    "以下页面仍有步骤，请先在录入/导出配置中删除步骤后重试：\n\n"
                    + "\n\n".join(blocked_sections),
                )
                return
        for name in names:
            self._all_pages.pop(name, None)
            self._managed_names.discard(name)
        super().delete_selected_rows()

    def add_empty_row(self) -> None:
        self.add_page(
            PageConfig(
                name="新页面",
                order=self.table.rowCount(),
                submit_mode="none",
                wait_mode="networkidle",
                success_mode="none",
                skip_precheck=True,
            )
        )

    def add_page(self, page: PageConfig) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self._set_check(row, 0, page.enabled)
        self._set_item(row, 1, page.order)
        self._set_item(row, 2, page.name)
        self._set_item(row, 3, page.page_key)
        self._set_item(row, 4, page.url_template or page.url)
        self._set_check(row, 5, page.confirm_only)
        if not self._show_advanced:
            return
        offset = len(self.BASIC_HEADERS)
        self._set_item(row, offset + 0, page.part)
        self._set_item(row, offset + 1, page.submit)
        self._set_combo(row, offset + 2, ["text", "selector", "none"], page.submit_mode)
        self._set_item(row, offset + 3, page.submit_selector)
        self._set_combo(row, offset + 4, ["bizwar_notice", "networkidle", "selector", "none"], page.wait_mode)
        self._set_item(row, offset + 5, page.wait_selector)
        self._set_combo(row, offset + 6, ["bizwar_part", "selector", "text", "none"], page.success_mode)
        self._set_item(row, offset + 7, page.success_selector)
        self._set_check(row, offset + 8, page.skip_precheck)

    def pages(self) -> list[PageConfig]:
        edited: dict[str, PageConfig] = {}
        for row in range(self.table.rowCount()):
            name = self._text(row, 2)
            if not name:
                continue
            page = PageConfig(
                enabled=bool(self._widget_value(row, 0)),
                order=_int(self._text(row, 1), row),
                name=name,
                page_key=self._text(row, 3),
                url="",
                url_template=self._text(row, 4),
                confirm_only=bool(self._widget_value(row, 5)),
            )
            if self._show_advanced:
                offset = len(self.BASIC_HEADERS)
                page = PageConfig(
                    enabled=page.enabled,
                    order=page.order,
                    name=page.name,
                    page_key=page.page_key,
                    url="",
                    url_template=page.url_template,
                    confirm_only=page.confirm_only,
                    part=self._text(row, offset + 0),
                    submit=self._text(row, offset + 1),
                    submit_mode=str(self._widget_value(row, offset + 2) or "none"),
                    submit_selector=self._text(row, offset + 3),
                    wait_mode=str(self._widget_value(row, offset + 4) or "networkidle"),
                    wait_selector=self._text(row, offset + 5),
                    success_mode=str(self._widget_value(row, offset + 6) or "none"),
                    success_selector=self._text(row, offset + 7),
                    skip_precheck=bool(self._widget_value(row, offset + 8)),
                )
            else:
                previous = self._all_pages.get(name)
                if previous:
                    page = PageConfig(
                        enabled=page.enabled,
                        order=page.order,
                        name=page.name,
                        page_key=page.page_key or previous.page_key,
                        url="",
                        url_template=page.url_template or previous.url_template,
                        confirm_only=page.confirm_only,
                        part=previous.part,
                        submit=previous.submit,
                        submit_mode=previous.submit_mode,
                        submit_selector=previous.submit_selector,
                        wait_mode=previous.wait_mode,
                        wait_selector=previous.wait_selector,
                        success_mode=previous.success_mode,
                        success_selector=previous.success_selector,
                        skip_precheck=previous.skip_precheck,
                    )
            edited[name] = self._with_stored_metadata(page)
        merged: list[PageConfig] = []
        seen: set[str] = set()
        for page in sorted(edited.values(), key=lambda item: item.order):
            merged.append(page)
            seen.add(page.name)
        for name, page in self._all_pages.items():
            if name not in seen:
                merged.append(page)
        return sorted(merged, key=lambda item: item.order)


class PageOverridePanel(QWidget):
    changed = Signal()
    unified_changed = Signal(dict)

    def __init__(self) -> None:
        super().__init__()
        self._loading = False
        self._page_name = ""
        self._use_custom = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.enable_check = QCheckBox("使用自定义参数（仅本页覆盖下方统一默认值）")
        self.enable_check.toggled.connect(self._on_mode_toggled)
        layout.addWidget(self.enable_check)

        self.hint = QLabel(
            "显示当前页面 URL 模板中的参数。默认直接编辑项目统一值（点选页面时自动填入）；"
            "仅在本页需要不同参数时再勾选自定义。"
        )
        self.hint.setWordWrap(True)
        self.hint.setProperty("role", "muted")
        layout.addWidget(self.hint)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["参数名", "参数值", "统一默认值"])
        apply_table_column_layout(
            self.table,
            [
                QHeaderView.ResizeMode.ResizeToContents,
                QHeaderView.ResizeMode.Stretch,
                QHeaderView.ResizeMode.Interactive,
            ],
            widths={2: 140},
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setMinimumHeight(120)
        layout.addWidget(self.table)

        self.table.itemChanged.connect(self._on_table_changed)

    def page_name(self) -> str:
        return self._page_name

    def clear(self) -> None:
        self._loading = True
        self._page_name = ""
        self._use_custom = False
        self.enable_check.blockSignals(True)
        self.enable_check.setChecked(False)
        self.enable_check.blockSignals(False)
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        self.table.blockSignals(False)
        self.setEnabled(False)
        self._loading = False

    def load_page(self, page: PageConfig, unified_values: dict[str, str]) -> None:
        self._loading = True
        self.setEnabled(True)
        self._page_name = page.name
        self._use_custom = page.use_custom_variables
        template = page.url_template or page.url
        keys = sorted(template_placeholders(template))
        self.enable_check.blockSignals(True)
        self.enable_check.setChecked(page.use_custom_variables)
        self.enable_check.blockSignals(False)
        self._apply_table_mode(page.use_custom_variables)
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for key in keys:
            row = self.table.rowCount()
            self.table.insertRow(row)
            key_item = QTableWidgetItem(key)
            key_item.setFlags(key_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 0, key_item)
            if page.use_custom_variables:
                value_text = page.url_variables.get(key, "")
            else:
                value_text = unified_values.get(key, "")
            value_item = QTableWidgetItem(value_text)
            set_item_tooltip_from_text(value_item)
            self.table.setItem(row, 1, value_item)
            default_item = QTableWidgetItem(unified_values.get(key, ""))
            set_item_tooltip_from_text(default_item)
            default_item.setFlags(default_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            default_item.setForeground(Qt.GlobalColor.gray)
            self.table.setItem(row, 2, default_item)
        self.table.blockSignals(False)
        self._loading = False

    def _apply_table_mode(self, use_custom: bool) -> None:
        self._use_custom = use_custom
        if use_custom:
            self.table.setHorizontalHeaderLabels(["参数名", "覆盖值", "统一默认值"])
            self.table.setColumnHidden(2, False)
        else:
            self.table.setHorizontalHeaderLabels(["参数名", "参数值", "统一默认值"])
            self.table.setColumnHidden(2, True)

    def unified_values_from_table(self) -> dict[str, str]:
        result: dict[str, str] = {}
        for row in range(self.table.rowCount()):
            key_item = self.table.item(row, 0)
            value_item = self.table.item(row, 1)
            if key_item is None:
                continue
            key = key_item.text().strip()
            if not key:
                continue
            value = "" if value_item is None else value_item.text().strip()
            result[key] = value
        return result

    def override_state(self) -> tuple[bool, dict[str, str]]:
        variables: dict[str, str] = {}
        if not self._use_custom:
            return False, variables
        for row in range(self.table.rowCount()):
            key_item = self.table.item(row, 0)
            value_item = self.table.item(row, 1)
            if key_item is None:
                continue
            key = key_item.text().strip()
            if not key:
                continue
            value = "" if value_item is None else value_item.text().strip()
            if value:
                variables[key] = value
        return self.enable_check.isChecked(), variables

    def _on_mode_toggled(self, checked: bool) -> None:
        if self._loading:
            return
        self._apply_table_mode(checked)
        if checked:
            for row in range(self.table.rowCount()):
                value_item = self.table.item(row, 1)
                if value_item is not None:
                    value_item.setText("")
        else:
            for row in range(self.table.rowCount()):
                default_item = self.table.item(row, 2)
                value_item = self.table.item(row, 1)
                if value_item is not None and default_item is not None:
                    value_item.setText(default_item.text())
        self.changed.emit()

    def _on_table_changed(self, item: QTableWidgetItem) -> None:
        if self._loading:
            return
        if item.column() == 2:
            return
        if self._use_custom:
            self.changed.emit()
        else:
            self.unified_changed.emit(self.unified_values_from_table())


class FieldTable(EditableTable):
    headers = [
        "启用",
        "页面名称",
        "网页选择器",
        "字段类型",
        "Excel Sheet",
        "Excel Cell",
        "数据类型",
        "默认值",
        "必填",
    ]

    def __init__(self, direction: str, *, show_toolbar: bool = True) -> None:
        self.direction = direction
        self._existing_fields: list[FieldMapping] = []
        super().__init__(show_toolbar=show_toolbar)

    def load_fields(self, fields: list[FieldMapping]) -> None:
        self._existing_fields = list(fields)
        self.table.setRowCount(0)
        for field in fields:
            self.add_field(field)

    def add_empty_row(self) -> None:
        self.add_field(
            FieldMapping(
                direction=self.direction,  # type: ignore[arg-type]
                page_name="",
                web="#selector",
                excel_sheet="录入" if self.direction == "import" else "回填",
                excel_cell="B2",
            )
        )

    def add_field(self, field: FieldMapping) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self._set_check(row, 0, field.enabled)
        self._set_item(row, 1, field.page_name)
        page_item = self.table.item(row, 1)
        if page_item is not None:
            page_item.setData(Qt.ItemDataRole.UserRole, field.id or "")
        self._set_item(row, 2, field.web)
        self._set_combo(row, 3, ["input", "text", "xpath_text"], field.field_type)
        self._set_item(row, 4, field.excel_sheet)
        self._set_item(row, 5, field.excel_cell)
        self._set_combo(row, 6, ["float", "int", "str", ""], field.cast or "")
        self._set_item(row, 7, field.default or "")
        self._set_check(row, 8, field.required)

    def fields(self, existing_fields: list[FieldMapping] | None = None) -> list[FieldMapping]:
        lookup = list(existing_fields or self._existing_fields)
        fields: list[FieldMapping] = []
        for row in range(self.table.rowCount()):
            page_name = self._text(row, 1)
            web = self._text(row, 2)
            if not page_name and not web:
                continue
            stored_id = ""
            page_item = self.table.item(row, 1)
            if page_item is not None:
                stored_id = str(page_item.data(Qt.ItemDataRole.UserRole) or "").strip()
            fields.append(
                preserve_field_metadata(
                    FieldMapping(
                        direction=self.direction,  # type: ignore[arg-type]
                        enabled=bool(self._widget_value(row, 0)),
                        page_name=page_name,
                        web=web,
                        field_type=str(self._widget_value(row, 3) or "input"),
                        excel_sheet=self._text(row, 4),
                        excel_cell=self._text(row, 5),
                        cast=str(self._widget_value(row, 6) or "") or None,
                        default=self._text(row, 7) or None,
                        required=bool(self._widget_value(row, 8)),
                        id=stored_id,
                    ),
                    lookup,
                )
            )
        self._existing_fields = list(fields)
        return fields


class TableExportTable(EditableTable):
    headers = [
        "启用",
        "页面名称",
        "表格选择器",
        "锚点行",
        "锚点列",
        "Excel Sheet",
        "起始单元格",
        "行数",
        "列数",
        "名称",
    ]

    def __init__(self, direction: str, *, show_toolbar: bool = False) -> None:
        self.direction = direction
        super().__init__(show_toolbar=show_toolbar)

    def load_tables(self, tables: list[TableExportConfig]) -> None:
        self.table.setRowCount(0)
        for table in tables:
            if table.direction != self.direction:
                continue
            self._add_table(table)

    def _add_table(self, table: TableExportConfig) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self._set_check(row, 0, table.enabled)
        self._set_item(row, 1, table.page_name)
        self._set_item(row, 2, table.table_selector)
        self._set_item(row, 3, table.anchor_row)
        self._set_item(row, 4, table.anchor_col)
        self._set_item(row, 5, table.excel_sheet)
        self._set_item(row, 6, table.start_cell)
        self._set_item(row, 7, table.row_count or "")
        self._set_item(row, 8, table.column_count or "")
        self._set_item(row, 9, table.label)


def _int(value: str, default: int) -> int:
    try:
        return int(value)
    except ValueError:
        return default
