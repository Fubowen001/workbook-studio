from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QRadioButton,
    QVBoxLayout,
)

from .config_model import FieldMapping, RuleEffect
from .rule_expression import COMPARE_OPERATORS


class RuleWizardDialog(QDialog):
    """单页配置：规则名称、运算符、比较值、执行/跳过。"""

    def __init__(
        self,
        source_field: FieldMapping,
        parent=None,
        *,
        edit_mode: bool = False,
        rule_name: str = "",
        operator: str = "==",
        value: str = "",
        effect: RuleEffect = "skip",
        repick_targets: bool = False,
    ) -> None:
        super().__init__(parent)
        self._source_field = source_field
        self._edit_mode = edit_mode
        self._repick_targets = repick_targets
        self.rule_name = rule_name
        self.operator = operator
        self.value = value
        self.effect = effect
        self.setWindowTitle("编辑规则" if edit_mode else "添加规则")
        self.setMinimumWidth(440)
        self._build_ui()

    def _default_name(self) -> str:
        label = self._source_field.label.strip() or (
            f"{self._source_field.excel_sheet}!{self._source_field.excel_cell}"
        )
        return f"{label} {self.operator} {self.value}".strip()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        label = self._source_field.label.strip() or (
            f"{self._source_field.excel_sheet}!{self._source_field.excel_cell}"
        )
        layout.addWidget(
            QLabel(f"条件字段：{self._source_field.page_name} · {label}")
        )

        form = QFormLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("例如：四号厂房未启用时跳过")
        initial_name = self.rule_name.strip() or self._default_name()
        self.name_edit.setText(initial_name)
        self.op_combo = QComboBox()
        for op in COMPARE_OPERATORS:
            self.op_combo.addItem(op, op)
        op_index = self.op_combo.findData(self.operator)
        if op_index >= 0:
            self.op_combo.setCurrentIndex(op_index)
        self.value_edit = QLineEdit()
        self.value_edit.setPlaceholderText("比较值，如：5、0、是")
        self.value_edit.setText(self.value)
        form.addRow("规则名称", self.name_edit)
        form.addRow("运算符", self.op_combo)
        form.addRow("比较值", self.value_edit)
        layout.addLayout(form)

        layout.addWidget(QLabel("条件成立时，对目标字段："))
        self.effect_execute = QRadioButton("执行录入")
        self.effect_skip = QRadioButton("跳过录入")
        if self.effect == "execute":
            self.effect_execute.setChecked(True)
        else:
            self.effect_skip.setChecked(True)
        layout.addWidget(self.effect_execute)
        layout.addWidget(self.effect_skip)

        if self._edit_mode:
            layout.addWidget(
                QLabel("点击「确定」保存条件；如需更换目标字段，请勾选下方选项后重新框选。")
            )
            self.repick_check = QCheckBox("重新框选目标字段")
            self.repick_check.setChecked(self._repick_targets)
            layout.addWidget(self.repick_check)
        else:
            self.repick_check = None
            layout.addWidget(
                QLabel("点击「确定」后，在右侧「录入流程」区域框选目标字段。")
            )

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _accept(self) -> None:
        self.operator = str(self.op_combo.currentData())
        self.value = self.value_edit.text().strip()
        self.effect = "execute" if self.effect_execute.isChecked() else "skip"
        self.rule_name = self.name_edit.text().strip() or self._default_name()
        self._repick_targets = bool(self.repick_check and self.repick_check.isChecked())
        self.accept()

    def wants_repick_targets(self) -> bool:
        return self._repick_targets
