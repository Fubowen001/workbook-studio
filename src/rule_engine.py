from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .bizwar_excel import ExcelBook, CellRef, cast_value
from .config_model import FieldMapping, RuleCombine, RuleConfig
from .rule_expression import evaluate_expression, normalize_rule_expression, rule_preview


@dataclass
class RuleContext:
    bindings_by_id: dict[str, FieldMapping] = field(default_factory=dict)
    binding_values: dict[str, Any] = field(default_factory=dict)
    rules: list[RuleConfig] = field(default_factory=list)
    binding_rule_combine: dict[str, RuleCombine] = field(default_factory=dict)
    import_fields: list[FieldMapping] = field(default_factory=list)


def build_rule_context(
    import_fields: list[FieldMapping],
    rules: list[RuleConfig],
    binding_rule_combine: dict[str, str],
    book: ExcelBook,
) -> RuleContext:
    bindings_by_id = {
        item.id: item
        for item in import_fields
        if item.direction == "import" and item.id
    }
    binding_values: dict[str, Any] = {}
    for binding_id, binding in bindings_by_id.items():
        raw = book.read_cell(CellRef(binding.excel_sheet, binding.excel_cell))
        if raw in (None, "") and binding.default is not None:
            raw = binding.default
        binding_values[binding_id] = cast_value(raw, binding.cast)
    combine: dict[str, RuleCombine] = {}
    for binding_id, mode in binding_rule_combine.items():
        if mode in ("and", "or"):
            combine[binding_id] = mode  # type: ignore[assignment]
    return RuleContext(
        bindings_by_id=bindings_by_id,
        binding_values=binding_values,
        rules=list(rules),
        binding_rule_combine=combine,
        import_fields=list(import_fields),
    )


def rules_affecting_binding(binding_id: str, rules: list[RuleConfig]) -> list[RuleConfig]:
    return [
        rule
        for rule in rules
        if rule.enabled and rule.type == "visibility" and binding_id in rule.target_binding_ids
    ]


def rule_allows_execute(rule: RuleConfig, ctx: RuleContext) -> bool:
    expr = normalize_rule_expression(rule.expression)
    matched = evaluate_expression(expr, ctx.binding_values, ctx.import_fields)
    if rule.effect == "execute":
        return matched
    return not matched


def should_execute_binding(binding_id: str, ctx: RuleContext) -> tuple[bool, str]:
    applicable = rules_affecting_binding(binding_id, ctx.rules)
    if not applicable:
        return True, ""
    combine = ctx.binding_rule_combine.get(binding_id, "and")
    outcomes: list[tuple[bool, RuleConfig, str]] = []
    for rule in applicable:
        try:
            allows = rule_allows_execute(rule, ctx)
            block_reason = rule_block_reason(rule, ctx) if not allows else ""
        except ValueError as exc:
            return False, str(exc)
        outcomes.append((allows, rule, block_reason))
    if combine == "or":
        if any(item[0] for item in outcomes):
            return True, ""
        reasons = [item[2] for item in outcomes if item[2]]
        if reasons:
            return False, reasons[0]
        failed = "；".join(
            f"「{rule.name or rule.id}」({rule.expression})"
            for allowed, rule, _reason in outcomes
            if not allowed
        )
        return False, f"规则 OR 均未满足：{failed}"
    for allowed, rule, block_reason in outcomes:
        if not allowed:
            if block_reason:
                return False, block_reason
            preview = rule_preview(rule.expression, ctx.import_fields, ctx.binding_values)
            return False, f"规则「{rule.name or rule.id}」未满足：{preview or rule.expression}"
    return True, ""


def preview_rule_expression(
    expression: str,
    import_fields: list[FieldMapping],
    book: ExcelBook | None,
) -> str:
    if not expression.strip():
        return ""
    if book is None:
        binding_values = {field.id: None for field in import_fields if field.id}
        return rule_preview(expression, import_fields, binding_values)
    ctx = build_rule_context(import_fields, [], {}, book)
    return rule_preview(expression, import_fields, ctx.binding_values)


def resolve_binding_id_for_cell(
    import_fields: list[FieldMapping],
    page_name: str,
    excel_sheet: str,
    excel_cell: str,
) -> str | None:
    cell_key = excel_cell.upper()
    for field in import_fields:
        if (
            field.direction == "import"
            and field.page_name == page_name
            and field.excel_sheet == excel_sheet
            and field.excel_cell.upper() == cell_key
            and field.id
        ):
            return field.id
    return None


def resolve_binding_id_for_step(
    import_fields: list[FieldMapping],
    *,
    page_name: str,
    excel_sheet: str,
    excel_cell: str,
    web: str = "",
) -> str | None:
    binding_id = resolve_binding_id_for_cell(
        import_fields,
        page_name,
        excel_sheet,
        excel_cell,
    )
    if binding_id:
        return binding_id
    selector = web.strip()
    if not selector:
        return None
    for field in import_fields:
        if (
            field.direction == "import"
            and field.page_name == page_name
            and field.web.strip() == selector
            and field.id
        ):
            return field.id
    return None


def rule_block_reason(rule: RuleConfig, ctx: RuleContext) -> str:
    expr = normalize_rule_expression(rule.expression)
    try:
        matched = evaluate_expression(expr, ctx.binding_values, ctx.import_fields)
    except ValueError as exc:
        raise ValueError(f"规则「{rule.name or rule.id}」求值失败：{exc}") from exc
    name = rule.name or rule.expression or rule.id
    if rule.effect == "skip" and matched:
        preview = rule_preview(rule.expression, ctx.import_fields, ctx.binding_values)
        detail = f"（{preview}）" if preview else ""
        return f"规则「{name}」要求跳过{detail}"
    if rule.effect == "execute" and not matched:
        preview = rule_preview(rule.expression, ctx.import_fields, ctx.binding_values)
        return f"规则「{name}」未满足：{preview or expr}"
    return ""
