from __future__ import annotations

from PySide6.QtWidgets import QComboBox, QHeaderView, QSizePolicy, QTableWidget


def apply_table_column_layout(
    table: QTableWidget,
    modes: list[QHeaderView.ResizeMode],
    *,
    widths: dict[int, int] | None = None,
    stretch_last: bool = False,
    min_section: int = 48,
) -> None:
    header = table.horizontalHeader()
    header.setStretchLastSection(stretch_last)
    header.setMinimumSectionSize(min_section)
    for index, mode in enumerate(modes):
        header.setSectionResizeMode(index, mode)
    for index, width in (widths or {}).items():
        table.setColumnWidth(index, width)


def style_combo_for_cell(combo: QComboBox, *, min_width: int = 88) -> None:
    combo.setMinimumWidth(min_width)
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setSizePolicy(QSizePolicy.Policy.MinimumExpanding, QSizePolicy.Policy.Fixed)


def set_item_tooltip_from_text(item) -> None:
    if item is None:
        return
    text = item.text().strip()
    if len(text) > 24:
        item.setToolTip(text)
