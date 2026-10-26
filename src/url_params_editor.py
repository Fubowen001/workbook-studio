from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .table_layout import apply_table_column_layout, set_item_tooltip_from_text, style_combo_for_cell

SCOPE_GLOBAL = "全局"
SCOPE_PAGE = "页面"


class UrlParamsTable(QWidget):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._loading = False
        self._row_order: list[str] = []
        self._page_scoped: set[str] = set()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        hint = QLabel(
            "统一默认值：标记为「全局」的参数所有页面共用；"
            "标记为「页面」的参数（如 part）随各页面 URL 独立保存，换页不会覆盖全局值。"
        )
        hint.setWordWrap(True)
        hint.setProperty("role", "muted")
        root.addWidget(hint)

        self.table = QTableWidget(0, 4)
        self.table.setObjectName("UrlParamsTable")
        self.table.setHorizontalHeaderLabels(["参数名", "默认值", "作用域", "说明"])
        apply_table_column_layout(
            self.table,
            [
                QHeaderView.ResizeMode.ResizeToContents,
                QHeaderView.ResizeMode.Stretch,
                QHeaderView.ResizeMode.Fixed,
                QHeaderView.ResizeMode.Interactive,
            ],
            widths={2: 96, 3: 128},
        )
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(
            QTableWidget.EditTrigger.DoubleClicked
            | QTableWidget.EditTrigger.SelectedClicked
            | QTableWidget.EditTrigger.EditKeyPressed
        )
        self.table.setMinimumHeight(160)
        self.table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.table.verticalHeader().setDefaultSectionSize(34)
        root.addWidget(self.table)

        buttons = QHBoxLayout()
        add_btn = QPushButton("新增参数")
        del_btn = QPushButton("删除选中")
        add_btn.setProperty("variant", "secondary")
        del_btn.setProperty("variant", "secondary")
        add_btn.clicked.connect(self.add_empty_row)
        del_btn.clicked.connect(self.delete_selected_rows)
        buttons.addWidget(add_btn)
        buttons.addWidget(del_btn)
        buttons.addStretch()
        root.addLayout(buttons)

        self.table.itemChanged.connect(self._on_table_item_changed)
        self.table.model().rowsInserted.connect(lambda *_args: self.changed.emit())
        self.table.model().rowsRemoved.connect(lambda *_args: self.changed.emit())

    def add_empty_row(self) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(""))
        self.table.setItem(row, 1, QTableWidgetItem(""))
        self.table.setItem(row, 3, QTableWidgetItem(""))
        self._set_scope_widget(row, SCOPE_GLOBAL)
        self.table.editItem(self.table.item(row, 0))
        self.changed.emit()

    def delete_selected_rows(self) -> None:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            key_item = self.table.item(row, 0)
            if key_item is not None:
                key = key_item.text().strip()
                if key in self._row_order:
                    self._row_order.remove(key)
                self._page_scoped.discard(key.lower())
            self.table.removeRow(row)
        if rows:
            self.changed.emit()

    def load_variables(
        self,
        variables: dict[str, str],
        *,
        key_order: list[str] | None = None,
        descriptions: dict[str, str] | None = None,
        page_scoped: set[str] | list[str] | tuple[str, ...] | None = None,
    ) -> None:
        self._loading = True
        self.table.blockSignals(True)
        try:
            self.table.setRowCount(0)
            descriptions = descriptions or {}
            self._page_scoped = {str(key).strip().lower() for key in (page_scoped or []) if str(key).strip()}
            if key_order:
                ordered = list(key_order)
                for key in sorted(variables):
                    if key not in ordered:
                        ordered.append(key)
                for key in sorted(self._page_scoped):
                    if key not in ordered:
                        ordered.append(key)
                self._row_order = ordered
            else:
                self._row_order = sorted(set(variables) | self._page_scoped)
            for key in self._row_order:
                scoped = key.lower() in self._page_scoped
                self._append_row(
                    key,
                    "" if scoped else variables.get(key, ""),
                    descriptions.get(key, ""),
                    page_scoped=scoped,
                )
        finally:
            self.table.blockSignals(False)
            self._loading = False

    def set_variables(self, variables: dict[str, str], *, merge: bool = True) -> None:
        current = self.variables()
        if merge:
            current.update(variables)
        else:
            current = dict(variables)
        self.load_variables(current, key_order=self._row_order or None, page_scoped=self.page_scoped_keys())

    def variables(self) -> dict[str, str]:
        result: dict[str, str] = {}
        for row in range(self.table.rowCount()):
            key_item = self.table.item(row, 0)
            value_item = self.table.item(row, 1)
            key = "" if key_item is None else key_item.text().strip()
            if not key:
                continue
            if self._row_scope(row) == SCOPE_PAGE:
                continue
            value = "" if value_item is None else value_item.text().strip()
            result[key] = value
        return result

    def page_scoped_keys(self) -> list[str]:
        keys: list[str] = []
        for row in range(self.table.rowCount()):
            key_item = self.table.item(row, 0)
            key = "" if key_item is None else key_item.text().strip()
            if not key:
                continue
            if self._row_scope(row) == SCOPE_PAGE:
                keys.append(key)
        return keys

    def _append_row(
        self,
        key: str,
        value: str,
        description: str = "",
        *,
        page_scoped: bool = False,
    ) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(key))
        value_item = QTableWidgetItem(value)
        set_item_tooltip_from_text(value_item)
        self.table.setItem(row, 1, value_item)
        self.table.setItem(row, 3, QTableWidgetItem(description))
        self._set_scope_widget(row, SCOPE_PAGE if page_scoped else SCOPE_GLOBAL)
        self._apply_row_scope(row)

    def _set_scope_widget(self, row: int, scope: str) -> None:
        combo = QComboBox()
        combo.addItems([SCOPE_GLOBAL, SCOPE_PAGE])
        combo.setCurrentText(scope if scope in (SCOPE_GLOBAL, SCOPE_PAGE) else SCOPE_GLOBAL)
        style_combo_for_cell(combo, min_width=84)
        combo.currentTextChanged.connect(lambda _text, r=row: self._on_scope_changed(r))
        self.table.setCellWidget(row, 2, combo)

    def _row_scope(self, row: int) -> str:
        widget = self.table.cellWidget(row, 2)
        if isinstance(widget, QComboBox):
            return widget.currentText().strip() or SCOPE_GLOBAL
        return SCOPE_GLOBAL

    def _apply_row_scope(self, row: int) -> None:
        scoped = self._row_scope(row) == SCOPE_PAGE
        value_item = self.table.item(row, 1)
        if value_item is None:
            return
        if scoped:
            value_item.setText("")
            value_item.setFlags(value_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            value_item.setToolTip("页面级参数保存在各页面 URL 中，无全局默认值")
            value_item.setForeground(Qt.GlobalColor.gray)
        else:
            value_item.setFlags(value_item.flags() | Qt.ItemFlag.ItemIsEditable)
            value_item.setToolTip("")
            value_item.setForeground(Qt.GlobalColor.black)

    def _on_scope_changed(self, row: int) -> None:
        key_item = self.table.item(row, 0)
        key = "" if key_item is None else key_item.text().strip()
        if key:
            if self._row_scope(row) == SCOPE_PAGE:
                self._page_scoped.add(key.lower())
            else:
                self._page_scoped.discard(key.lower())
        self._apply_row_scope(row)
        if not self._loading:
            self.changed.emit()

    def _on_table_item_changed(self, item: QTableWidgetItem) -> None:
        if self._loading:
            return
        if item.column() == 0:
            row = item.row()
            old_key = ""
            if row < len(self._row_order):
                old_key = self._row_order[row]
            new_key = item.text().strip()
            if old_key and old_key.lower() in self._page_scoped:
                self._page_scoped.discard(old_key.lower())
            if new_key and self._row_scope(row) == SCOPE_PAGE:
                self._page_scoped.add(new_key.lower())
            if row < len(self._row_order):
                self._row_order[row] = new_key
            elif new_key:
                self._row_order.append(new_key)
        self.changed.emit()
