from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from .config_model import FieldMapping

RuleCompareOp = Literal["==", "!=", ">", ">=", "<", "<="]

COMPARE_OPERATORS = ("==", "!=", ">=", "<=", ">", "<")

_RULE_PRESETS: dict[str, str] = {
    "enabled": '{是否启用} == "是"',
    "disabled": '{是否启用} != "是"',
}


@dataclass(frozen=True)
class BindingRef:
    binding_id: str
    label: str = ""
    page_name: str = ""


@dataclass(frozen=True)
class CompareNode:
    left: "ValueNode"
    op: RuleCompareOp
    right: "ValueNode"


@dataclass(frozen=True)
class AndNode:
    items: tuple["ExprNode", ...]


@dataclass(frozen=True)
class OrNode:
    items: tuple["ExprNode", ...]


@dataclass(frozen=True)
class BindingRefNode:
    ref: BindingRef


@dataclass(frozen=True)
class LiteralNode:
    value: str


@dataclass(frozen=True)
class EmptyFuncNode:
    ref: BindingRef


@dataclass(frozen=True)
class NotEmptyFuncNode:
    ref: BindingRef


ValueNode = BindingRefNode | LiteralNode | EmptyFuncNode | NotEmptyFuncNode
ExprNode = CompareNode | AndNode | OrNode


def build_condition_expression(field: FieldMapping, op: str, value: str) -> str:
    if op not in COMPARE_OPERATORS:
        raise ValueError(f"不支持的运算符：{op}")
    ref = binding_ref_token(field)
    text = value.strip()
    if text == "":
        return f'{ref} {op} ""'
    if _looks_numeric(text):
        return f"{ref} {op} {text}"
    escaped = text.replace('"', '\\"')
    return f'{ref} {op} "{escaped}"'


def binding_ref_token(field: FieldMapping) -> str:
    if field.id:
        return f"${field.id}"
    label = field.label.strip() or f"{field.excel_sheet}!{field.excel_cell}"
    if field.page_name:
        return f"{{{field.page_name}.{label}}}"
    return f"{{{label}}}"


def _looks_numeric(text: str) -> bool:
    try:
        float(text.replace(",", ""))
        return True
    except ValueError:
        return False


def normalize_rule_expression(expr: str | None) -> str:
    text = "" if expr is None else str(expr).strip()
    if not text:
        return ""
    return _RULE_PRESETS.get(text, text)


def parse_expression(expr: str) -> ExprNode:
    normalized = normalize_rule_expression(expr)
    if not normalized:
        raise ValueError("表达式为空")
    tokens = _tokenize(normalized)
    parser = _Parser(tokens)
    node = parser.parse_or()
    parser.expect_end()
    return node


def extract_referenced_binding_ids(expr: str, import_fields: list[FieldMapping]) -> list[str]:
    if not expr.strip():
        return []
    node = parse_expression(expr)
    refs = _collect_refs(node)
    lookup = _binding_lookup(import_fields)
    result: list[str] = []
    for ref in refs:
        binding = _resolve_ref(ref, lookup)
        if binding and binding.id and binding.id not in result:
            result.append(binding.id)
    return result


def evaluate_expression(
    expr: str,
    binding_values: dict[str, Any],
    import_fields: list[FieldMapping] | None = None,
) -> bool:
    node = parse_expression(expr)
    lookup = _binding_lookup(import_fields) if import_fields else None
    return _eval_node(node, binding_values, lookup)


def rule_preview(expr: str, import_fields: list[FieldMapping], binding_values: dict[str, Any]) -> str:
    normalized = normalize_rule_expression(expr)
    if not normalized:
        return ""
    try:
        node = parse_expression(normalized)
    except ValueError as exc:
        return str(exc)
    lookup = _binding_lookup(import_fields)
    refs = _collect_refs(node)
    parts: list[str] = []
    for ref in refs:
        binding = _resolve_ref(ref, lookup)
        if binding is None:
            return f"未知字段：{ref.label or ref.binding_id or ref.page_name}"
        actual = binding_values.get(binding.id)
        parts.append(f"{_binding_display(binding)}={_strict_str(actual)!r}")
    try:
        matched = _eval_node(node, binding_values, lookup)
    except ValueError as exc:
        return str(exc)
    summary = "，".join(parts) if parts else "（无条件引用）"
    return f"{summary} → {matched}（{normalized}）"


def _binding_display(binding: FieldMapping) -> str:
    label = binding.label.strip()
    if label:
        if binding.page_name:
            return f"{binding.page_name}.{label}"
        return label
    return f"{binding.excel_sheet}!{binding.excel_cell}"


def _strict_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _compare_values(left: Any, right: Any, op: RuleCompareOp) -> bool:
    if op in ("==", "!="):
        left_num = _try_float(left)
        right_num = _try_float(right)
        if left_num is not None and right_num is not None:
            matched = left_num == right_num
        else:
            matched = _strict_str(left) == _strict_str(right)
        return matched if op == "==" else not matched
    left_num = _try_float(left)
    right_num = _try_float(right)
    if left_num is not None and right_num is not None:
        if op == ">":
            return left_num > right_num
        if op == ">=":
            return left_num >= right_num
        if op == "<":
            return left_num < right_num
        return left_num <= right_num
    ls, rs = _strict_str(left), _strict_str(right)
    if op == ">":
        return ls > rs
    if op == ">=":
        return ls >= rs
    if op == "<":
        return ls < rs
    return ls <= rs


def _try_float(value: Any) -> float | None:
    text = _strict_str(value).replace(",", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _field_sheet_cell(field: FieldMapping) -> str:
    return f"{field.excel_sheet}!{field.excel_cell.upper()}"


def _field_lookup_keys(field: FieldMapping) -> list[str]:
    keys: list[str] = []
    label = field.label.strip()
    sheet_cell = _field_sheet_cell(field)
    if label:
        keys.append(label)
        if field.page_name:
            keys.append(f"{field.page_name}.{label}")
    keys.append(sheet_cell)
    if field.page_name:
        keys.append(f"{field.page_name}.{sheet_cell}")
    return keys


def _binding_lookup(import_fields: list[FieldMapping]) -> dict[str, Any]:
    by_id: dict[str, FieldMapping] = {}
    by_token: dict[str, FieldMapping] = {}
    for field in import_fields:
        if field.direction != "import":
            continue
        if field.id:
            by_id[field.id] = field
        for key in _field_lookup_keys(field):
            by_token.setdefault(key, field)
    return {
        "by_id": by_id,  # type: ignore[dict-item]
        "by_token": by_token,  # type: ignore[dict-item]
    }


def _resolve_ref(ref: BindingRef, lookup: dict[str, Any]) -> FieldMapping | None:
    if ref.binding_id:
        return lookup["by_id"].get(ref.binding_id)
    tokens = lookup["by_token"]
    if ref.page_name and ref.label:
        hit = tokens.get(f"{ref.page_name}.{ref.label}")
        if hit is not None:
            return hit
    if ref.label:
        hit = tokens.get(ref.label)
        if hit is not None:
            return hit
    return None


def _collect_refs(node: ExprNode) -> list[BindingRef]:
    if isinstance(node, CompareNode):
        return _collect_value_refs(node.left) + _collect_value_refs(node.right)
    if isinstance(node, (AndNode, OrNode)):
        refs: list[BindingRef] = []
        for item in node.items:
            refs.extend(_collect_refs(item))
        return refs
    return []


def _collect_value_refs(node: ValueNode) -> list[BindingRef]:
    if isinstance(node, (BindingRefNode, EmptyFuncNode, NotEmptyFuncNode)):
        return [node.ref]
    return []


def _eval_node(
    node: ExprNode,
    binding_values: dict[str, Any],
    lookup: dict[str, Any] | None,
) -> bool:
    if isinstance(node, CompareNode):
        left = _eval_value(node.left, binding_values, lookup)
        right = _eval_value(node.right, binding_values, lookup)
        return _compare_values(left, right, node.op)
    if isinstance(node, AndNode):
        return all(_eval_node(item, binding_values, lookup) for item in node.items)
    if isinstance(node, OrNode):
        return any(_eval_node(item, binding_values, lookup) for item in node.items)
    raise ValueError("未知表达式节点")


def _resolve_binding_id(ref: BindingRef, lookup: dict[str, Any] | None) -> str:
    if ref.binding_id:
        return ref.binding_id
    if lookup is None:
        raise ValueError(f"无法解析字段引用：{ref.label or ref.page_name}")
    binding = _resolve_ref(ref, lookup)
    if binding is None or not binding.id:
        key = ref.label or ref.binding_id or ref.page_name
        raise ValueError(f"未知字段：{key}")
    return binding.id


def _eval_value(
    node: ValueNode,
    binding_values: dict[str, Any],
    lookup: dict[str, Any] | None,
) -> Any:
    if isinstance(node, LiteralNode):
        return node.value
    if isinstance(node, BindingRefNode):
        binding_id = _resolve_binding_id(node.ref, lookup)
        return binding_values.get(binding_id)
    if isinstance(node, EmptyFuncNode):
        binding_id = _resolve_binding_id(node.ref, lookup)
        value = binding_values.get(binding_id)
        return _strict_str(value)
    if isinstance(node, NotEmptyFuncNode):
        binding_id = _resolve_binding_id(node.ref, lookup)
        value = binding_values.get(binding_id)
        return _strict_str(value)
    raise ValueError("未知值节点")


def _tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    index = 0
    while index < len(text):
        ch = text[index]
        if ch.isspace():
            index += 1
            continue
        for op in COMPARE_OPERATORS + ("&&", "||"):
            if text.startswith(op, index):
                tokens.append(op)
                index += len(op)
                break
        else:
            if ch in "()":
                tokens.append(ch)
                index += 1
                continue
            if ch in "\"'":
                quote = ch
                index += 1
                start = index
                while index < len(text) and text[index] != quote:
                    index += 1
                if index >= len(text):
                    raise ValueError("字符串缺少结束引号")
                tokens.append(text[start:index])
                index += 1
                continue
            if ch == "{":
                end = text.find("}", index + 1)
                if end < 0:
                    raise ValueError("字段引用缺少 }")
                tokens.append(text[index : end + 1])
                index = end + 1
                continue
            if ch == "$":
                match = re.match(r"\$([0-9a-fA-F]{12})", text[index:])
                if not match:
                    raise ValueError(f"无效的 binding id 引用：{text[index:index + 8]}")
                tokens.append(f"${match.group(1)}")
                index += len(match.group(0))
                continue
            match = re.match(r"[+-]?\d+(?:\.\d+)?", text[index:])
            if match:
                tokens.append(match.group(0))
                index += len(match.group(0))
                continue
            match = re.match(r"[A-Za-z_][A-Za-z0-9_]*", text[index:])
            if match:
                tokens.append(match.group(0))
                index += len(match.group(0))
                continue
            raise ValueError(f"无法解析：{text[index:index + 12]}")
    return tokens


class _Parser:
    def __init__(self, tokens: list[str]) -> None:
        self.tokens = tokens
        self.index = 0

    def parse_or(self) -> ExprNode:
        items = [self.parse_and()]
        while self._peek("||"):
            self._take("||")
            items.append(self.parse_and())
        if len(items) == 1:
            return items[0]
        return OrNode(tuple(items))

    def parse_and(self) -> ExprNode:
        items = [self.parse_compare()]
        while self._peek("&&"):
            self._take("&&")
            items.append(self.parse_compare())
        if len(items) == 1:
            return items[0]
        return AndNode(tuple(items))

    def parse_compare(self) -> ExprNode:
        if self._peek("("):
            self._take("(")
            node = self.parse_or()
            self._take(")")
            return node
        left = self.parse_value()
        for op in COMPARE_OPERATORS:
            if self._peek(op):
                self._take(op)
                right = self.parse_value()
                return CompareNode(left=left, op=op, right=right)  # type: ignore[arg-type]
        if isinstance(left, (EmptyFuncNode, NotEmptyFuncNode)):
            if isinstance(left, EmptyFuncNode):
                return CompareNode(
                    left=BindingRefNode(left.ref),
                    op="==",
                    right=LiteralNode(""),
                )
            return CompareNode(
                left=BindingRefNode(left.ref),
                op="!=",
                right=LiteralNode(""),
            )
        raise ValueError("条件缺少比较运算符（==、!=、>、>=、<、<=）")

    def parse_value(self) -> ValueNode:
        token = self._current()
        if token is None:
            raise ValueError("表达式不完整")
        if token == "empty":
            self.index += 1
            self._take("(")
            ref = self.parse_binding_ref()
            self._take(")")
            return EmptyFuncNode(ref)
        if token == "not_empty":
            self.index += 1
            self._take("(")
            ref = self.parse_binding_ref()
            self._take(")")
            return NotEmptyFuncNode(ref)
        if token.startswith("{") and token.endswith("}"):
            self.index += 1
            return BindingRefNode(self._parse_brace_ref(token[1:-1]))
        if token.startswith("$"):
            self.index += 1
            return BindingRefNode(BindingRef(binding_id=token[1:]))
        self.index += 1
        return LiteralNode(token)

    def parse_binding_ref(self) -> BindingRef:
        token = self._current()
        if token is None:
            raise ValueError("缺少字段引用")
        if token.startswith("{") and token.endswith("}"):
            self.index += 1
            return self._parse_brace_ref(token[1:-1])
        if token.startswith("$"):
            self.index += 1
            return BindingRef(binding_id=token[1:])
        raise ValueError("字段引用必须使用 {label} 或 $binding_id")

    def _parse_brace_ref(self, inner: str) -> BindingRef:
        text = inner.strip()
        if not text:
            raise ValueError("空的字段引用 {}")
        if "." in text:
            page_name, label = text.split(".", 1)
            return BindingRef(binding_id="", page_name=page_name.strip(), label=label.strip())
        return BindingRef(binding_id="", label=text)

    def expect_end(self) -> None:
        if self.index != len(self.tokens):
            raise ValueError(f"表达式有多余内容：{self.tokens[self.index]}")

    def _peek(self, token: str) -> bool:
        return self.index < len(self.tokens) and self.tokens[self.index] == token

    def _take(self, token: str) -> None:
        if not self._peek(token):
            raise ValueError(f"期望 {token}")
        self.index += 1

    def _current(self) -> str | None:
        if self.index >= len(self.tokens):
            return None
        return self.tokens[self.index]


def parse_simple_condition(
    expr: str,
    import_fields: list[FieldMapping],
) -> tuple[FieldMapping, RuleCompareOp, str] | None:
    """Parse a single binding-vs-literal compare (used by rule edit UI)."""
    normalized = normalize_rule_expression(expr)
    if not normalized:
        return None
    try:
        node = parse_expression(normalized)
    except ValueError:
        return None
    if not isinstance(node, CompareNode):
        return None
    if not isinstance(node.right, LiteralNode):
        return None
    lookup = _binding_lookup(import_fields)
    if isinstance(node.left, BindingRefNode):
        binding = _resolve_ref(node.left.ref, lookup)
    elif isinstance(node.left, (EmptyFuncNode, NotEmptyFuncNode)):
        binding = _resolve_ref(node.left.ref, lookup)
    else:
        return None
    if binding is None:
        return None
    return binding, node.op, node.right.value


def resolve_expression_binding_ids(expr: str, import_fields: list[FieldMapping]) -> dict[str, str]:
    lookup = _binding_lookup(import_fields)
    refs = _collect_refs(parse_expression(expr))
    mapping: dict[str, str] = {}
    for ref in refs:
        binding = _resolve_ref(ref, lookup)
        if binding is None:
            key = ref.label or ref.binding_id or ref.page_name
            raise ValueError(f"未知字段：{key}")
        if not binding.id:
            raise ValueError(f"字段缺少 id：{_binding_display(binding)}")
        key = ref.label or ref.binding_id
        if ref.page_name and ref.label:
            key = f"{ref.page_name}.{ref.label}"
        mapping[key] = binding.id
    return mapping
