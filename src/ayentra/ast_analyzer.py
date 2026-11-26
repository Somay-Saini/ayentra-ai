from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class CandidateSuggestion:
    target_name: str
    kind: str
    suggested_expression: str
    rationale: str
    lineno: int
    label: str = "Candidate Suggestion (Requires Developer Approval)"
    severity: str = "medium"
    category: str = "invariant"


@dataclass
class ASTAnalysisResult:
    filepath: str
    explicit_decorator_lines: dict[tuple[str, str], int] = field(default_factory=dict)
    mutated_attributes: dict[str, set[str]] = field(default_factory=dict)
    has_lock_synchronization: dict[str, bool] = field(default_factory=dict)
    suggestions: list[CandidateSuggestion] = field(default_factory=list)


def analyze_source(filepath: str | Path) -> ASTAnalysisResult:
    path = Path(filepath)
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    result = ASTAnalysisResult(filepath=str(path))

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            _analyze_class(node, result)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _analyze_function(node, result, parent_class=None)

    return result


def _extract_invariant_decorators(
    node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
    target_name: str,
    result: ASTAnalysisResult,
) -> set[str]:
    found: set[str] = set()
    for dec in node.decorator_list:
        if isinstance(dec, ast.Call):
            func_name = ""
            if isinstance(dec.func, ast.Name):
                func_name = dec.func.id
            elif isinstance(dec.func, ast.Attribute):
                func_name = dec.func.attr
            if func_name in ("invariant", "transition_invariant") and dec.args:
                first_arg = dec.args[0]
                if isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
                    expr = first_arg.value.strip()
                    result.explicit_decorator_lines[(target_name, expr)] = dec.lineno
                    found.add(expr)
    return found


def _analyze_class(node: ast.ClassDef, result: ASTAnalysisResult) -> None:
    explicit = _extract_invariant_decorators(node, node.name, result)
    attrs_read: set[str] = set()
    attrs_mutated: set[str] = set()
    all_attrs: set[str] = set()
    has_lock = False

    for child in ast.walk(node):
        if isinstance(child, ast.Attribute) and isinstance(child.value, ast.Name) and child.value.id == "self":
            all_attrs.add(child.attr)
            if isinstance(child.ctx, ast.Store):
                attrs_mutated.add(child.attr)
            elif isinstance(child.ctx, ast.Load):
                attrs_read.add(child.attr)
            if "lock" in child.attr.lower() or "semaphore" in child.attr.lower():
                has_lock = True
        elif isinstance(child, (ast.With, ast.AsyncWith)):
            for item in child.items:
                ctx_low = ast.unparse(item.context_expr).lower()
                if any(tok in ctx_low for tok in ("lock", "rlock", "semaphore")):
                    has_lock = True
        elif isinstance(child, ast.Call):
            call_src = ast.unparse(child.func).lower()
            if call_src in {"asyncio.lock", "threading.lock", "threading.rlock", "threading.semaphore", "rlock", "semaphore"}:
                has_lock = True

    result.mutated_attributes[node.name] = attrs_mutated
    result.has_lock_synchronization[node.name] = has_lock

    for method in node.body:
        if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _analyze_function(method, result, parent_class=node.name)

    for attr in sorted(attrs_mutated):
        if attr in {"allocated", "available", "reserved", "stock", "balance", "count"}:
            expr = f"self.{attr} >= 0"
            if not any(expr in e for e in explicit):
                result.suggestions.append(
                    CandidateSuggestion(
                        target_name=node.name,
                        kind="class",
                        suggested_expression=expr,
                        rationale=f"Attribute 'self.{attr}' is mutated across methods; non-negativity guard may apply.",
                        lineno=node.lineno,
                    )
                )

    if "allocated" in all_attrs and "capacity" in all_attrs:
        expr = "self.allocated <= self.capacity"
        if not any(expr in e for e in explicit):
            result.suggestions.append(
                CandidateSuggestion(
                    target_name=node.name,
                    kind="class",
                    suggested_expression=expr,
                    rationale="Detected paired 'allocated' and 'capacity' state attributes.",
                    lineno=node.lineno,
                )
            )

    if {"available", "reserved", "initial_total"}.issubset(all_attrs):
        expr = "self.available + self.reserved == self.initial_total"
        if not any(expr in e for e in explicit):
            result.suggestions.append(
                CandidateSuggestion(
                    target_name=node.name,
                    kind="class",
                    suggested_expression=expr,
                    rationale="Detected conservation triplet ('available', 'reserved', 'initial_total').",
                    lineno=node.lineno,
                )
            )

    rmw_attrs = attrs_read.intersection(attrs_mutated) - {"_lock", "lock"}
    # Exclude attributes only assigned inside __init__ so read-only value objects do not trigger RMW alerts
    runtime_mutated: set[str] = set()
    for method in node.body:
        if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)) and method.name != "__init__":
            for child in ast.walk(method):
                if (
                    isinstance(child, ast.Attribute)
                    and isinstance(child.value, ast.Name)
                    and child.value.id == "self"
                    and isinstance(child.ctx, ast.Store)
                ):
                    runtime_mutated.add(child.attr)
    rmw_attrs = attrs_read.intersection(runtime_mutated) - {"_lock", "lock"}
    has_check_then_act = False
    for method in node.body:
        if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)) and not method.name.startswith("_"):
            for stmt in ast.walk(method):
                if isinstance(stmt, ast.If):
                    reads_self = any(
                        isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "self"
                        for n in ast.walk(stmt.test)
                    )
                    mutates_self = any(
                        isinstance(n, (ast.AugAssign, ast.Assign))
                        and any(
                            isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self"
                            for t in ([n.target] if isinstance(n, ast.AugAssign) else n.targets)
                        )
                        for b in stmt.body
                        for n in ast.walk(b)
                    )
                    if reads_self and mutates_self:
                        has_check_then_act = True
                        break
    if (rmw_attrs or has_check_then_act) and not has_lock:
        detail = sorted(rmw_attrs) if rmw_attrs else ["state"]
        result.suggestions.append(
            CandidateSuggestion(
                target_name=node.name,
                kind="class",
                suggested_expression=f"@invariant(..., check_concurrency=True) on {node.name}",
                rationale=f"Unsynchronized check-then-act / read-modify-write mutations on {detail} without lock synchronization.",
                lineno=node.lineno,
                severity="high",
                category="concurrency",
            )
        )


def _is_sql_interpolation(arg: ast.expr) -> bool:
    sql_keywords = ("select ", "insert ", "update ", "delete ", "drop ", "alter ")
    if isinstance(arg, ast.JoinedStr):
        text = "".join(v.value for v in arg.values if isinstance(v, ast.Constant) and isinstance(v.value, str)).lower()
        return any(kw in text for kw in sql_keywords)
    if isinstance(arg, ast.BinOp) and isinstance(arg.op, (ast.Mod, ast.Add)):
        src = ast.unparse(arg).lower()
        return any(kw in src for kw in sql_keywords)
    if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute) and arg.func.attr == "format":
        src = ast.unparse(arg.func.value).lower()
        return any(kw in src for kw in sql_keywords)
    return False


def _analyze_function(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    result: ASTAnalysisResult,
    parent_class: str | None,
) -> None:
    qualname = f"{parent_class}.{node.name}" if parent_class else node.name
    explicit = _extract_invariant_decorators(node, qualname, result)
    is_async = isinstance(node, ast.AsyncFunctionDef)
    all_params = list(node.args.posonlyargs) + list(node.args.args) + list(node.args.kwonlyargs)
    param_names = {a.arg for a in all_params if a.arg != "self"}
    optional_params: set[str] = set()
    str_params: set[str] = set()
    decimal_params: set[str] = set()
    float_money_params: list[tuple[str, int]] = []
    money_tokens = ("balance", "amount", "price", "fee", "tax", "cost", "revenue", "usd", "eur", "inr")
    for param in all_params:
        if param.arg == "self" or param.annotation is None:
            continue
        ann_src = ast.unparse(param.annotation)
        if "None" in ann_src or "Optional" in ann_src:
            optional_params.add(param.arg)
        if ann_src.strip() == "str" or "str" in ann_src:
            str_params.add(param.arg)
        if "Decimal" in ann_src:
            decimal_params.add(param.arg)
        if ann_src.strip() == "float" and any(tok in param.arg.lower() for tok in money_tokens):
            float_money_params.append((param.arg, param.lineno))

    for d_node in [d for d in list(node.args.defaults) + list(node.args.kw_defaults) if d is not None]:
        if isinstance(d_node, (ast.List, ast.Dict, ast.Set)):
            result.suggestions.append(
                CandidateSuggestion(
                    target_name=qualname,
                    kind="function",
                    suggested_expression="Use default=None with fresh container copy inside function",
                    rationale=f"Mutable default argument ({type(d_node).__name__.lower()}) shared across calls at line {d_node.lineno}.",
                    lineno=d_node.lineno,
                    severity="high",
                    category="state-isolation",
                )
            )

    uses_float_cast = False
    checks_isfinite = False
    has_value_error_handler = False
    checks_isdigit = False
    uses_decimal_or_round = bool(decimal_params)
    decimal_line = node.lineno
    int_cast_params: list[tuple[str, int]] = []
    uuid_cast_params: list[tuple[str, int]] = []
    fromhex_cast_params: list[tuple[str, int]] = []
    validated_uuid_params: set[str] = set()
    validated_fromhex_params: set[str] = set()
    divisors: list[tuple[str, int]] = []
    subscripts: list[tuple[str, str, int]] = []
    checked_pairs: set[tuple[str, str]] = set()
    get_vars: set[str] = set()
    none_checked_params: set[str] = set()
    attr_accesses: list[tuple[str, str, int]] = []
    mass_assignment_nodes: list[tuple[str, int]] = []
    blocking_async_calls: list[tuple[str, int]] = []
    unchecked_parsers: list[tuple[str, str, int]] = []
    sql_injection_lines: list[int] = []
    naive_datetime_lines: list[int] = []

    for child in ast.walk(node):
        if isinstance(child, ast.ExceptHandler):
            if child.type is None:
                has_value_error_handler = True
            elif isinstance(child.type, ast.Name) and child.type.id in {"ValueError", "Exception", "BaseException", "JSONDecodeError", "InvalidOperation"}:
                has_value_error_handler = True
            elif isinstance(child.type, ast.Attribute) and child.type.attr in {"JSONDecodeError", "InvalidOperation"}:
                has_value_error_handler = True
            elif isinstance(child.type, ast.Tuple) and any(
                (isinstance(e, ast.Name) and e.id in {"ValueError", "Exception", "BaseException", "JSONDecodeError", "InvalidOperation"})
                or (isinstance(e, ast.Attribute) and e.attr in {"JSONDecodeError", "InvalidOperation"})
                for e in child.type.elts
            ):
                has_value_error_handler = True
        elif isinstance(child, ast.Call):
            call_src = ast.unparse(child.func)
            if is_async:
                if call_src in {"time.sleep", "threading.Lock", "urllib.request.urlopen"} or call_src.startswith("requests."):
                    blocking_async_calls.append((call_src, child.lineno))
            if isinstance(child.func, ast.Name):
                if child.func.id == "float":
                    uses_float_cast = True
                elif child.func.id == "Decimal":
                    uses_decimal_or_round = True
                    decimal_line = child.lineno
                    if child.args and isinstance(child.args[0], ast.Name) and child.args[0].id in str_params:
                        unchecked_parsers.append(("Decimal", child.args[0].id, child.lineno))
                elif child.func.id == "round" and len(child.args) >= 2:
                    uses_decimal_or_round = True
                    decimal_line = child.lineno
                elif child.func.id == "int" and child.args:
                    first_arg = child.args[0]
                    if isinstance(first_arg, ast.Name) and first_arg.id in str_params:
                        int_cast_params.append((first_arg.id, child.lineno))
                elif child.func.id == "UUID" and (child.args or child.keywords):
                    target_arg = child.args[0] if child.args else (child.keywords[0].value if child.keywords else None)
                    if isinstance(target_arg, ast.Name) and target_arg.id in param_names:
                        uuid_cast_params.append((target_arg.id, child.lineno))
                elif child.func.id == "setattr" and child.args:
                    if isinstance(child.args[0], ast.Name) and child.args[0].id == "self":
                        if len(child.args) >= 2 and not (
                            isinstance(child.args[1], ast.Constant) and isinstance(child.args[1].value, str)
                        ):
                            mass_assignment_nodes.append(("setattr", child.lineno))
            elif isinstance(child.func, ast.Attribute):
                if child.func.attr in {"isfinite", "isnan", "isinf"}:
                    checks_isfinite = True
                elif child.func.attr == "isdigit":
                    checks_isdigit = True
                elif child.func.attr == "quantize":
                    uses_decimal_or_round = True
                    decimal_line = child.lineno
                elif child.func.attr == "get" and isinstance(child.func.value, ast.Name):
                    get_vars.add(child.func.value.id)
                elif child.func.attr == "execute" and child.args and _is_sql_interpolation(child.args[0]):
                    sql_injection_lines.append(child.lineno)
                elif (
                    child.func.attr in {"now", "utcnow"}
                    and isinstance(child.func.value, ast.Name)
                    and child.func.value.id == "datetime"
                    and not child.args
                    and not any(kw.arg == "tz" for kw in child.keywords)
                ):
                    naive_datetime_lines.append(child.lineno)
                elif (
                    child.func.attr == "loads"
                    and isinstance(child.func.value, ast.Name)
                    and child.func.value.id == "json"
                    and child.args
                    and isinstance(child.args[0], ast.Name)
                    and child.args[0].id in str_params
                ):
                    unchecked_parsers.append(("json.loads", child.args[0].id, child.lineno))
                elif (
                    child.func.attr == "fromisoformat"
                    and child.args
                    and isinstance(child.args[0], ast.Name)
                    and child.args[0].id in str_params
                ):
                    unchecked_parsers.append(("datetime.fromisoformat", child.args[0].id, child.lineno))
                elif child.func.attr == "update":
                    val = child.func.value
                    if (
                        isinstance(val, ast.Attribute)
                        and val.attr == "__dict__"
                        and isinstance(val.value, ast.Name)
                        and val.value.id == "self"
                    ):
                        mass_assignment_nodes.append(("__dict__.update", child.lineno))
                elif (
                    child.func.attr == "UUID"
                    and isinstance(child.func.value, ast.Name)
                    and child.func.value.id == "uuid"
                    and (child.args or child.keywords)
                ):
                    target_arg = child.args[0] if child.args else (child.keywords[0].value if child.keywords else None)
                    if isinstance(target_arg, ast.Name) and target_arg.id in param_names:
                        uuid_cast_params.append((target_arg.id, child.lineno))
                elif (
                    child.func.attr == "fromhex"
                    and isinstance(child.func.value, ast.Name)
                    and child.func.value.id in {"bytes", "bytearray"}
                    and (child.args or child.keywords)
                ):
                    target_arg = child.args[0] if child.args else (child.keywords[0].value if child.keywords else None)
                    if isinstance(target_arg, ast.Name) and target_arg.id in param_names:
                        fromhex_cast_params.append((target_arg.id, child.lineno))
        elif isinstance(child, ast.BinOp) and isinstance(child.op, (ast.Div, ast.FloorDiv, ast.Mod)):
            if not isinstance(child.right, ast.Constant):
                divisors.append((ast.unparse(child.right), child.lineno))
        elif isinstance(child, ast.Compare):
            for name_node in ast.walk(child):
                if isinstance(name_node, ast.Name) and name_node.id in param_names:
                    p_id = name_node.id
                    cmp_src = ast.unparse(child)
                    if "len(" in cmp_src and any(k in cmp_src for k in ("32", "36", "37")):
                        validated_uuid_params.add(p_id)
                    if "% 2" in cmp_src:
                        validated_fromhex_params.add(p_id)
            cur = child.left
            for op, comp in zip(child.ops, child.comparators):
                if isinstance(op, (ast.In, ast.NotIn)) and isinstance(comp, ast.Name):
                    checked_pairs.add((comp.id, ast.unparse(cur)))
                elif isinstance(op, (ast.Is, ast.IsNot, ast.Eq, ast.NotEq)):
                    if isinstance(cur, ast.Name) and isinstance(comp, ast.Constant) and comp.value is None:
                        none_checked_params.add(cur.id)
                    elif isinstance(comp, ast.Name) and isinstance(cur, ast.Constant) and cur.value is None:
                        none_checked_params.add(comp.id)
                cur = comp
        elif (
            isinstance(child, ast.Subscript)
            and isinstance(child.ctx, ast.Load)
            and isinstance(child.value, ast.Name)
            and child.value.id in param_names
        ):
            subscripts.append((child.value.id, ast.unparse(child.slice), child.lineno))
        elif (
            isinstance(child, ast.Attribute)
            and isinstance(child.ctx, ast.Load)
            and isinstance(child.value, ast.Name)
            and child.value.id in param_names
        ):
            attr_accesses.append((child.value.id, child.attr, child.lineno))

    # Detect split-commit leaks: mutations on self preceding raise statements without rollback
    split_commit_nodes: list[tuple[str, int, int]] = []
    has_payload_param = any(p in {"payload", "updates", "data", "body"} or "dict" in p.lower() for p in param_names)
    has_transition_dec = any("transition_invariant" in e or "TransactionPolicy" in e for e in explicit)
    if (has_payload_param or has_transition_dec) and parent_class:
        mutations_before_raise: list[tuple[str, int]] = []
        for stmt in node.body:
            if isinstance(stmt, (ast.Assign, ast.AugAssign)):
                targets = [stmt.target] if isinstance(stmt, ast.AugAssign) else stmt.targets
                for t in targets:
                    if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self":
                        mutations_before_raise.append((t.attr, stmt.lineno))
            elif isinstance(stmt, ast.If):
                raises_in_if = [n for n in ast.walk(stmt) if isinstance(n, ast.Raise)]
                if raises_in_if and mutations_before_raise:
                    for attr_m, m_line in mutations_before_raise:
                        if m_line < stmt.lineno:
                            split_commit_nodes.append((attr_m, m_line, raises_in_if[0].lineno))
                    mutations_before_raise.clear()
            elif isinstance(stmt, ast.Raise) and mutations_before_raise:
                for attr_m, m_line in mutations_before_raise:
                    if m_line < stmt.lineno:
                        split_commit_nodes.append((attr_m, m_line, stmt.lineno))
                mutations_before_raise.clear()
            elif isinstance(stmt, ast.Try):
                mutations_before_raise.clear()

    if uses_float_cast and not checks_isfinite:
        expr = "all(math.isfinite(v) for v in result.values())"
        if not any("isfinite" in e for e in explicit):
            result.suggestions.append(
                CandidateSuggestion(
                    target_name=qualname,
                    kind="function",
                    suggested_expression=expr,
                    rationale="Function parses floats with float() without checking math.isfinite() against NaN/Inf.",
                    lineno=node.lineno,
                )
            )

    if uses_decimal_or_round:
        expr = "result >= 0"
        if not any("result >= 0" in e for e in explicit):
            result.suggestions.append(
                CandidateSuggestion(
                    target_name=qualname,
                    kind="function",
                    suggested_expression=expr,
                    rationale="Financial Decimal or round(..., 2) calculation detected; non-negative quantized postcondition may apply.",
                    lineno=decimal_line,
                )
            )

    seen_int_params: set[str] = set()
    if not has_value_error_handler and not checks_isdigit:
        for p_name, int_line in int_cast_params:
            if p_name not in seen_int_params:
                seen_int_params.add(p_name)
                expr = f"len({p_name}.strip()) > 0"
                if not any(expr in e for e in explicit):
                    result.suggestions.append(
                        CandidateSuggestion(
                            target_name=qualname,
                            kind="function",
                            suggested_expression=expr,
                            rationale=f"Function calls int() on string parameter '{p_name}' without validating numeric format or handling ValueError.",
                            lineno=int_line,
                        )
                    )

    seen_uuid_params: set[str] = set()
    if not has_value_error_handler:
        for p_name, uuid_line in uuid_cast_params:
            if p_name not in seen_uuid_params and p_name not in validated_uuid_params:
                seen_uuid_params.add(p_name)
                expr = f"len({p_name}.strip()) in (32, 36)"
                if not any(expr in e for e in explicit):
                    result.suggestions.append(
                        CandidateSuggestion(
                            target_name=qualname,
                            kind="function",
                            suggested_expression=expr,
                            rationale=f"Function calls uuid.UUID() on parameter '{p_name}' without validating UUID format or handling ValueError.",
                            lineno=uuid_line,
                        )
                    )

    seen_fromhex_params: set[str] = set()
    if not has_value_error_handler:
        for p_name, fromhex_line in fromhex_cast_params:
            if p_name not in seen_fromhex_params and p_name not in validated_fromhex_params:
                seen_fromhex_params.add(p_name)
                expr = f"len({p_name}.strip()) % 2 == 0"
                if not any(expr in e for e in explicit):
                    result.suggestions.append(
                        CandidateSuggestion(
                            target_name=qualname,
                            kind="function",
                            suggested_expression=expr,
                            rationale=f"Function calls bytes.fromhex() on parameter '{p_name}' without validating hex format or handling ValueError.",
                            lineno=fromhex_line,
                        )
                    )

    for div_expr, div_line in divisors:
        result.suggestions.append(
            CandidateSuggestion(
                target_name=qualname,
                kind="function",
                suggested_expression=f"{div_expr} != 0",
                rationale=f"Division by '{div_expr}' at line {div_line} without explicit non-zero precondition.",
                lineno=div_line,
            )
        )

    for d_name, k_expr, sub_line in subscripts:
        if (d_name, k_expr) not in checked_pairs and d_name not in get_vars:
            expr = f"{k_expr} in {d_name}"
            if not any(expr in e for e in explicit):
                result.suggestions.append(
                    CandidateSuggestion(
                        target_name=qualname,
                        kind="function",
                        suggested_expression=expr,
                        rationale=f"Unvalidated subscript '{d_name}[{k_expr}]' at line {sub_line} without membership check or .get().",
                        lineno=sub_line,
                    )
                )

    seen_none_params: set[str] = set()
    for p_name, attr_name, attr_line in attr_accesses:
        if p_name in optional_params and p_name not in none_checked_params and p_name not in seen_none_params:
            seen_none_params.add(p_name)
            expr = f"{p_name} is not None"
            if not any(expr in e for e in explicit):
                result.suggestions.append(
                    CandidateSuggestion(
                        target_name=qualname,
                        kind="function",
                        suggested_expression=expr,
                        rationale=f"Unvalidated attribute access '{p_name}.{attr_name}' on optional parameter at line {attr_line} without None check.",
                        lineno=attr_line,
                    )
                )

    for kind_lbl, m_line in mass_assignment_nodes:
        result.suggestions.append(
            CandidateSuggestion(
                target_name=qualname,
                kind="function",
                suggested_expression="payload = {k: v for k, v in payload.items() if k in allowed_keys}",
                rationale=f"Unfiltered mass assignment via {kind_lbl} at line {m_line} on compound payload. Enforce explicit field allowlist.",
                lineno=m_line,
            )
        )

    for attr_name, m_line, r_line in split_commit_nodes:
        result.suggestions.append(
            CandidateSuggestion(
                target_name=qualname,
                kind="function",
                suggested_expression=f"@transition_invariant(..., policy=TransactionPolicy.STRICT_ATOMIC) on {qualname}",
                rationale=f"State mutation on 'self.{attr_name}' at line {m_line} precedes validation exception at line {r_line} without atomic rollback (split-commit leak).",
                lineno=m_line,
                severity="high",
                category="transaction-safety",
            )
        )

    for call_src, b_line in blocking_async_calls:
        result.suggestions.append(
            CandidateSuggestion(
                target_name=qualname,
                kind="function",
                suggested_expression="Replace blocking call with await asyncio.sleep / asyncio.Lock / async client",
                rationale=f"Blocking call '{call_src}' inside async coroutine stalls the event loop at line {b_line}.",
                lineno=b_line,
                severity="high",
                category="async-concurrency",
            )
        )

    for p_name, f_line in float_money_params:
        result.suggestions.append(
            CandidateSuggestion(
                target_name=qualname,
                kind="function",
                suggested_expression=f"isinstance({p_name}, Decimal) and {p_name}.is_finite()",
                rationale=f"Financial parameter '{p_name}' uses binary float at line {f_line}; prefer decimal.Decimal for exact currency math.",
                lineno=f_line,
                severity="high",
                category="financial-precision",
            )
        )

    if not has_value_error_handler:
        seen_parsers: set[tuple[str, str]] = set()
        for fn_lbl, p_name, p_line in unchecked_parsers:
            if (fn_lbl, p_name) not in seen_parsers:
                seen_parsers.add((fn_lbl, p_name))
                result.suggestions.append(
                    CandidateSuggestion(
                        target_name=qualname,
                        kind="function",
                        suggested_expression=f"isinstance({p_name}, str) and len({p_name}.strip()) > 0",
                        rationale=f"Unchecked {fn_lbl}() on string parameter '{p_name}' at line {p_line} without ValueError/decode error handling.",
                        lineno=p_line,
                        severity="medium",
                        category="input-validation",
                    )
                )

    for sql_line in sql_injection_lines:
        result.suggestions.append(
            CandidateSuggestion(
                target_name=qualname,
                kind="function",
                suggested_expression="Use parameterized SQL placeholders instead of dynamic string interpolation",
                rationale=f"Dynamic SQL string interpolation passed to .execute() at line {sql_line}.",
                lineno=sql_line,
                severity="critical",
                category="security",
            )
        )

    for dt_line in naive_datetime_lines:
        result.suggestions.append(
            CandidateSuggestion(
                target_name=qualname,
                kind="function",
                suggested_expression="datetime.now(timezone.utc)",
                rationale=f"Naive datetime call without explicit timezone at line {dt_line}.",
                lineno=dt_line,
                severity="low",
                category="time-safety",
            )
        )
