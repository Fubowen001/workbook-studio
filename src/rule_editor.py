from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QMessageBox, QVBoxLayout, QWidget

from .config_model import FieldMapping, PageConfig, RuleConfig
from .import_flow import ImportFlowStep
from .rule_expression import build_condition_expression, parse_simple_condition
from .rule_graph_view import RuleGraphView
from .rule_wizard_dialog import RuleWizardDialog


class RuleEditor(QWidget):
    rules_changed = Signal(list, dict)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._pages: list[PageConfig] = []
        self._import_fields: list[FieldMapping] = []
        self._import_flow: list[ImportFlowStep] = []
        self._rules: list[RuleConfig] = []
        self._binding_rule_combine: dict[str, str] = {}
        self._book = None
        self._pending_rule: dict | None = None
        self._pending_rule_edit_id: str = ""
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        hint = QLabel(
            "左侧规则列表用文字说明条件与目标，不与流程图连线。"
            "单击规则高亮相关字段；双击编辑。右键流程字段可添加规则。"
            "拖拽空白处平移，Ctrl+滚轮缩放。"
        )
        hint.setWordWrap(True)
        hint.setProperty("role", "muted")
        root.addWidget(hint)
        self.graph_view = RuleGraphView()
        self.graph_view.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.graph_view.add_rule_requested.connect(self._on_add_rule_requested)
        self.graph_view.edit_rule_requested.connect(self._on_edit_rule_requested)
        self.graph_view.delete_rule_requested.connect(self._on_delete_rule)
        self.graph_view.combine_mode_change_requested.connect(self._on_combine_change)
        self.graph_view.target_pick_finished.connect(self._on_target_pick_finished)
        self.graph_view.target_pick_cancelled.connect(self._on_target_pick_cancelled)
        root.addWidget(self.graph_view, 1)

    def set_workbook(self, book) -> None:
        self._book = book
        self._refresh_graph()

    def load(
        self,
        pages: list[PageConfig],
        import_fields: list[FieldMapping],
        import_flow: list[ImportFlowStep],
        rules: list[RuleConfig] | None = None,
        binding_rule_combine: dict[str, str] | None = None,
    ) -> None:
        self._pages = list(pages)
        self._import_fields = [f for f in import_fields if f.direction == "import"]
        self._import_flow = list(import_flow)
        self._rules = list(rules or [])
        self._binding_rule_combine = dict(binding_rule_combine or {})
        self._pending_rule = None
        self._pending_rule_edit_id = ""
        self._refresh_graph()

    def rules(self) -> list[RuleConfig]:
        return list(self._rules)

    def binding_rule_combine(self) -> dict[str, str]:
        return dict(self._binding_rule_combine)

    def _field_by_id(self, binding_id: str) -> FieldMapping | None:
        return next((f for f in self._import_fields if f.id == binding_id), None)

    def _on_add_rule_requested(self, binding_id: str) -> None:
        field = self._field_by_id(binding_id)
        if field is None:
            QMessageBox.warning(self, "无法添加规则", "未找到该字段绑定。")
            return
        wizard = RuleWizardDialog(field, self)
        if wizard.exec() != RuleWizardDialog.DialogCode.Accepted:
            return
        try:
            expression = build_condition_expression(field, wizard.operator, wizard.value)
        except ValueError as exc:
            QMessageBox.warning(self, "表达式无效", str(exc))
            return
        label = field.label.strip() or f"{field.excel_sheet}!{field.excel_cell}"
        default_name = f"{label} {wizard.operator} {wizard.value}"
        self._pending_rule = {
            "expression": expression,
            "effect": wizard.effect,
            "name": wizard.rule_name.strip() or default_name,
        }
        self.graph_view.begin_target_pick()
        self.graph_view.setFocus()

    def _on_edit_rule_requested(self, rule_id: str) -> None:
        rule = next((r for r in self._rules if r.id == rule_id), None)
        if rule is None:
            return
        parsed = parse_simple_condition(rule.expression, self._import_fields)
        if parsed is None:
            QMessageBox.warning(
                self,
                "无法编辑",
                "该规则表达式较复杂，请删除后重新创建，或直接在配置文件中修改。",
            )
            return
        source_field, operator, value = parsed
        wizard = RuleWizardDialog(
            source_field,
            self,
            edit_mode=True,
            rule_name=rule.name,
            operator=operator,
            value=value,
            effect=rule.effect,
        )
        if wizard.exec() != RuleWizardDialog.DialogCode.Accepted:
            return
        try:
            expression = build_condition_expression(source_field, wizard.operator, wizard.value)
        except ValueError as exc:
            QMessageBox.warning(self, "表达式无效", str(exc))
            return
        label = source_field.label.strip() or f"{source_field.excel_sheet}!{source_field.excel_cell}"
        default_name = f"{label} {wizard.operator} {wizard.value}"
        rule.name = wizard.rule_name.strip() or default_name
        rule.expression = expression
        rule.effect = wizard.effect  # type: ignore[assignment]
        if wizard.wants_repick_targets():
            self._pending_rule_edit_id = rule.id
            self._pending_rule = {
                "expression": expression,
                "effect": wizard.effect,
                "name": rule.name,
            }
            self.graph_view.begin_target_pick()
            self.graph_view.setFocus()
        else:
            self._emit_changed()
            self._refresh_graph(selected_rule_id=rule.id)

    def _on_target_pick_finished(self, target_ids: list[str]) -> None:
        pending = self._pending_rule
        edit_id = self._pending_rule_edit_id
        self._pending_rule = None
        self._pending_rule_edit_id = ""
        if not pending:
            return
        if not target_ids:
            QMessageBox.warning(self, "未选择目标", "请至少框选一个目标录入字段。")
            return
        if edit_id:
            rule = next((r for r in self._rules if r.id == edit_id), None)
            if rule is None:
                return
            rule.expression = str(pending["expression"])
            rule.effect = pending["effect"]  # type: ignore[assignment]
            rule.name = str(pending["name"])
            rule.target_binding_ids = list(target_ids)
        else:
            rule = RuleConfig(
                id=RuleConfig.new_id(),
                name=str(pending["name"]),
                expression=str(pending["expression"]),
                target_binding_ids=list(target_ids),
                effect=pending["effect"],  # type: ignore[arg-type]
                enabled=True,
            )
            self._rules.append(rule)
        for target_id in target_ids:
            self._binding_rule_combine.setdefault(target_id, "and")
        self._cleanup_combine()
        self._emit_changed()
        self._refresh_graph(selected_rule_id=edit_id or rule.id)

    def _on_target_pick_cancelled(self) -> None:
        self._pending_rule = None
        self._pending_rule_edit_id = ""

    def _on_delete_rule(self, rule_id: str) -> None:
        rule = next((r for r in self._rules if r.id == rule_id), None)
        if rule is None:
            return
        if QMessageBox.question(
            self,
            "删除规则",
            f"确定删除规则「{rule.name or rule.expression}」？",
        ) != QMessageBox.StandardButton.Yes:
            return
        self._rules = [r for r in self._rules if r.id != rule_id]
        self._cleanup_combine()
        self._emit_changed()
        self._refresh_graph()

    def _on_combine_change(self, binding_id: str, mode: str) -> None:
        if mode in ("and", "or"):
            self._binding_rule_combine[binding_id] = mode
            self._emit_changed()
            self._refresh_graph()

    def _cleanup_combine(self) -> None:
        active: set[str] = set()
        for rule in self._rules:
            active.update(rule.target_binding_ids)
        self._binding_rule_combine = {
            k: v for k, v in self._binding_rule_combine.items() if k in active and v in ("and", "or")
        }

    def _refresh_graph(self, selected_rule_id: str = "") -> None:
        self.graph_view.load(
            self._pages,
            self._import_flow,
            self._import_fields,
            self._rules,
            self._binding_rule_combine,
            selected_rule_id=selected_rule_id,
            book=self._book,
        )

    def _emit_changed(self) -> None:
        self.rules_changed.emit(self.rules(), self.binding_rule_combine())
