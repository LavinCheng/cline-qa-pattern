"""Strict, bounded Markdown -> rule IR. No geometry imports, file access or model calls."""
from collections import Counter
from decimal import Decimal
import re


class DocumentError(ValueError):
    """A document-wide problem, or a local error caught at the rule boundary."""

    def __init__(self, code, line=0):
        self.code, self.line = code, line
        super().__init__(code)


_ID = r"[A-Za-z][A-Za-z0-9_.-]{0,31}"
_NAME = r"[A-Za-z][A-Za-z0-9_]{0,15}"
_SIZE = r"(\d{1,7}(?:\.\d{1,6})?)\s*(nm|um|µm|μm|纳米|微米)"
_OP = r"(>=|≥|>|不小于|大于等于|大于|at least|shall be at least|shall be|为|是|=|:)"
_PRED = re.compile(rf"{_OP}\s*{_SIZE}[.。]?$", re.I)
_CMP = r"(>=|≥|>)"
_SYMBOLS = {"∩": "AND", "&": "AND", "∪": "OR", "-": "NOT", "−": "NOT"}
_OPERATORS = {"AND", "OR", "XOR", "NOT"}


def _nm(value, unit):
    n = Decimal(value) * (1 if unit.lower() in ("nm", "纳米") else 1000)
    if n != int(n) or not 1 <= n <= 10000:
        raise DocumentError("UNIT_OR_RANGE")
    return int(n)


def _comparison(operator):
    return ">" if operator in (">", "大于") else ">="


def _ast(text):
    # Mixed operators require parentheses. Never guess the precedence of a PDK dialect.
    tokens = iter(re.findall(r"[A-Za-z0-9_]+|\S", text))
    token = next(tokens, None)
    nodes = 0

    def operand(depth):
        nonlocal token, nodes
        if depth > 16:
            raise DocumentError("LAYER_DEPTH")
        if token == "(":
            token = next(tokens, None)
            value = expression(depth + 1)
            if token != ")":
                raise DocumentError("BAD_LAYER")
        elif token and re.fullmatch(_NAME, token) and token.upper() not in _OPERATORS:
            nodes += 1
            if nodes > 64:
                raise DocumentError("LAYER_SIZE")
            value = token
        else:
            raise DocumentError("BAD_LAYER")
        token = next(tokens, None)
        return value

    def expression(depth):
        nonlocal token
        left = operand(depth)
        previous = None
        while token and token != ")":
            op = _SYMBOLS.get(token, token.upper())
            if op not in _OPERATORS:
                raise DocumentError("BAD_LAYER")
            if previous and (previous != op or op == "NOT"):
                raise DocumentError("AMBIGUOUS_LAYER")
            previous = op
            token = next(tokens, None)
            left = {"op": op, "left": left, "right": operand(depth)}
        return left

    result = expression(0)
    if token is not None:
        raise DocumentError("BAD_LAYER")
    return result


def _expand(ast, definitions):
    # Cap the expanded tree as well as input size. A short chain of aliases can
    # otherwise produce an exponentially large tree.
    count = 0
    layers = set()

    def visit(node, path, depth):
        nonlocal count
        if depth > 16:
            raise DocumentError("LAYER_DEPTH")
        if isinstance(node, str) and node in definitions:
            if node in path:
                raise DocumentError("LAYER_CYCLE")
            return visit(definitions[node]["expr"], path | {node}, depth + 1)
        count += 1
        if count > 127:
            raise DocumentError("LAYER_SIZE")
        if isinstance(node, str):
            layers.add(node)
            return node
        return {"op": node["op"], "left": visit(node["left"], path, depth + 1),
                "right": visit(node["right"], path, depth + 1)}

    return visit(ast, set(), 0), layers


def _measure(head):
    head = " ".join(head.split())
    enclosure = re.fullmatch(rf"({_NAME})\s*对\s*({_NAME})\s*的?最小包围(?:距离)?", head)
    enclosure = enclosure or re.fullmatch(rf"enclosure\(\s*({_NAME})\s*,\s*({_NAME})\s*\)", head, re.I)
    if enclosure:
        return "enclosure", enclosure[1], enclosure[2]
    call = re.fullmatch(r"(width|spacing|space)\s*\((.+)\)", head, re.I)
    reverse = re.fullmatch(r"(?:the\s+)?(?:minimum\s+)?(width|spacing)\s+"
                           r"(?:of|on|between regions of)\s+(.+)", head, re.I)
    direct = re.fullmatch(r"(.+?)\s*的?\s*(?:最小)?(线宽|宽度|间距)", head)
    english = re.fullmatch(r"(.+?)\s+(?:minimum\s+)?(width|spacing)", head, re.I)
    if call or reverse:
        kind, expr = (call or reverse).groups()
    elif direct or english:
        expr, kind = (direct or english).groups()
    else:
        raise DocumentError("UNSUPPORTED")
    return ("width" if kind.lower() in ("width", "线宽", "宽度") else "spacing"), expr, None


def _rule(lines, definitions):
    text, *clauses = lines
    limit = _PRED.search(text)
    if not limit:
        raise DocumentError("NEED_LIMIT")
    head = text[:limit.start()].strip()
    op, number, unit = limit.groups()
    explicit_minimum = re.search(
        r"最小|(?:^(?:the\s+)?|\s)minimum\s+(?:spacing|width)\b", head, re.I)
    if op.lower() in ("shall be", "为", "是", "=", ":") and not explicit_minimum:
        raise DocumentError("AMBIGUOUS")
    measure, layer, inner = _measure(head)
    tree, leaves = _expand(_ast(layer), definitions)
    if inner and (layer in definitions or inner in definitions or inner == layer or
                  inner.upper() in _OPERATORS or not re.fullmatch(_NAME, inner)):
        raise DocumentError("BAD_ENCLOSURE")
    if clauses and measure != "spacing":
        raise DocumentError("BAD_CLAUSE")
    when, tiers, marker = [], [], None
    for clause in clauses:
        condition = re.fullmatch(r"when\s+(.+)", clause, re.I)
        tier = re.fullmatch(rf"tier\s+width\s*(?:>=|≥)\s*{_SIZE}\s*:\s*{_SIZE}", clause, re.I)
        exception = re.fullmatch(rf"except\s+both\s+inside\s+({_NAME})", clause, re.I)
        if condition and not when:
            for part in re.split(r"\s+and\s+", condition[1], flags=re.I):
                atom = re.fullmatch(rf"(width|prl)\s*{_CMP}\s*{_SIZE}", part, re.I)
                if not atom or any(w["metric"] == atom[1].lower() for w in when):
                    raise DocumentError("BAD_WHEN")
                when.append({"metric": atom[1].lower(), "op": _comparison(atom[2]),
                             "valueNm": _nm(atom[3], atom[4])})
        elif tier:
            at = _nm(tier[1], tier[2])
            if len(tiers) >= 8 or (tiers and at <= tiers[-1]["widthNm"]):
                raise DocumentError("BAD_TIER")
            tiers.append({"widthNm": at, "limitNm": _nm(tier[3], tier[4])})
        elif exception and marker is None:
            marker = exception[1]
            if (marker in definitions or marker in leaves or marker.upper() in _OPERATORS
                    or not re.fullmatch(_NAME, marker)):
                raise DocumentError("BAD_MARKER")
        else:
            raise DocumentError("BAD_CLAUSE")
    return {"measure": measure, "expr": tree, "inner": inner, "op": _comparison(op),
            "limitNm": _nm(number, unit), "when": when, "tiers": tiers, "exceptInside": marker}


def parse_document(source: str):
    """Return ordered entries. No unrecognized text is discarded as prose."""
    if len(source.encode("utf-8")) > 4 * 1024 * 1024:
        raise DocumentError("TOO_LARGE")
    definitions, records = {}, []
    grid = None
    current = None
    for line, raw in enumerate(source.removeprefix("\ufeff").splitlines(), 1):
        text = raw.strip()
        if len(raw) > 2048:
            raise DocumentError("LINE_TOO_LONG", line)
        if not text:
            continue
        if raw[0].isspace():
            if current is None:
                raise DocumentError("ORPHAN_CLAUSE", line)
            current["endLine"] = line
            current["lines"].append(text)
            continue

        if re.match(r"^#{1,6}\s+", text):
            if re.search(r"[<>=≥≤]|\d\s*(?:nm|um|µm|μm|纳米|微米)|"
                         r"\b(?:when|tier|except|unless)\b|豁免|除外", text, re.I):
                raise DocumentError("RULE_IN_HEADING", line)
            current = None
            continue
        if re.match(r"^(?:Grid\b|网格)", text, re.I):
            m = re.fullmatch(r"(?:Grid|网格)[:：]\s*(\d{1,5})\s*nm", text, re.I)
            if not m or records or grid is not None or not 1 <= int(m[1]) <= 10000:
                raise DocumentError("BAD_GRID", line)
            grid = int(m[1])
            continue
        if re.match(r"^Layer\b", text, re.I):
            m = re.fullmatch(rf"Layer\s+({_NAME})\s*=\s*(.+)", text, re.I)
            if (not m or records or len(definitions) >= 256 or m[1] in definitions
                    or m[1].upper() in _OPERATORS or not re.fullmatch(_NAME, m[1])):
                raise DocumentError("BAD_DEFINITION", line)
            try:
                definitions[m[1]] = {"sourceLine": line, "expr": _ast(m[2])}
            except DocumentError as error:
                raise DocumentError(error.code, line) from None
            continue

        if re.match(r"^(?:(?:units?|dbu|profile|when|tier|except|unless|if|where)\b|单位|豁免|条件)", text, re.I):
            raise DocumentError("UNRECOGNIZED_LINE", line)
        if text.startswith("|"):
            cols = [c.strip() for c in text.removeprefix("|").removesuffix("|").split("|")]
            if len(cols) != 2:
                raise DocumentError("BAD_TABLE", line)
            if cols in (["ID", "Rule"], ["规则编号", "规则"]) or all(re.fullmatch(r":?-{3,}:?", c) for c in cols):
                current = None
                continue
            rid, body = cols
        else:
            body = re.sub(r"^[-*+]\s+", "", text)
            if body != text and re.match(r"^(?:Layer\s|Grid[:：]|网格[:：])", body, re.I):
                raise DocumentError("BAD_DIRECTIVE", line)
            prefix = re.match(rf"^({_ID})[:：]\s*", body)
            rid = prefix[1] if prefix else f"R{line:04}"
            if prefix:
                body = body[prefix.end():]
            elif body == text:
                # A free-standing line could be an unknown global instruction.
                # Only accept unlabelled lines that are known complete rules.
                try:
                    _rule([body], definitions)
                except DocumentError:
                    raise DocumentError("UNRECOGNIZED_LINE", line) from None
        current = {"id": rid, "sourceLine": line, "endLine": line, "lines": [body]}
        records.append(current)
        if len(records) > 4096:
            raise DocumentError("TOO_MANY", line)
    if not records:
        raise DocumentError("EMPTY")

    # Validate even unreferenced declarations. A missing declaration would
    # otherwise silently change a derived layer to a physical layer.
    for name, definition in definitions.items():
        try:
            _expand(name, definitions)
        except DocumentError as error:
            raise DocumentError(error.code, definition["sourceLine"]) from None

    counts = Counter(r["id"] for r in records)
    used = set(counts)
    for entry in records:
        lines = entry.pop("lines")
        rid = entry["id"]
        if not re.fullmatch(_ID, rid) or counts[rid] > 1:
            entry["error"] = "BAD_ID" if not re.fullmatch(_ID, rid) else "DUPLICATE_ID"
            stem = f'Review{entry["sourceLine"]}'
            alias, suffix = stem, 0
            while alias in used:
                suffix += 1
                alias = f"{stem}_{suffix}"
            used.add(alias)
            entry["id"] = alias
            continue
        try:
            entry["rule"] = _rule(lines, definitions)
        except DocumentError as error:
            entry["error"] = error.code
    return {"gridNm": grid or 1, "entries": records, "definitions": definitions}
