from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from .config_model import PageConfig
from .import_flow import (
    ImportFlowStep,
    flow_steps_for_page,
    remove_export_steps,
    renumber_flow_by_page,
    sync_export_flow_from_bindings,
)


class ExportFlowEditor(QWidget):
    flow_changed = Signal(list)
    pages_changed = Signal(list)
    page_renamed = Signal(str, str)
    cleanup_unused_pages = Signal()
    bindings_updated = Signal(list, list)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._pages: list[PageConfig] = []
        self._flow: list[ImportFlowStep] = []
        self._export_fields = []
        self._table_exports = []
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        hint = QLabel(
            "左侧仅显示有导出步骤的页面；可重命名页面。"
            "中间可多选删除任意步骤；选中页面后点「删除页面步骤」可清空该页全部步骤。"
            "单值/表格步骤删除会同步解除 Excel 绑定。"
        )
        hint.setWordWrap(True)
        hint.setProperty("role", "muted")
        root.addWidget(hint)

        toolbar = QHBoxLayout()
        self.sync_btn = QPushButton("从绑定同步")
        self.sync_btn.setProperty("role", "secondary")
        self.del_page_steps_btn = QPushButton("删除页面步骤")
        self.del_page_steps_btn.setProperty("role", "secondary")
        self.del_steps_btn = QPushButton("删除步骤")
        self.del_steps_btn.setProperty("role", "secondary")
        self.cleanup_btn = QPushButton("清理未使用页面")
        self.cleanup_btn.setProperty("role", "secondary")
        self.sync_btn.clicked.connect(self._sync_from_bindings)
        self.del_page_steps_btn.clicked.connect(self._delete_current_page_steps)
        self.del_steps_btn.clicked.connect(self._delete_selected_steps)
        self.cleanup_btn.clicked.connect(self.cleanup_unused_pages.emit)
        toolbar.addWidget(self.sync_btn)
        toolbar.addWidget(self.cleanup_btn)
        toolbar.addStretch()
        toolbar.addWidget(self.del_page_steps_btn)
        toolbar.addWidget(self.del_steps_btn)
        root.addLayout(toolbar)

        splitter = QSplitter()
        pages_wrap = QWidget()
        pages_layout = QVBoxLayout(pages_wrap)
        pages_layout.setContentsMargins(0, 0, 0, 0)
        pages_layout.addWidget(QLabel("页面顺序"))
        self.pages_list = QListWidget()
        self.pages_list.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self.pages_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.pages_list.currentRowChanged.connect(self._on_page_selected)
        self.pages_list.model().rowsMoved.connect(self._on_pages_reordered)
        pages_layout.addWidget(self.pages_list)
        page_rename_row = QHBoxLayout()
        self.page_name_edit = QLineEdit()
        self.page_name_edit.setPlaceholderText("页面名称")
        self.page_rename_btn = QPushButton("重命名页面")
        self.page_rename_btn.setProperty("role", "secondary")
        self.page_rename_btn.clicked.connect(self._rename_current_page)
        page_rename_row.addWidget(self.page_name_edit, 1)
        page_rename_row.addWidget(self.page_rename_btn)
        pages_layout.addLayout(page_rename_row)
        splitter.addWidget(pages_wrap)

        steps_wrap = QWidget()
        steps_layout = QVBoxLayout(steps_wrap)
        steps_layout.setContentsMargins(0, 0, 0, 0)
        steps_layout.addWidget(QLabel("步骤顺序（Ctrl/Shift 多选）"))
        self.steps_list = QListWidget()
        self.steps_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.steps_list.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self.steps_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.steps_list.currentRowChanged.connect(self._on_step_selected)
        self.steps_list.model().rowsMoved.connect(self._on_steps_reordered)
        steps_layout.addWidget(self.steps_list)
        splitter.addWidget(steps_wrap)

        detail_wrap = QWidget()
        detail_layout = QVBoxLayout(detail_wrap)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.addWidget(QLabel("步骤详情"))
        self.detail_label = QLabel("选择一条步骤后可编辑名称")
        self.detail_label.setWordWrap(True)
        self.detail_label.setProperty("role", "muted")
        detail_layout.addWidget(self.detail_label)
        detail_layout.addWidget(QLabel("步骤名称"))
        self.label_edit = QLineEdit()
        self.label_edit.setPlaceholderText("如：利润、资产负债表")
        self.label_edit.editingFinished.connect(self._apply_step_detail)
        detail_layout.addWidget(self.label_edit)
        detail_layout.addStretch()
        splitter.addWidget(detail_wrap)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)
        splitter.setStretchFactor(2, 2)
        root.addWidget(splitter, 1)

    def set_bindings_context(self, export_fields, table_exports) -> None:
        self._export_fields = list(export_fields)
        self._table_exports = list(table_exports)

    def load(
        self,
        pages: list[PageConfig],
        flow: list[ImportFlowStep],
        *,
        export_fields=None,
        table_exports=None,
    ) -> None:
        if export_fields is not None:
            self._export_fields = list(export_fields)
        if table_exports is not None:
            self._table_exports = list(table_exports)
        self._pages = sorted(pages, key=lambda page: page.order)
        self._flow = list(flow)
        self._refresh_pages_list()
        if self.pages_list.count() and self.pages_list.currentRow() < 0:
            self.pages_list.setCurrentRow(0)
        self._refresh_steps_list()
        self._refresh_detail()
        self._sync_page_name_edit()

    def flow(self) -> list[ImportFlowStep]:
        return list(self._flow)

    def pages(self) -> list[PageConfig]:
        return list(self._pages)

    def _export_page_names(self) -> list[str]:
        names = {step.page_name for step in self._flow if step.enabled and step.page_name}
        ordered = [page.name for page in self._pages if page.name in names]
        for name in sorted(names):
            if name not in ordered:
                ordered.append(name)
        return ordered

    def _refresh_pages_list(self) -> None:
        current = self._current_page_name()
        self.pages_list.blockSignals(True)
        self.pages_list.clear()
        active = self._export_page_names()
        shown = [page for page in self._pages if page.name in active]
        for page in shown:
            count = len(flow_steps_for_page(self._flow, page.name))
            item = QListWidgetItem(f"{page.name}  ({count} 步)")
            item.setData(Qt.ItemDataRole.UserRole, page.name)
            self.pages_list.addItem(item)
        self.pages_list.blockSignals(False)
        if current:
            for row in range(self.pages_list.count()):
                if self.pages_list.item(row).data(Qt.ItemDataRole.UserRole) == current:
                    self.pages_list.setCurrentRow(row)
                    return
        if self.pages_list.count():
            self.pages_list.setCurrentRow(0)

    def _refresh_steps_list(self) -> None:
        page_name = self._current_page_name()
        current_id = self._current_step_id()
        self.steps_list.blockSignals(True)
        self.steps_list.clear()
        if page_name:
            for step in flow_steps_for_page(self._flow, page_name):
                item = QListWidgetItem(
                    f"{step.order + 1}. {step.display_title()} · {step.summary()}"
                )
                item.setData(Qt.ItemDataRole.UserRole, step.id)
                self.steps_list.addItem(item)
        self.steps_list.blockSignals(False)
        if current_id:
            for row in range(self.steps_list.count()):
                if self.steps_list.item(row).data(Qt.ItemDataRole.UserRole) == current_id:
                    self.steps_list.setCurrentRow(row)
                    return

    def _refresh_detail(self) -> None:
        step = self._selected_step()
        self.label_edit.setEnabled(step is not None)
        if not step:
            self.detail_label.setText("选择一条步骤后可设置名称")
            self.label_edit.clear()
            return
        self.detail_label.setText(
            f"{step.icon()}步骤来自 Excel 绑定，解除绑定请回到 Excel Sheet。\n{step.summary()}"
        )
        self.label_edit.setText(step.label)

    def _sync_page_name_edit(self) -> None:
        page_name = self._current_page_name()
        self.page_name_edit.blockSignals(True)
        self.page_name_edit.setText(page_name)
        self.page_name_edit.blockSignals(False)
        self.page_rename_btn.setEnabled(bool(page_name))

    def _current_page_name(self) -> str:
        item = self.pages_list.currentItem()
        if item is None:
            return ""
        return str(item.data(Qt.ItemDataRole.UserRole) or "")

    def _current_step_id(self) -> str:
        item = self.steps_list.currentItem()
        if item is None:
            return ""
        return str(item.data(Qt.ItemDataRole.UserRole) or "")

    def _selected_step(self) -> ImportFlowStep | None:
        step_id = self._current_step_id()
        if not step_id:
            return None
        for step in self._flow:
            if step.id == step_id:
                return step
        return None

    def _on_page_selected(self, _row: int) -> None:
        self._refresh_steps_list()
        self._refresh_detail()
        self._sync_page_name_edit()

    def _on_step_selected(self, _row: int) -> None:
        self._refresh_detail()

    def _on_pages_reordered(self, *_args) -> None:
        names: list[str] = []
        for row in range(self.pages_list.count()):
            names.append(str(self.pages_list.item(row).data(Qt.ItemDataRole.UserRole)))
        page_map = {page.name: page for page in self._pages}
        reordered: list[PageConfig] = []
        for idx, name in enumerate(names):
            page = page_map.get(name)
            if page is None:
                continue
            reordered.append(replace(page, order=idx))
        self._pages = reordered
        self.pages_changed.emit(self._pages)
        self._refresh_pages_list()
        self._sync_page_name_edit()

    def _rename_current_page(self) -> None:
        old_name = self._current_page_name()
        new_name = self.page_name_edit.text().strip()
        if not old_name:
            QMessageBox.information(self, "未选择页面", "请先在左侧选择一个页面")
            return
        if not new_name:
            QMessageBox.warning(self, "名称无效", "页面名称不能为空")
            self._sync_page_name_edit()
            return
        if new_name == old_name:
            return
        active_names = set(self._export_page_names())
        if new_name in active_names and new_name != old_name:
            QMessageBox.warning(self, "名称冲突", f"页面名称已存在：{new_name}")
            self._sync_page_name_edit()
            return
        self.page_renamed.emit(old_name, new_name)

    def _on_steps_reordered(self, *_args) -> None:
        page_name = self._current_page_name()
        if not page_name:
            return
        ordered_ids: list[str] = []
        for row in range(self.steps_list.count()):
            ordered_ids.append(str(self.steps_list.item(row).data(Qt.ItemDataRole.UserRole)))
        page_steps = {step.id: step for step in self._flow if step.page_name == page_name}
        other = [step for step in self._flow if step.page_name != page_name]
        reordered = []
        for idx, step_id in enumerate(ordered_ids):
            step = page_steps.get(step_id)
            if step is None:
                continue
            reordered.append(replace(step, order=idx))
        missing = [step for step_id, step in page_steps.items() if step_id not in ordered_ids]
        reordered.extend(missing)
        self._flow = renumber_flow_by_page(other + reordered)
        self.flow_changed.emit(self._flow)
        self._refresh_steps_list()
        self._refresh_pages_list()

    def _sync_from_bindings(self) -> None:
        self._flow = sync_export_flow_from_bindings(
            self._flow, self._export_fields, self._table_exports
        )
        self.flow_changed.emit(self._flow)
        self._refresh_pages_list()
        self._refresh_steps_list()

    def _step_type_label(self, step: ImportFlowStep) -> str:
        return {"fill": "单值", "click": "确认", "table": "表格"}[step.step_type]

    def _confirm_remove_steps(self, steps: list[ImportFlowStep], *, title: str, prompt: str) -> bool:
        if not steps:
            return False
        preview = "\n".join(
            f"· [{self._step_type_label(step)}] {step.display_title()} · {step.summary()}"
            for step in steps[:24]
        )
        if len(steps) > 24:
            preview += f"\n… 等共 {len(steps)} 个"
        reply = QMessageBox.question(
            self,
            title,
            f"{prompt}\n\n{preview}\n\n单值/表格步骤会同步解除 Excel 绑定。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    def _apply_step_removal(self, step_ids: set[str]) -> None:
        if not step_ids:
            return
        self._flow, self._export_fields, self._table_exports = remove_export_steps(
            self._flow,
            self._export_fields,
            self._table_exports,
            step_ids,
        )
        self.flow_changed.emit(self._flow)
        self.bindings_updated.emit(self._export_fields, self._table_exports)
        self._refresh_pages_list()
        self._refresh_steps_list()
        self._refresh_detail()

    def _delete_selected_steps(self) -> None:
        selected_ids = {
            str(item.data(Qt.ItemDataRole.UserRole) or "")
            for item in self.steps_list.selectedItems()
        }
        selected_ids = {step_id for step_id in selected_ids if step_id}
        if not selected_ids:
            QMessageBox.information(self, "未选择步骤", "请先在步骤列表中选择要删除的步骤")
            return
        selected_steps = [step for step in self._flow if step.id in selected_ids]
        if not self._confirm_remove_steps(
            selected_steps,
            title="确认删除",
            prompt=f"确定删除以下 {len(selected_steps)} 个步骤？",
        ):
            return
        self._apply_step_removal(selected_ids)

    def _delete_current_page_steps(self) -> None:
        page_name = self._current_page_name()
        if not page_name:
            QMessageBox.information(self, "未选择页面", "请先在左侧选择一个页面")
            return
        page_steps = [step for step in self._flow if step.page_name == page_name]
        if not page_steps:
            QMessageBox.information(self, "无步骤", f"页面「{page_name}」没有可删除的步骤")
            return
        if not self._confirm_remove_steps(
            page_steps,
            title="删除页面步骤",
            prompt=f"确定删除页面「{page_name}」的全部 {len(page_steps)} 个步骤？",
        ):
            return
        self._apply_step_removal({step.id for step in page_steps})

    def _apply_step_detail(self) -> None:
        step = self._selected_step()
        if step is None:
            return
        updated = replace(step, label=self.label_edit.text().strip())
        self._flow = [updated if item.id == step.id else item for item in self._flow]
        self.flow_changed.emit(self._flow)
        self._refresh_steps_list()
