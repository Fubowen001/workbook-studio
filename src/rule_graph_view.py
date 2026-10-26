from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import QPointF, Qt, Signal, QRectF, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QGraphicsObject,
    QGraphicsPathItem,
    QGraphicsScene,
    QGraphicsTextItem,
    QGraphicsView,
    QMenu,
)

from .config_model import FieldMapping, PageConfig, RuleConfig
from .import_flow import ImportFlowStep, flow_steps_for_page
from .rule_engine import build_rule_context, should_execute_binding
from .rule_expression import extract_referenced_binding_ids

# Apple-inspired palette
_C_BG = "#f5f5f7"
_C_PAGE_FILL = "#1d1d1f"
_C_PAGE_TEXT = "#ffffff"
_C_CARD_FILL = "#ffffff"
_C_CARD_BORDER = "#d2d2d7"
_C_TEXT = "#1d1d1f"
_C_TEXT_SECONDARY = "#86868b"
_C_ACCENT = "#007aff"
_C_RULE_FILL = "#fff8ed"
_C_RULE_BORDER = "#ff9500"
_C_ARROW = "#c7c7cc"
_C_ARROW_CROSS = "#aeaeb2"
_C_SKIPPED_FILL = "#f2f2f7"
_C_SKIPPED_BORDER = "#e5e5ea"
_C_SELECTED_FILL = "#e8f4fd"
_C_SELECTED_BORDER = "#007aff"
_C_HIGHLIGHT_FILL = "#fff4e5"
_C_HIGHLIGHT_BORDER = "#ff9500"
_C_RULE_ZONE_BG = "#fffbf5"
_C_FLOW_ZONE_BG = "#fafafa"
_C_ZONE_DIVIDER = "#d2d2d7"
_C_RULE_ACTION = "#5c3d00"
_C_RULE_SUBTITLE = "#636366"


@dataclass
class _NodeLayout:
    key: str
    x: float
    y: float
    width: float
    height: float
    kind: str
    label: str
    subtitle: str = ""
    page_name: str = ""
    binding_id: str = ""
    rule_id: str = ""
    step_id: str = ""
    excel_sheet: str = ""
    excel_cell: str = ""
    active: bool = True
    rule_badge: int = 0
    highlighted: bool = False


def _ui_font(size: int, *, bold: bool = False) -> QFont:
    font = QFont("Segoe UI")
    if not font.exactMatch():
        font = QFont("Microsoft YaHei UI")
    font.setPointSize(size)
    font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    return font


class GraphNodeItem(QGraphicsObject):
    """Single paint pass for shape + label — avoids child-item z-order bugs."""

    def __init__(self, node: _NodeLayout) -> None:
        super().__init__()
        self.node = node
        self.setPos(node.x, node.y)
        self.setFlag(QGraphicsObject.GraphicsItemFlag.ItemIsSelectable, node.kind in ("fill", "rule"))
        self.setAcceptHoverEvents(True)
        self.setAcceptedMouseButtons(
            Qt.MouseButton.LeftButton | Qt.MouseButton.RightButton
        )
        self._fill = QColor(_C_CARD_FILL)
        self._border = QColor(_C_CARD_BORDER)
        self._text_color = QColor(_C_TEXT)
        self._pen_width = 1.0
        self._font = _ui_font(13)
        self._highlighted = False
        self.setZValue(2)
        self._apply_style(selected=False, pick_mode=False, highlighted=False)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(0, 0, self.node.width, self.node.height)

    def shape(self) -> QPainterPath:  # noqa: N802
        w, h = self.node.width, self.node.height
        radius = 10 if self.node.kind == "page" else 12
        path = QPainterPath()
        path.addRoundedRect(0, 0, w, h, radius, radius)
        return path

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: N802
        w, h = self.node.width, self.node.height
        radius = 10 if self.node.kind == "page" else 12
        if self.node.kind in ("page", "fill", "click", "table", "rule"):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 18))
            painter.drawRoundedRect(1, 2, w, h, radius, radius)
        path = self.shape()
        painter.setPen(QPen(self._border, self._pen_width))
        painter.setBrush(QBrush(self._fill))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.drawPath(path)
        painter.setPen(self._text_color)
        painter.setFont(self._font)
        if self.node.kind == "rule":
            painter.setPen(self._text_color)
            painter.setFont(self._font)
            title_rect = QRectF(14, 8, w - 28, 22)
            painter.drawText(
                title_rect,
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap),
                self.node.label,
            )
            painter.setPen(QColor(_C_RULE_SUBTITLE))
            painter.setFont(_ui_font(10))
            cond_rect = QRectF(14, 30, w - 28, 22)
            painter.drawText(
                cond_rect,
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap),
                self.node.subtitle,
            )
            if self.node.excel_sheet:
                painter.setPen(QColor(_C_RULE_ACTION))
                painter.setFont(_ui_font(10))
                action_rect = QRectF(14, 52, w - 28, h - 58)
                painter.drawText(
                    action_rect,
                    int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap),
                    self.node.excel_sheet,
                )
            return
        if self.node.kind == "fill" and self.node.rule_badge > 0:
            badge_w = 34.0
            badge_h = 16.0
            badge_x = w - badge_w - 8
            badge_y = 6.0
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(_C_RULE_BORDER))
            painter.drawRoundedRect(badge_x, badge_y, badge_w, badge_h, 6, 6)
            painter.setPen(QColor("#ffffff"))
            painter.setFont(_ui_font(9, bold=True))
            painter.drawText(
                QRectF(badge_x, badge_y, badge_w, badge_h),
                int(Qt.AlignmentFlag.AlignCenter),
                "规则",
            )
            painter.setPen(self._text_color)
            painter.setFont(self._font)
        text_rect = QRectF(14, 0, w - 28, h)
        align = Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap
        if self.node.kind == "page":
            align |= Qt.AlignmentFlag.AlignHCenter
        else:
            align |= Qt.AlignmentFlag.AlignLeft
        painter.drawText(text_rect, int(align), self.node.label)

    def _apply_style(self, *, selected: bool, pick_mode: bool, highlighted: bool = False) -> None:
        node = self.node
        self._highlighted = highlighted
        if node.kind == "page":
            fill, border, text = _C_PAGE_FILL, _C_PAGE_FILL, _C_PAGE_TEXT
            self._font = _ui_font(13, bold=True)
            self._pen_width = 2.0
        elif node.kind == "rule":
            fill = _C_RULE_FILL
            border = _C_RULE_BORDER if node.active else "#ffd699"
            text = _C_TEXT
            self._font = _ui_font(12, bold=True)
            self._pen_width = 2.0 if node.active else 1.0
        elif highlighted and node.kind == "fill":
            fill, border, text = _C_HIGHLIGHT_FILL, _C_HIGHLIGHT_BORDER, _C_TEXT
            self._font = _ui_font(13, bold=True)
            self._pen_width = 2.0
        elif node.kind == "fill" and not node.active:
            fill, border = _C_SKIPPED_FILL, _C_SKIPPED_BORDER
            text = _C_TEXT if node.rule_badge > 0 else _C_TEXT_SECONDARY
            self._font = _ui_font(13, bold=node.rule_badge > 0)
            self._pen_width = 1.0
        elif selected and pick_mode and node.kind == "fill":
            fill, border, text = _C_SELECTED_FILL, _C_SELECTED_BORDER, _C_TEXT
            self._font = _ui_font(13)
            self._pen_width = 2.0
        elif selected:
            fill, border, text = _C_SELECTED_FILL, _C_SELECTED_BORDER, _C_TEXT
            self._font = _ui_font(13)
            self._pen_width = 2.0
        elif node.kind in ("click", "table"):
            fill, border, text = _C_CARD_FILL, _C_CARD_BORDER, _C_TEXT_SECONDARY
            self._font = _ui_font(13)
            self._pen_width = 1.0
        else:
            fill, border, text = _C_CARD_FILL, _C_CARD_BORDER, _C_TEXT
            self._font = _ui_font(13)
            self._pen_width = 1.0
        self._fill = QColor(fill)
        self._border = QColor(border)
        self._text_color = QColor(text)
        self.update()


class RuleGraphView(QGraphicsView):
    add_rule_requested = Signal(str)
    edit_rule_requested = Signal(str)
    delete_rule_requested = Signal(str)
    combine_mode_change_requested = Signal(str, str)
    target_pick_finished = Signal(list)
    target_pick_cancelled = Signal()

    COL_WIDTH = 220
    COL_GAP = 72
    PAGE_H = 40
    STEP_H = 44
    STEP_GAP = 10
    RULE_W = 260
    RULE_H = 88
    RULE_GAP = 16
    RULE_ZONE_W = 300
    ZONE_GAP = 56
    SECTION_H = 36
    CANVAS_PAD = 120
    CANVAS_GROW = 360
    MIN_ZOOM = 0.55
    MAX_ZOOM = 1.25
    MARGIN = 40

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setRubberBandSelectionMode(Qt.ItemSelectionMode.IntersectsItemShape)
        self.setBackgroundBrush(QColor(_C_BG))
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.SmartViewportUpdate)
        self._pages: list[PageConfig] = []
        self._flow: list[ImportFlowStep] = []
        self._import_fields: list[FieldMapping] = []
        self._rules: list[RuleConfig] = []
        self._binding_rule_combine: dict[str, str] = {}
        self._selected_rule_id = ""
        self._book = None
        self._pick_mode = False
        self._node_items: list[GraphNodeItem] = []
        self._status_item: QGraphicsTextItem | None = None
        self._step_nodes: dict[str, _NodeLayout] = {}
        self._binding_nodes: dict[str, _NodeLayout] = {}
        self._highlighted_binding_ids: set[str] = set()
        self._content_rect = QRectF()
        self._panning = False
        self._pan_start = QPointF()

    def load(
        self,
        pages: list[PageConfig],
        import_flow: list[ImportFlowStep],
        import_fields: list[FieldMapping],
        rules: list[RuleConfig],
        binding_rule_combine: dict[str, str] | None = None,
        *,
        selected_rule_id: str = "",
        book=None,
    ) -> None:
        was_picking = self._pick_mode
        self._pages = sorted([p for p in pages if p.enabled], key=lambda item: item.order)
        self._flow = list(import_flow)
        self._import_fields = list(import_fields)
        self._rules = list(rules)
        self._binding_rule_combine = dict(binding_rule_combine or {})
        self._selected_rule_id = selected_rule_id
        self._book = book
        self._highlighted_binding_ids = (
            self._highlight_ids_for_rule(selected_rule_id) if selected_rule_id else set()
        )
        self._rebuild()
        if was_picking:
            self.begin_target_pick()

    def begin_target_pick(self) -> None:
        self._pick_mode = True
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self._show_status("在右侧录入流程区框选目标字段 → Enter 确认 · Esc 取消")
        self._refresh_selection_styles()

    def cancel_target_pick(self) -> None:
        if not self._pick_mode:
            return
        self._pick_mode = False
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self._clear_selection()
        self._hide_status()
        self._refresh_selection_styles()
        self.target_pick_cancelled.emit()

    def finish_target_pick(self) -> None:
        if not self._pick_mode:
            return
        ids = self._selected_binding_ids()
        self._pick_mode = False
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self._hide_status()
        self._refresh_selection_styles()
        self.target_pick_finished.emit(ids)

    def _pages_with_steps(self) -> list[PageConfig]:
        return [p for p in self._pages if flow_steps_for_page(self._flow, p.name)]

    def _selected_binding_ids(self) -> list[str]:
        ids: list[str] = []
        for item in self._node_items:
            if item.node.kind != "fill" or not item.isSelected():
                continue
            binding_id = self._resolve_binding_id(item.node)
            if binding_id and binding_id not in ids:
                ids.append(binding_id)
        return ids

    def _step_label(self, step: ImportFlowStep) -> str:
        title = step.display_title().strip()
        if title:
            return title
        if step.step_type == "click":
            return "确认"
        if step.step_type == "table":
            return "表格"
        return step.label.strip() or "步骤"

    def _flow_start_x(self) -> float:
        enabled_rules = [r for r in self._rules if r.enabled]
        if not enabled_rules:
            return float(self.MARGIN)
        return float(self.MARGIN + self.RULE_ZONE_W + self.ZONE_GAP)

    def _content_top_y(self) -> float:
        return float(self.MARGIN + self.SECTION_H + 12)

    def _rule_zone_x(self) -> float:
        return float(self.MARGIN)

    def _rebuild(self) -> None:
        self._scene.clear()
        self._node_items = []
        self._status_item = None

        active_pages = self._pages_with_steps()
        if not active_pages:
            self._add_message("暂无可展示的录入步骤")
            return

        rule_ctx = None
        if self._book is not None:
            try:
                rule_ctx = build_rule_context(
                    self._import_fields,
                    self._rules,
                    self._binding_rule_combine,
                    self._book,
                )
            except Exception:
                rule_ctx = None

        nodes: list[_NodeLayout] = []
        self._step_nodes = {}
        self._binding_nodes = {}

        flow_x = self._flow_start_x()
        top_y = self._content_top_y()
        max_height = top_y

        for page in active_pages:
            y = top_y
            steps = flow_steps_for_page(self._flow, page.name)
            nodes.append(
                _NodeLayout(
                    key=f"page:{page.name}",
                    x=flow_x,
                    y=y,
                    width=self.COL_WIDTH,
                    height=self.PAGE_H,
                    kind="page",
                    label=page.name,
                    page_name=page.name,
                )
            )
            y += self.PAGE_H + self.STEP_GAP
            for step in steps:
                binding_id = self._binding_id_for_fill(step) if step.step_type == "fill" else ""
                active = True
                if binding_id and rule_ctx is not None:
                    active, _ = should_execute_binding(binding_id, rule_ctx)
                rule_badge = len(self._rules_for_target(binding_id)) if binding_id else 0
                layout = _NodeLayout(
                    key=f"step:{step.id}",
                    x=flow_x,
                    y=y,
                    width=self.COL_WIDTH,
                    height=self.STEP_H,
                    kind=step.step_type,
                    label=self._step_label(step),
                    page_name=page.name,
                    binding_id=binding_id or "",
                    step_id=step.id,
                    excel_sheet=step.excel_sheet if step.step_type == "fill" else "",
                    excel_cell=step.excel_cell if step.step_type == "fill" else "",
                    active=active,
                    rule_badge=rule_badge,
                    highlighted=binding_id in self._highlighted_binding_ids if binding_id else False,
                )
                nodes.append(layout)
                self._step_nodes[step.id] = layout
                if binding_id:
                    self._binding_nodes[binding_id] = layout
                y += self.STEP_H + self.STEP_GAP
            max_height = max(max_height, y)
            flow_x += self.COL_WIDTH + self.COL_GAP

        flow_bottom = max_height
        flow_right = flow_x - self.COL_GAP + self.COL_WIDTH if active_pages else self._flow_start_x()

        rule_nodes: list[_NodeLayout] = []
        enabled_rules = [r for r in self._rules if r.enabled]
        rule_y = top_y
        if enabled_rules:
            rule_x = self._rule_zone_x() + (self.RULE_ZONE_W - self.RULE_W) / 2
            rule_y = top_y
            for rule in enabled_rules:
                title, condition, action = self._rule_card_lines(rule)
                layout = _NodeLayout(
                    key=f"rule:{rule.id}",
                    x=rule_x,
                    y=rule_y,
                    width=self.RULE_W,
                    height=self.RULE_H,
                    kind="rule",
                    label=title,
                    subtitle=condition,
                    excel_sheet=action,
                    rule_id=rule.id,
                    active=rule.id == self._selected_rule_id,
                )
                rule_nodes.append(layout)
                nodes.append(layout)
                rule_y += self.RULE_H + self.RULE_GAP

        self._draw_zone_backgrounds(
            flow_bottom=flow_bottom,
            flow_right=flow_right,
            rules_bottom=rule_y if enabled_rules else top_y,
            has_rules=bool(enabled_rules),
        )

        for node in nodes:
            item = GraphNodeItem(node)
            self._scene.addItem(item)
            self._node_items.append(item)

        self._draw_flow_edges()
        self._content_rect = self._compute_content_rect(
            nodes,
            flow_bottom=flow_bottom,
            flow_right=flow_right,
            rules_bottom=rule_y if enabled_rules else top_y,
            has_rules=bool(enabled_rules),
        )
        self._fit_scene_rect()
        self._refresh_node_styles()
        QTimer.singleShot(0, self._reset_view_to_content)

    def _draw_zone_backgrounds(
        self,
        *,
        flow_bottom: float,
        flow_right: float,
        rules_bottom: float,
        has_rules: bool,
    ) -> None:
        top = float(self.MARGIN)
        bottom = max(flow_bottom, rules_bottom) + 24
        if has_rules:
            rules_rect = QRectF(
                self._rule_zone_x() - 8,
                top,
                self.RULE_ZONE_W + 16,
                bottom - top,
            )
            rules_bg = self._scene.addRect(rules_rect, QPen(QColor(_C_RULE_BORDER), 1), QBrush(QColor(_C_RULE_ZONE_BG)))
            rules_bg.setZValue(-2)
            self._add_section_title("规则", self._rule_zone_x(), top + 8)

            divider_x = self._rule_zone_x() + self.RULE_ZONE_W + self.ZONE_GAP / 2
            divider = self._scene.addLine(
                divider_x,
                top,
                divider_x,
                bottom,
                QPen(QColor(_C_ZONE_DIVIDER), 2, Qt.PenStyle.DashLine),
            )
            divider.setZValue(-1)

        flow_rect = QRectF(
            self._flow_start_x() - 12,
            top,
            max(flow_right - self._flow_start_x() + 24, self.COL_WIDTH + 24),
            bottom - top,
        )
        flow_bg = self._scene.addRect(flow_rect, QPen(QColor(_C_CARD_BORDER), 1), QBrush(QColor(_C_FLOW_ZONE_BG)))
        flow_bg.setZValue(-2)
        self._add_section_title("录入流程", self._flow_start_x(), top + 8)

    def _add_section_title(self, text: str, x: float, y: float) -> None:
        item = QGraphicsTextItem(text)
        item.setDefaultTextColor(QColor(_C_TEXT))
        item.setFont(_ui_font(14, bold=True))
        item.setPos(x, y)
        item.setZValue(-1)

    def _rule_card_lines(self, rule: RuleConfig) -> tuple[str, str, str]:
        title = (rule.name or "").strip()
        if not title:
            title = _truncate((rule.expression or "未命名规则").strip(), 20)
        condition = f"当 {_truncate((rule.expression or '').strip(), 32)}"
        effect = "跳过" if rule.effect == "skip" else "仅执行"
        targets = self._binding_labels(rule.target_binding_ids, limit=5)
        action = f"则{effect}：{targets}" if targets else f"则{effect}（未选目标）"
        return _truncate(title, 22), condition, action

    def _binding_labels(self, binding_ids: list[str], *, limit: int = 5) -> str:
        labels: list[str] = []
        for binding_id in binding_ids:
            label = self._binding_label(binding_id)
            if label and label not in labels:
                labels.append(label)
        if not labels:
            return ""
        if len(labels) > limit:
            return "、".join(labels[:limit]) + f" 等{len(labels)}项"
        return "、".join(labels)

    def _binding_label(self, binding_id: str) -> str:
        field = next((f for f in self._import_fields if f.id == binding_id), None)
        if field is None:
            return binding_id[:8]
        title = field.label.strip()
        if title:
            return title
        return f"{field.excel_sheet}!{field.excel_cell}"

    def _highlight_ids_for_rule(self, rule_id: str) -> set[str]:
        rule = next((r for r in self._rules if r.id == rule_id and r.enabled), None)
        if rule is None:
            return set()
        highlighted: set[str] = set(rule.target_binding_ids)
        try:
            highlighted.update(extract_referenced_binding_ids(rule.expression, self._import_fields))
        except ValueError:
            pass
        return highlighted

    def _select_rule(self, rule_id: str) -> None:
        self._selected_rule_id = rule_id
        self._highlighted_binding_ids = self._highlight_ids_for_rule(rule_id)
        for item in self._node_items:
            if item.node.kind == "rule":
                item.node.active = item.node.rule_id == self._selected_rule_id
        self._refresh_node_styles()

    def _clear_rule_selection(self) -> None:
        self._selected_rule_id = ""
        self._highlighted_binding_ids = set()
        for item in self._node_items:
            if item.node.kind == "rule":
                item.node.active = False
        self._refresh_node_styles()

    def _compute_content_rect(
        self,
        nodes: list[_NodeLayout],
        *,
        flow_bottom: float,
        flow_right: float,
        rules_bottom: float,
        has_rules: bool,
    ) -> QRectF:
        top = float(self.MARGIN)
        bottom = max(flow_bottom, rules_bottom) + 24
        left = float(self.MARGIN)
        right = max(flow_right, self._flow_start_x() + self.COL_WIDTH) + 24
        if has_rules:
            left = self._rule_zone_x() - 8
        return QRectF(left, top, right - left, bottom - top)

    def _reset_view_to_content(self) -> None:
        if self._content_rect.isNull() or self.viewport().width() <= 0:
            return
        self.resetTransform()
        margin = 28.0
        target = self._content_rect.adjusted(-margin, -margin, margin, margin)
        self.fitInView(target, Qt.AspectRatioMode.KeepAspectRatio)
        scale = self.transform().m11()
        if scale > 1.0:
            self.resetTransform()
            self.centerOn(self._content_rect.center())
        elif scale < self.MIN_ZOOM:
            self.resetTransform()
            self.scale(self.MIN_ZOOM, self.MIN_ZOOM)
            self.centerOn(self._content_rect.center())

    def _current_scale(self) -> float:
        return self.transform().m11()

    def _fit_scene_rect(self) -> None:
        content = self._content_rect
        if content.isNull():
            content = self._scene.itemsBoundingRect()
        if content.isNull():
            content = QRectF(0, 0, 800, 600)
        pad = float(self.CANVAS_PAD)
        rect = content.adjusted(-pad, -pad, pad, pad)
        current = self._scene.sceneRect()
        if current.isNull():
            self._scene.setSceneRect(rect)
        else:
            self._scene.setSceneRect(current.united(rect))
        if self._pick_mode:
            self._show_status("在右侧录入流程区框选目标字段 → Enter 确认 · Esc 取消")

    def _add_message(self, text: str) -> None:
        item = QGraphicsTextItem(text)
        item.setDefaultTextColor(QColor(_C_TEXT_SECONDARY))
        item.setFont(_ui_font(14))
        item.setPos(self.MARGIN, self.MARGIN)
        self._scene.addItem(item)

    def _draw_flow_edges(self) -> None:
        active_pages = self._pages_with_steps()
        for page in active_pages:
            steps = flow_steps_for_page(self._flow, page.name)
            for idx in range(len(steps) - 1):
                a = self._step_nodes.get(steps[idx].id)
                b = self._step_nodes.get(steps[idx + 1].id)
                if a and b:
                    self._draw_arrow(
                        QPointF(a.x + a.width / 2, a.y + a.height),
                        QPointF(b.x + b.width / 2, b.y),
                        QColor(_C_ARROW),
                    )
        for idx in range(len(active_pages) - 1):
            left, right = active_pages[idx], active_pages[idx + 1]
            ls = flow_steps_for_page(self._flow, left.name)
            rs = flow_steps_for_page(self._flow, right.name)
            if not ls or not rs:
                continue
            a = self._step_nodes.get(ls[-1].id)
            b = self._step_nodes.get(rs[0].id)
            if a and b:
                self._draw_arrow(
                    QPointF(a.x + a.width, a.y + a.height / 2),
                    QPointF(b.x, b.y + b.height / 2),
                    QColor(_C_ARROW_CROSS),
                    curved=True,
                )

    def _binding_id_for_fill(self, step: ImportFlowStep) -> str | None:
        cell = step.excel_cell.upper()
        for field in self._import_fields:
            if (
                field.direction == "import"
                and field.page_name == step.page_name
                and field.excel_sheet == step.excel_sheet
                and field.excel_cell.upper() == cell
                and field.id
            ):
                return field.id
        return None

    def _draw_arrow(
        self,
        start: QPointF,
        end: QPointF,
        color: QColor,
        *,
        curved: bool = False,
        dashed: bool = False,
        width: float = 2.0,
    ) -> None:
        path = self._edge_path(start, end, curved=curved)
        item = QGraphicsPathItem(path)
        pen = QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        if dashed:
            pen.setStyle(Qt.PenStyle.DashLine)
            pen.setDashPattern([6, 4])
        item.setPen(pen)
        item.setZValue(0)
        self._scene.addItem(item)
        self._draw_arrow_head(end, start, color, width=width)

    def _edge_path(self, start: QPointF, end: QPointF, *, curved: bool) -> QPainterPath:
        path = QPainterPath()
        path.moveTo(start)
        if curved:
            dx = end.x() - start.x()
            dy = end.y() - start.y()
            if abs(dx) >= abs(dy):
                c1 = QPointF(start.x() + dx * 0.45, start.y())
                c2 = QPointF(end.x() - dx * 0.45, end.y())
            else:
                c1 = QPointF(start.x(), start.y() + dy * 0.35)
                c2 = QPointF(end.x(), end.y() - dy * 0.35)
            path.cubicTo(c1, c2, end)
        elif abs(start.x() - end.x()) < 1.5:
            path.lineTo(end)
        else:
            mid_y = (start.y() + end.y()) / 2
            path.cubicTo(
                QPointF(start.x(), mid_y),
                QPointF(end.x(), mid_y),
                end,
            )
        return path

    def _draw_arrow_head(
        self,
        tip: QPointF,
        from_point: QPointF,
        color: QColor,
        *,
        width: float = 2.0,
    ) -> None:
        angle = math.atan2(tip.y() - from_point.y(), tip.x() - from_point.x())
        head_len = max(8.0, width * 4.5)
        head_w = max(5.0, width * 2.8)
        p1 = QPointF(
            tip.x() - head_len * math.cos(angle) + head_w * math.sin(angle),
            tip.y() - head_len * math.sin(angle) - head_w * math.cos(angle),
        )
        p2 = QPointF(
            tip.x() - head_len * math.cos(angle) - head_w * math.sin(angle),
            tip.y() - head_len * math.sin(angle) + head_w * math.cos(angle),
        )
        head = QGraphicsPathItem()
        head_path = QPainterPath()
        head_path.moveTo(tip)
        head_path.lineTo(p1)
        head_path.lineTo(p2)
        head_path.closeSubpath()
        head.setPath(head_path)
        head.setPen(Qt.PenStyle.NoPen)
        head.setBrush(QBrush(color))
        head.setZValue(1)
        self._scene.addItem(head)

    def _expand_scene_if_needed(self) -> None:
        rect = self._scene.sceneRect()
        margin = 320.0
        grow = float(self.CANVAS_GROW)
        center = self.mapToScene(self.viewport().rect().center())
        left, top, right, bottom = rect.left(), rect.top(), rect.right(), rect.bottom()
        if center.x() < left + margin:
            left -= grow
        if center.x() > right - margin:
            right += grow
        if center.y() < top + margin:
            top -= grow
        if center.y() > bottom - margin:
            bottom += grow
        expanded = QRectF(left, top, right - left, bottom - top)
        if expanded != rect:
            self._scene.setSceneRect(expanded)

    def _item_at_event(self, event) -> GraphNodeItem | None:
        scene_pos = self.mapToScene(event.pos())
        hit: GraphNodeItem | None = None
        for item in self._node_items:
            if item.shape().contains(item.mapFromScene(scene_pos)):
                hit = item
        return hit

    def _resolve_binding_id(self, node: _NodeLayout) -> str:
        if node.binding_id:
            return node.binding_id
        if node.kind != "fill" or not node.page_name:
            return ""
        cell = node.excel_cell.upper()
        for field in self._import_fields:
            if (
                field.direction == "import"
                and field.page_name == node.page_name
                and field.excel_sheet == node.excel_sheet
                and field.excel_cell.upper() == cell
                and field.id
            ):
                return field.id
        return ""

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        if self._pick_mode:
            event.ignore()
            return
        node_item = self._item_at_event(event)
        if node_item is None:
            event.ignore()
            return
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #ffffff; border: 1px solid #d2d2d7; border-radius: 8px; padding: 4px; }"
            "QMenu::item { padding: 6px 20px; border-radius: 4px; }"
            "QMenu::item:selected { background: #007aff; color: white; }"
        )
        node = node_item.node
        if node.kind == "fill":
            binding_id = self._resolve_binding_id(node)
            if binding_id:
                menu.addAction("添加规则…", lambda bid=binding_id: self.add_rule_requested.emit(bid))
                if self._rules_for_target(binding_id):
                    sub = menu.addMenu("多规则组合")
                    sub.addAction(
                        "AND（全部满足）",
                        lambda bid=binding_id: self.combine_mode_change_requested.emit(bid, "and"),
                    )
                    sub.addAction(
                        "OR（任一满足）",
                        lambda bid=binding_id: self.combine_mode_change_requested.emit(bid, "or"),
                    )
            else:
                act = menu.addAction("添加规则（字段未绑定）")
                act.setEnabled(False)
        elif node.kind == "rule" and node.rule_id:
            rid = node.rule_id
            menu.addAction("编辑规则…", lambda r=rid: self.edit_rule_requested.emit(r))
            menu.addAction("删除规则", lambda r=rid: self.delete_rule_requested.emit(r))
        if not menu.actions():
            event.ignore()
            return
        menu.exec(event.globalPos())
        event.accept()

    def _rules_for_target(self, binding_id: str) -> list[RuleConfig]:
        return [r for r in self._rules if r.enabled and binding_id in r.target_binding_ids]

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if not self._pick_mode and event.button() == Qt.MouseButton.LeftButton:
            node_item = self._item_at_event(event)
            if node_item is not None and node_item.node.kind == "rule" and node_item.node.rule_id:
                self._select_rule(node_item.node.rule_id)
                event.accept()
                return
        if (
            not self._pick_mode
            and event.button() == Qt.MouseButton.LeftButton
            and self._item_at_event(event) is None
        ):
            self._clear_rule_selection()
            self._panning = True
            self._pan_start = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if not self._pick_mode:
            node_item = self._item_at_event(event)
            if node_item is not None and node_item.node.kind == "rule" and node_item.node.rule_id:
                self.edit_rule_requested.emit(node_item.node.rule_id)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._panning:
            delta = event.position() - self._pan_start
            self._pan_start = event.position()
            self.horizontalScrollBar().setValue(int(self.horizontalScrollBar().value() - delta.x()))
            self.verticalScrollBar().setValue(int(self.verticalScrollBar().value() - delta.y()))
            self._expand_scene_if_needed()
            event.accept()
            return
        if not self._pick_mode and not self._panning:
            node_item = self._item_at_event(event)
            if node_item is not None and node_item.node.kind == "rule":
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.setCursor(Qt.CursorShape.OpenHandCursor if self._item_at_event(event) is None else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._panning and event.button() == Qt.MouseButton.LeftButton:
            self._panning = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)
        if self._pick_mode:
            self._refresh_node_styles()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if self._pick_mode:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.finish_target_pick()
                return
            if event.key() == Qt.Key.Key_Escape:
                self.cancel_target_pick()
                return
        super().keyPressEvent(event)

    def _refresh_node_styles(self) -> None:
        for item in self._node_items:
            highlighted = False
            if item.node.kind == "fill":
                binding_id = self._resolve_binding_id(item.node)
                highlighted = bool(binding_id and binding_id in self._highlighted_binding_ids)
            item._apply_style(
                selected=item.isSelected(),
                pick_mode=self._pick_mode,
                highlighted=highlighted,
            )

    def _refresh_selection_styles(self) -> None:
        self._refresh_node_styles()

    def _clear_selection(self) -> None:
        for item in self._node_items:
            item.setSelected(False)

    def _show_status(self, text: str) -> None:
        self._hide_status()
        self._status_item = QGraphicsTextItem(text)
        self._status_item.setDefaultTextColor(QColor(_C_ACCENT))
        self._status_item.setFont(_ui_font(12, bold=True))
        self._status_item.setPos(self.MARGIN, 8)
        self._status_item.setZValue(100)
        self._scene.addItem(self._status_item)

    def _hide_status(self) -> None:
        if self._status_item is not None:
            self._scene.removeItem(self._status_item)
            self._status_item = None

    def wheelEvent(self, event) -> None:  # noqa: N802
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            factor = 1.1 if event.angleDelta().y() > 0 else 1 / 1.1
            current = self._current_scale()
            next_scale = current * factor
            if next_scale < self.MIN_ZOOM or next_scale > self.MAX_ZOOM:
                event.accept()
                return
            self.scale(factor, factor)
            event.accept()
            return
        super().wheelEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not self._content_rect.isNull():
            QTimer.singleShot(0, self._reset_view_to_content)


def _truncate(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"
