"""Compile a bounded Markdown rule dialect into editable JSON and GDS. No deck required."""
import hashlib
import json
import os
import re
import shutil
import stat
import uuid
import sys
from decimal import Decimal
from pathlib import Path

import klayout.db as db

if __package__:
    from . import via
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import via

ALIAS = r"[A-Za-z][A-Za-z0-9_]{0,15}"
TERM = rf"(?:{ALIAS}|\(\s*{ALIAS}\s*(?:\bAND\b|∩|&)\s*{ALIAS}\s*\)\s*(?:NOT\b|[-−])\s*{ALIAS})"
METRIC = r"(?:最小)?(?:线宽|宽度|间距)|(?:minimum\s+)?(?:width|spacing)"
PRED = r"\s*(>=|≥|>|不小于|大于等于|大于|at least|shall be at least|shall be|为|是|=|:)\s*(\d{1,7}(?:\.\d{1,6})?)\s*(nm|um|µm|μm|纳米|微米)[.。]?"
LABEL = r"[A-Za-z][A-Za-z0-9_.-]{0,15}"


class RuleError(ValueError):
    def __init__(self, code, line=0):
        self.code, self.line = code, line
        super().__init__(code)


def nm(value, unit, line):
    size = Decimal(value) * (1 if unit.lower() in ("nm", "纳米") else 1000)
    if size != int(size) or not 1 <= size <= 10000:
        raise RuleError("UNIT_OR_RANGE", line)
    return int(size)


def parse_one(text, line, rid, grid):
    constraint = re.search(PRED + "$", text, re.I)
    if not constraint:
        raise RuleError("NEED_LIMIT", line)
    op, value, unit = constraint.groups()
    head = text[:constraint.start()].strip()
    if op.lower() in ("shall be", "为", "是", "=", ":") and not re.search("最小|minimum", head, re.I):
        raise RuleError("AMBIGUOUS", line)
    limit = nm(value, unit, line)
    op = ">" if op in (">", "大于") else ">="
    first = (limit // grid + 1 if op == ">" else (limit + grid - 1) // grid) * grid
    if first <= grid:
        raise RuleError("NO_POSITIVE_BAD", line)
    enclosure = re.fullmatch(rf"({ALIAS})\s*对\s*({ALIAS})\s*的?最小包围(?:距离)?", head)
    direct = re.fullmatch(rf"({TERM})\s*的?\s*({METRIC})", head, re.I)
    reverse = re.fullmatch(rf"(?:the\s+)?({METRIC})\s+(?:of|on|between regions of)\s+({TERM})", head, re.I)
    call = re.fullmatch(rf"(width|spacing|space)\(\s*({TERM})\s*\)", head, re.I)
    if enclosure:
        layers, measure = list(enclosure.groups()), "enclosure"
    elif direct or reverse or call:
        expr, kind = direct.groups() if direct else (reverse or call).groups()[::-1]
        measure = "spacing" if re.search("间距|spacing|space", kind, re.I) else "width"
        layers = re.findall(ALIAS, re.sub(r"\b(?:AND|NOT)\b", " ", expr, flags=re.I))
    else:
        raise RuleError("UNSUPPORTED", line)
    if len(set(layers)) != len(layers) or any(x.upper() in ("AND", "NOT", "OR") for x in layers):
        raise RuleError("BAD_LAYER", line)
    return dict(id=rid, sourceLine=line, layers=layers, measure=measure, op=op, limitNm=limit,
                geometry="difference_of_intersection" if len(layers)==3 else "direct", firstGoodNm=first)


def parse(source, bindings=None):
    if source.lstrip().startswith("# GF180MCU Vn.3"):
        return via.compile_rule(source, bindings, RuleError)
    if bindings is not None:
        raise RuleError("VIA_HEADER")
    grid, rules, seen, header = 1, [], set(), False
    for line, raw in enumerate(source.splitlines(), 1):
        text = raw.strip()
        if len(text) > 1024:
            raise RuleError("LINE_TOO_LONG", line)
        if not text:
            continue
        if re.match(r"^#{1,6}\s+", text):
            if re.search(r"[<>=≥≤]|\d\s*(?:nm|um|µm|μm|纳米|微米)", text, re.I):
                raise RuleError("RULE_IN_HEADING", line)
            continue
        config = re.fullmatch(r"(?:Grid|网格)[:：]\s*(\d{1,5})\s*nm", text, re.I)
        if config:
            if rules or header:
                raise RuleError("BAD_GRID", line)
            grid, header = nm(config[1], "nm", line), True
            continue
        if text.startswith("|"):
            cols = [c.strip() for c in text.strip("|").split("|")]
            if len(cols) != 2:
                raise RuleError("BAD_TABLE", line)
            if cols in (["ID","Rule"],["规则编号","规则"]) or all(re.fullmatch(r":?-{3,}:?", c) for c in cols):
                continue
            rid, text = cols
        else:
            text = re.sub(r"^[-*+]\s+", "", text)
            prefix = re.match(rf"^({LABEL})[:：]\s*", text)
            rid = prefix[1] if prefix else f"R{line:04}"
            if prefix:
                text = text[prefix.end():]
        if not re.fullmatch(LABEL, rid) or rid in seen:
            raise RuleError("BAD_ID", line)
        seen.add(rid)
        rules.append(parse_one(text, line, rid, grid))
        if len(rules)>200:
            raise RuleError("TOO_MANY", line)
    if not rules:
        raise RuleError("EMPTY")
    # Stable alias mapping per batch, with no real process layer numbers.
    names = sorted({name for rule in rules for name in rule["layers"]})
    return dict(version=1, gridNm=grid, dbuNm=1, source="rules.md",
                sourceSha256=hashlib.sha256(source.encode()).hexdigest(),
                layerMap={name:[i,0] for i,name in enumerate(names,1)}, rules=rules)


def construct(rule, n):
    layers = rule["layers"]
    size = rule["firstGoodNm"] * 2
    height = 2 * size
    if rule["measure"] == "enclosure":
        return [[layers[0],0,0,n+2*size,3*size], [layers[1],n,size,n+size,2*size]]
    boxes = []
    def strip(x, width, mirror=False):
        if len(layers)==1:
            boxes.append([layers[0],x,0,x+width,height])
            return
        # Overlap extends to the outside. C removes the extra strip away from the gap.
        a,b,c = layers
        pad = size//2
        left,right = (x,x+width+pad) if mirror else (x-pad,x+width)
        cut = (x+width,right) if mirror else (left,x)
        boxes.extend([[a,left,0,right,height],[b,left,-pad,right,height+pad],[c,cut[0],-pad,cut[1],height+pad]])
    if rule["measure"]=="width":
        strip(0,n)
    else:
        strip(0,size)
        strip(size+n,size,True)
    return boxes


def plan(doc):
    if doc.get("version")==2:
        return via.plan_rule(doc)
    cases = []
    for rule in doc["rules"]:
        first, grid = rule["firstGoodNm"], doc["gridNm"]
        for label,n in [("GOOD",first),("BAD",first-grid),("GOOD_PLUS",first+grid)]:
            boxes = construct(rule,n)
            for axis in ("X","Y"):
                oriented = boxes if axis=="X" else [[l,b,x,t,r] for l,x,b,r,t in boxes]
                cases.append(dict(cell=f'{rule["id"]}_{label}_{axis}', ruleId=rule["id"], axis=axis,
                                  intent="BAD" if label=="BAD" else "GOOD", targetNm=n, boxes=oriented))
    return dict(version=1, dbuNm=1, gridNm=doc["gridNm"], layerMap=doc["layerMap"], cases=cases)


def write_gds(pattern, path):
    layout = db.Layout()
    layout.dbu = pattern["dbuNm"]/1000
    top = layout.create_cell("QA_TOP")
    pitch = max(max(abs(v) for v in box[1:]) for case in pattern["cases"] for box in case["boxes"])*3
    for i,case in enumerate(pattern["cases"]):
        cell = layout.create_cell(case["cell"])
        for layer,*coords in case["boxes"]:
            cell.shapes(layout.layer(*pattern["layerMap"][layer])).insert(db.Box(*coords))
        top.insert(db.CellInstArray(cell.cell_index(),db.Trans((i%6)*pitch,-(i//6)*pitch)))
    layout.write(str(path))


def generate(work, out, bindings=None):
    try:
        with os.fdopen(os.open(work/"rules.md",os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                raise RuleError("BAD_FILE")
            raw = f.read(262145)
    except OSError:
        raise RuleError("BAD_FILE") from None
    if len(raw)>262144:
        raise RuleError("BAD_FILE")
    try:
        doc = parse(raw.decode("utf-8-sig"), bindings)
    except UnicodeError:
        raise RuleError("BAD_FILE") from None
    doc["sourceSha256"]=hashlib.sha256(raw).hexdigest()
    job = uuid.uuid4().hex
    temp = out/("."+job)
    temp.mkdir(parents=True,mode=0o700)
    try:
        rules,patterns = temp/"rule.json",temp/"pattern.json"
        rules.write_text(json.dumps(doc,indent=2))
        plan_doc = plan(json.loads(rules.read_text()))
        patterns.write_text(json.dumps(plan_doc,indent=2))
        write_gds(json.loads(patterns.read_text()),temp/"pattern.gds")
        if doc["version"]==2:
            audited=json.loads(patterns.read_text())
            via.verify(json.loads(rules.read_text()),audited,temp/"pattern.gds",RuleError)
            patterns.write_text(json.dumps(audited,indent=2))
        temp.rename(out/job)
    except BaseException:
        shutil.rmtree(temp,ignore_errors=True)
        raise
    good=sum(c["intent"]=="GOOD" for c in plan_doc["cases"])
    return dict(status="GENERATED",job=job,rules=len(doc["rules"]),good=good,
                bad=len(plan_doc["cases"])-good,profile="vn3" if doc["version"]==2 else "standard")


if __name__=="__main__":
    try:
        print(json.dumps(generate(Path.cwd(),Path(os.environ["QA_OUTPUT_DIR"]),json.loads(sys.argv[1]) if len(sys.argv)>1 else None)))
    except RuleError as error:
        print(json.dumps(dict(status="NEEDS_REVIEW",error=error.code,line=error.line)))
