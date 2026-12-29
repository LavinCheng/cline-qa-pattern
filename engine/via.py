"""GF180MCU Vn.3: one reviewed rule profile. Local geometry, no DRC."""
import json
import re
from collections import Counter

import klayout.db as db

# Source contract: reject changed values/qualifiers rather than silently reuse
# the approved coverage matrix. Evidence IDs and order may be permuted.
CLAUSES = {
    "base1": ("第 1 层，每一侧至少包围 0 nm。", {"levels":[1], "minNm":0}),
    "baseN": ("第 2 至 5 层，每一侧至少包围 10 nm。", {"levels":[2,3,4,5], "minNm":10}),
    "end": ("线宽小于 340 nm 时，线端包围至少 60 nm。", {"widthLtNm":340, "minNm":60}),
    "adjacent": ("任意一侧包围小于 40 nm 时，与它相邻的两侧各至少包围 60 nm。",
                 {"triggerLtNm":40, "minNm":60, "quantifier":"both_adjacent"}),
    "exception": ("长度小于 280 nm 的金属支路免除线端要求。", {"lengthLtNm":280, "scope":"end"}),
    "advice": ("所有方向建议留出 120 nm 以减小电阻波动，仅作推荐。", {"minNm":120, "mandatory":False}),
}


def compile_rule(source, bindings, fail):
    lines = [(i, t.strip()) for i,t in enumerate(source.splitlines(),1) if t.strip()]
    for i, expected in enumerate(["# GF180MCU Vn.3","Grid: 5 nm","Via: 260 nm"]):
        if i>=len(lines) or lines[i][1]!=expected:
            raise fail("VIA_HEADER",lines[i][0] if i<len(lines) else 0)
    facts, ids = {}, set()
    for line, text in lines[3:]:
        match = re.fullmatch(r"- (E[1-6])\. (.+)",text)
        if not match or match[1] in ids:
            raise fail("VIA_EVIDENCE",line)
        role = next((k for k,(clause,_) in CLAUSES.items() if clause==match[2]),None)
        if not role or role in facts:
            raise fail("VIA_UNREVIEWED",line)
        ids.add(match[1])
        facts[role] = dict(CLAUSES[role][1], evidence=match[1], sourceLine=line)
    if set(facts)!=set(CLAUSES):
        raise fail("VIA_MISSING")
    if bindings is not None:
        if not isinstance(bindings,dict) or set(bindings)!=set(facts):
            raise fail("VIA_BINDINGS")
        for key,fact in facts.items():
            if bindings[key]!=fact["evidence"]:
                raise fail("VIA_ROLE_CONFLICT",fact["sourceLine"])
    layers = [f"{kind}{n}" for n in range(1,6) for kind in ("M","V")]
    rule = dict(id="Vn.3",sourceLine=lines[0][0],measure="via_enclosure",layers=layers,
                viaNm=260,clauses=facts,interpretation="checked_prediction" if bindings is not None else "reviewed_profile",
                assumptions=["Manhattan single via", "Branch length measured from T junction to tip",
                             "Local width at tip", "Other rules out of scope"])
    return dict(version=2,source="rules.md",gridNm=5,dbuNm=1,
                layerMap={name:[i+1,0] for i,name in enumerate(layers)},rules=[rule])


# p = (left, bottom, right, top, branch length). Right is the tip.
# Each specimen has independently specified expected labels. Changing an
# exception must not disable the separate adjacent-side requirement.
def pairs(n):
    base = 0 if n==1 else 10
    def shape(b=60,r=60,t=120,l=120,branch=0):
        return (l,b,r,t,branch)
    yield "BASE",shape(b=base),shape(b=base-5),["base"]
    yield "ADJ_TIP",shape(b=35),shape(b=35,r=55),["adjacent"]
    yield "ADJ_BACK",shape(b=35,l=60),shape(b=35,l=55),["adjacent"]
    yield "TRIGGER",shape(b=40,r=55),shape(b=35,r=55),["adjacent"]
    yield "ABOVE",shape(b=45,r=55),shape(b=35,r=55),["adjacent"]
    yield "CORNER",shape(b=60,r=35),shape(b=55,r=35),["adjacent"]
    yield "OPPOSITE",shape(b=35,t=35),shape(b=35,t=35,r=55),["adjacent","end"]
    yield "WIDTH",shape(b=40,t=40,r=55),shape(b=35,t=40,r=55),["adjacent","end"]
    yield "WIDE",shape(b=45,t=40,r=55),shape(b=35,t=40,r=55),["adjacent","end"]
    yield "NARROW",shape(b=35,t=40),shape(b=35,t=40,r=55),["adjacent","end"]
    for length in (275,280,285):
        yield f"T{length}",shape(b=35,t=40,branch=length),shape(b=35,t=40,r=55,branch=length),(
            ["adjacent"] if length<280 else ["adjacent","end"])
    yield "ADVICE",shape(b=115,r=120),shape(b=35,r=55),["adjacent"]


def plan_rule(doc):
    rule=doc["rules"][0]
    size=rule["viaNm"]
    cases=[]
    for n in range(1,6):
        for scenario,good,bad,expected in pairs(n):
            for axis in ("X","Y"):
                for intent,dims in (("GOOD",good),("BAD",bad)):
                    left,bottom,right,top,branch=dims
                    metal,via=f"M{n}",f"V{n}"
                    junction=size+right-branch if branch else -left
                    boxes=[[via,0,0,size,size],[metal,junction,-bottom,size+right,size+top]]
                    if branch:
                        boxes.append([metal,-left,-bottom-200,junction,size+top+200])
                    side = {"BASE":"bottom","ADJ_BACK":"left","TRIGGER":"bottom","ABOVE":"bottom",
                            "CORNER":"bottom","WIDTH":"bottom","WIDE":"bottom","ADVICE":"bottom"}.get(scenario,"right")
                    a,b = {"right":([size,size//2],[size+right,size//2]),
                           "left":([0,size//2],[-left,size//2]),
                           "bottom":([size//2,0],[size//2,-bottom])}[side]
                    if axis=="Y":
                        boxes=[[layer,y,x,v,u] for layer,x,y,u,v in boxes]
                        a,b=a[::-1],b[::-1]
                    cases.append(dict(cell=f"V{n}_{scenario}_{axis}_{intent}",ruleId="Vn.3",
                        level=n,scenario=scenario,axis=axis,intent=intent,boxes=boxes,
                        targetNm={"bottom":bottom,"right":right,"left":left}[side],ruler=a+b,
                        marginsNm=[left,bottom,right,top],branchNm=branch,
                        expectedCauses=expected if intent=="BAD" else []))
    return dict(version=2,dbuNm=1,gridNm=doc["gridNm"],layerMap=doc["layerMap"],cases=cases)


def classify(facts,n,margins,width,branch):
    # Independent evaluation from observed local dimensions, not cell names.
    base=facts["base1"] if n in facts["base1"]["levels"] else facts["baseN"]
    adjacent=facts["adjacent"]
    end=facts["end"]
    triggered=[i for i,m in enumerate(margins) if m<adjacent["triggerLtNm"]]
    required=sorted({(i+d)%4 for i in triggered for d in (-1,1)})
    short=0<branch<facts["exception"]["lengthLtNm"]
    narrow=width<end["widthLtNm"]
    causes=[]
    if min(margins)<base["minNm"]:
        causes.append("base")
    if any(margins[i]<adjacent["minNm"] for i in required):
        causes.append("adjacent")
    ends=[2] if branch else [0,2]
    if narrow and not short and any(margins[i]<end["minNm"] for i in ends):
        causes.append("end")
    return dict(widthNm=width,shortBranch=short,endApplies=narrow and not short,
                triggerSides=triggered,requiredSides=required,causes=causes,
                meetsAdvice=min(margins)>=facts["advice"]["minNm"])


def verify(doc,pattern,path,fail):
    """Read GDS back. Geometry consistency only, no deck or DRC calls."""
    def require(ok):
        if not ok:
            raise fail("VIA_GEOMETRY")
    layout=db.Layout()
    layout.read(str(path))
    top=layout.top_cell()
    require(abs(layout.dbu-0.001)<1e-12 and top and top.name=="QA_TOP")
    cases=pattern["cases"]
    expected=plan_rule(doc)
    require(cases==expected["cases"] and pattern["layerMap"]==doc["layerMap"])
    require(Counter(inst.cell.name for inst in top.each_inst())==Counter(c["cell"] for c in cases))
    require(layout.cells()==len(cases)+1)
    rule=doc["rules"][0]
    size=rule["viaNm"]
    indices={layout.find_layer(*pair):name for name,pair in doc["layerMap"].items()}
    require(set(indices)==set(layout.layer_indices()))
    for c in cases:
        cell=layout.cell(c["cell"])
        raw=[]
        for idx,name in indices.items():
            for shape in cell.shapes(idx).each():
                require(shape.is_box())
                box=shape.box
                raw.append([name,box.left,box.bottom,box.right,box.top])
        require(sorted(raw)==sorted(c["boxes"]))
        require(all(v%doc["gridNm"]==0 for _,*b in raw for v in b))
        if c["axis"]=="Y":
            raw=[[name,y,x,v,u] for name,x,y,u,v in raw]
        n=c["level"]
        require([f"V{n}",0,0,size,size] in raw)
        bars=sorted([b for layer,*b in raw if layer==f"M{n}"],key=lambda b:b[2])
        x,y,r,t=bars[-1]
        branch=0
        if len(bars)==2:
            a,b,d,e=bars[0]
            require(d==x and b<y<t<e and x<size)
            branch=r-x
            x=a
        margins=[-x,-y,r-size,t-size]
        require(margins==c["marginsNm"] and branch==c["branchNm"])
        observed=classify(rule["clauses"],n,margins,t-y,branch)
        require(observed["causes"]==c["expectedCauses"])
        require(bool(observed["causes"])==(c["intent"]=="BAD"))
        c["observed"]=observed
    pattern["coverage"]=dict(verifiedCells=len(cases),levels=5,axes=["X","Y"],
        isolatedEnd=False,reason="260 + 2 * 40 = 340: narrow forces the adjacent-side condition")
