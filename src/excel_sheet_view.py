from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .config_model import FieldMapping, PageConfig


class ExcelSheetView(QWidget):
    fields_changed = Signal(list, list)
    log = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.excel_path = ""
        self.wb = None
        self.pages: list[PageConfig] = []
        self.import_fields: list[FieldMapping] = []
        self.export_fields: list[FieldMapping] = []
        self.tables: dict[str, QTableWidget] = {}
        self._loading_table = False

        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        top = QHBoxLayout()
        self.path_label = QLabel("未加载 Excel")
        load_btn = QPushButton("读取 Excel")
        save_btn = QPushButton("保存 Excel")
        add_sheet_btn = QPushButton("新增 Sheet")
        del_sheet_btn = QPushButton("删除当前 Sheet")
        load_btn.clicked.connect(self.reload_workbook)
        save_btn.clicked.connect(self.save_workbook)
        add_sheet_btn.clicked.connect(self.add_sheet)
        del_sheet_btn.clicked.connect(self.delete_current_sheet)
        top.addWidget(self.path_label, 1)
        top.addWidget(load_btn)
        top.addWidget(save_btn)
        top.addWidget(add_sheet_btn)
        top.addWidget(del_sheet_btn)
        root.addLayout(top)

        splitter = QSplitter()
        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(lambda _idx: self._show_selected_mapping())
        splitter.addWidget(self.tabs)

        side = QWidget()
        side.setMinimumWidth(330)
        side_layout = QVBoxLayout(side)
        self.cell_label = QLabel("未选择单元格")
        self.cell_label.setObjectName("SelectedCell")
        side_layout.addWidget(self.cell_label)

        form = QFormLayout()
        self.page_combo = QComboBox()
        self.web_selector = QLineEdit()
        self.field_type = QComboBox()
        self.field_type.addItems(["input", "text", "xpath_text"])
        self.cast_type = QComboBox()
        self.cast_type.addItems(["float", "int", "str", ""])
        self.default_value = QLineEdit()
        self.required = QCheckBox("必填")
        form.addRow("页面", self.page_combo)
        form.addRow("网页选择器", self.web_selector)
        form.addRow("字段类型", self.field_type)
        form.addRow("数据类型", self.cast_type)
        form.addRow("默认值", self.default_value)
        form.addRow("", self.required)
        side_layout.addLayout(form)

        mark_row = QHBoxLayout()
        import_btn = QPushButton("标记为录入")
        export_btn = QPushButton("标记为导出")
        clear_btn = QPushButton("清除标记")
        import_btn.clicked.connect(lambda: self.mark_selected("import"))
        export_btn.clicked.connect(lambda: self.mark_selected("export"))
        clear_btn.clicked.connect(self.clear_selected_mapping)
        mark_row.addWidget(import_btn)
        mark_row.addWidget(export_btn)
        side_layout.addLayout(mark_row)
        side_layout.addWidget(clear_btn)
        side_layout.addStretch()
        side_layout.addWidget(
            QLabel(
                "颜色说明：蓝色=录入，绿色=导出，黄色=同时录入/导出。\n"
                "可以直接修改表格内容，再点击「保存 Excel」。"
            )
        )

        splitter.addWidget(side)
        splitter.setStretchFactor(0, 1)
        root.addWidget(splitter, 1)

    def load_project(
        self,
        excel_path: str,
        pages: list[PageConfig],
        import_fields: list[FieldMapping],
        export_fields: list[FieldMapping],
    ) -> None:
        self.excel_path = excel_path
        self.pages = pages
        self.import_fields = list(import_fields)
        self.export_fields = list(export_fields)
        self._refresh_pages()
        self.reload_workbook()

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
        page_name = self.page_combo.currentText().strip()
        web = self.web_selector.text().strip()
        if not page_name:
            QMessageBox.warning(self, "缺少页面", "请先选择页面")
            return
        if not web:
            QMessageBox.warning(self, "缺少网页选择器", "请填写网页选择器")
            return
        mapping = FieldMapping(
            direction=direction,  # type: ignore[arg-type]
            page_name=page_name,
            web=web,
            excel_sheet=sheet,
            excel_cell=cell,
            field_type=self.field_type.currentText(),
            cast=self.cast_type.currentText() or None,
            default=self.default_value.text().strip() or None,
            required=self.required.isChecked(),
            enabled=True,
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
        self._emit_fields()
        self._apply_marks()
        self._show_selected_mapping()
        self.log.emit(f"已清除标记：{sheet}!{cell}")

    def update_project_fields(self, import_fields: list[FieldMapping], export_fields: list[FieldMapping]) -> None:
        self.import_fields = list(import_fields)
        self.export_fields = list(export_fields)
        self._apply_marks()

    def update_pages(self, pages: list[PageConfig]) -> None:
        self.pages = pages
        self._refresh_pages()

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
        for sheet, cell in import_cells | export_cells:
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
            else:
                item.setBackground(QColor("#d9f7df"))

    def _show_selected_mapping(self) -> None:
        selected = self.selected_cell()
        if not selected:
            self.cell_label.setText("未选择单元格")
            return
        sheet, cell = selected
        self.cell_label.setText(f"当前：{sheet}!{cell}")
        mapping = _find_cell_mapping(self.import_fields, sheet, cell) or _find_cell_mapping(
            self.export_fields, sheet, cell
        )
        if mapping:
            self.page_combo.setCurrentText(mapping.page_name)
            self.web_selector.setText(mapping.web)
            self.field_type.setCurrentText(mapping.field_type)
            self.cast_type.setCurrentText(mapping.cast or "")
            self.default_value.setText(mapping.default or "")
            self.required.setChecked(mapping.required)

    def _refresh_pages(self) -> None:
        current = self.page_combo.currentText() if hasattr(self, "page_combo") else ""
        self.page_combo.clear()
        self.page_combo.addItems([p.name for p in self.pages])
        if current:
            self.page_combo.setCurrentText(current)

    def _emit_fields(self) -> None:
        self.fields_changed.emit(self.import_fields, self.export_fields)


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
