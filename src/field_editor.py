from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .config_model import FieldMapping, PageConfig


class EditableTable(QWidget):
    headers: list[str] = []
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.table = QTableWidget(0, len(self.headers))
        self.table.setHorizontalHeaderLabels(self.headers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)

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

        layout = QVBoxLayout(self)
        layout.addWidget(self.table)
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

    def _set_item(self, row: int, col: int, value: object) -> None:
        self.table.setItem(row, col, QTableWidgetItem("" if value is None else str(value)))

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
    headers = [
        "启用",
        "顺序",
        "页面名称",
        "页面ID",
        "part",
        "完整 URL",
        "提交按钮",
        "提交模式",
        "提交选择器",
        "等待模式",
        "等待选择器",
        "成功模式",
        "成功选择器/文本",
        "确认页",
        "跳过前序校验",
    ]

    def load_pages(self, pages: list[PageConfig]) -> None:
        self.table.setRowCount(0)
        for page in pages:
            self.add_page(page)

    def add_empty_row(self) -> None:
        self.add_page(
            PageConfig(
                name="新页面",
                order=self.table.rowCount(),
                submit_mode="selector",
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
        self._set_item(row, 4, page.part)
        self._set_item(row, 5, page.url)
        self._set_item(row, 6, page.submit)
        self._set_combo(row, 7, ["text", "selector", "none"], page.submit_mode)
        self._set_item(row, 8, page.submit_selector)
        self._set_combo(row, 9, ["bizwar_notice", "networkidle", "selector", "none"], page.wait_mode)
        self._set_item(row, 10, page.wait_selector)
        self._set_combo(row, 11, ["bizwar_part", "selector", "text", "none"], page.success_mode)
        self._set_item(row, 12, page.success_selector)
        self._set_check(row, 13, page.confirm_only)
        self._set_check(row, 14, page.skip_precheck)

    def pages(self) -> list[PageConfig]:
        pages: list[PageConfig] = []
        for row in range(self.table.rowCount()):
            name = self._text(row, 2)
            if not name:
                continue
            pages.append(
                PageConfig(
                    enabled=bool(self._widget_value(row, 0)),
                    order=_int(self._text(row, 1), row),
                    name=name,
                    page_key=self._text(row, 3),
                    part=self._text(row, 4),
                    url=self._text(row, 5),
                    submit=self._text(row, 6),
                    submit_mode=str(self._widget_value(row, 7) or "text"),
                    submit_selector=self._text(row, 8),
                    wait_mode=str(self._widget_value(row, 9) or "bizwar_notice"),
                    wait_selector=self._text(row, 10),
                    success_mode=str(self._widget_value(row, 11) or "bizwar_part"),
                    success_selector=self._text(row, 12),
                    confirm_only=bool(self._widget_value(row, 13)),
                    skip_precheck=bool(self._widget_value(row, 14)),
                )
            )
        return sorted(pages, key=lambda item: item.order)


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

    def __init__(self, direction: str) -> None:
        self.direction = direction
        super().__init__()

    def load_fields(self, fields: list[FieldMapping]) -> None:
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
        self._set_item(row, 2, field.web)
        self._set_combo(row, 3, ["input", "text", "xpath_text"], field.field_type)
        self._set_item(row, 4, field.excel_sheet)
        self._set_item(row, 5, field.excel_cell)
        self._set_combo(row, 6, ["float", "int", "str", ""], field.cast or "")
        self._set_item(row, 7, field.default or "")
        self._set_check(row, 8, field.required)

    def fields(self) -> list[FieldMapping]:
        fields: list[FieldMapping] = []
        for row in range(self.table.rowCount()):
            page_name = self._text(row, 1)
            web = self._text(row, 2)
            if not page_name and not web:
                continue
            fields.append(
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
                )
            )
        return fields


def _int(value: str, default: int) -> int:
    try:
        return int(value)
    except ValueError:
        return default
