"use client";
import { useId, useState } from "react";
import {
	Layers3,
	FolderOpen,
	FileText,
	ArrowRight,
	Play,
	Loader2,
	Cpu,
} from "lucide-react";
import { desktopClient } from "@/lib/desktop-client";
import s from "./view.module.css";

type LegacyRule = {
	id: string;
	sourceLine: number;
	measure: "width" | "spacing" | "enclosure" | "via_enclosure";
	layers: string[];
	limitNm?: number;
	interpretation?: string;
	firstGoodNm?: number;
	op?: string;
};
type LegacyCell = {
	cell: string;
	ruleId: string;
	intent: "GOOD" | "BAD";
	axis: string;
	targetNm: number;
	level?: number;
	scenario?: string;
	ruler?: [number, number, number, number];
	branchNm?: number;
	observed?: {
		widthNm: number;
		shortBranch: boolean;
		endApplies: boolean;
		causes: string[];
		meetsAdvice: boolean;
	};
	boxes: [string, number, number, number, number][];
};
type LegacyBatch = {
	mode?: undefined;
	job: string;
	gridNm: number;
	rules: LegacyRule[];
	cases: LegacyCell[];
};

type ExprNode =
	| string
	| { op: "AND" | "OR" | "NOT" | "XOR"; left: ExprNode; right: ExprNode };
type BatchIntent = "GOOD" | "BAD" | "INACTIVE" | "EXEMPT";
type BatchRuleEntry =
	| {
			ordinal: number;
			id: string;
			sourceLine: number;
			endLine: number;
			status: "COMPILED";
			dir: string;
			measure: "spacing" | "width" | "enclosure";
			goals: number;
			controls: number;
			families: number;
			cases: number;
			good: number;
			bad: number;
			exempt: number;
			inactive: number;
	  }
	| {
			ordinal: number;
			id: string;
			sourceLine: number;
			endLine: number;
			status: "NEEDS_REVIEW";
			error: string;
	  };
type BatchControl = {
	kind:
		| "boundary"
		| "width"
		| "prl"
		| "tier"
		| "exception_left"
		| "exception_right";
	a: string;
	b: string;
};
type BatchCase = {
	cell: string;
	axis: "X" | "Y";
	pivot: string;
	goals: string[];
	boxes: [string, number, number, number, number][];
	intent: BatchIntent;
	limitNm: number;
	targetNm: number;
	widthNm: number;
	prlNm: number;
	marker: "none" | "left" | "right" | "both";
};
type BatchEvidence = {
	cell: string;
	intent: BatchIntent;
	targetNm: number;
	limitNm: number;
	widthNm?: number;
	prlNm?: number;
	marker?: "none" | "left" | "right" | "both";
	marginsNm?: [number, number, number, number];
};
type CompiledRuleDetail = {
	id: string;
	sourceLine: number;
	endLine: number;
	rule: {
		measure: "spacing" | "width" | "enclosure";
		expr: ExprNode;
		inner: string | null;
		op: ">=" | ">";
		limitNm: number;
		when: { metric: "width" | "prl"; op: ">=" | ">"; valueNm: number }[];
		tiers: { widthNm: number; limitNm: number }[];
		exceptInside: string | null;
	};
	layers: string[];
	pivots: string[];
	goals: {
		key: string;
		purpose: string;
		widthNm: number;
		prlNm: number;
		limitNm: number;
		targetNm: number;
		intent: BatchIntent;
		marker: string;
	}[];
	controls: BatchControl[];
	cases: BatchCase[];
	evidence: BatchEvidence[];
};
type CompilerBatch = {
	mode: "batch";
	job: string;
	source?: string;
	status: "GENERATED" | "PARTIAL" | "NEEDS_REVIEW";
	gridNm: number;
	summary: {
		total: number;
		compiled: number;
		review: number;
		cases: number;
		good: number;
		bad: number;
		exempt: number;
		inactive: number;
	};
	layerMap: Record<string, [number, number]>;
	rules: BatchRuleEntry[];
	details: Record<number, CompiledRuleDetail>;
};
type AnyBatch = LegacyBatch | CompilerBatch;

const scenarios: Record<string, string> = {
	BASE: "基础包围",
	ADJ_TIP: "相邻边 · 前端",
	ADJ_BACK: "相邻边 · 后端",
	TRIGGER: "40 nm 触发边界",
	ABOVE: "超过触发值",
	CORNER: "相邻边 · 转角",
	OPPOSITE: "两侧同时触发",
	WIDTH: "340 nm 线宽边界",
	WIDE: "宽线对照",
	NARROW: "窄线端部",
	T275: "短支路 · 275 nm",
	T280: "支路边界 · 280 nm",
	T285: "长支路 · 285 nm",
	ADVICE: "120 nm 建议值",
};
const reasons: Record<string, string> = {
	base: "基础包围",
	adjacent: "相邻边",
	end: "线端",
};
const titles = {
	via_enclosure: "分层包围",
	spacing: "间距",
	width: "宽度",
	enclosure: "包围距离",
};
const controlTitles: Record<BatchControl["kind"], string> = {
	boundary: "边界对照",
	width: "线宽条件翻转",
	prl: "PRL 条件翻转",
	tier: "分段切换",
	exception_left: "左侧豁免对照",
	exception_right: "右侧豁免对照",
};
const intentMeta: Record<BatchIntent, { label: string; color: string }> = {
	GOOD: { label: "Good", color: "#62e5bb" },
	BAD: { label: "Bad", color: "#ff9f92" },
	EXEMPT: { label: "Exempt", color: "#ffd27a" },
	INACTIVE: { label: "Inactive", color: "#a4b8d0" },
};
const palette = [
	"#63c7ff",
	"#c0a6ff",
	"#ffbc6a",
	"#62e5bb",
	"#ff85a2",
	"#f7e371",
	"#7aa2ff",
	"#ff9f68",
	"#9fe670",
];
const errors: Record<string, string> = {
	VIA_HEADER: "请核实 Vn.3 标题、网格与孔尺寸。",
	VIA_MISSING: "缺少 Vn.3 条款或脚注。",
	VIA_UNREVIEWED: "规则已变更，需要工程师重新核对。",
	VIA_EVIDENCE: "条款编号无效或重复。",
	VIA_GEOMETRY: "回读与设计预期不符，已停止发布。",
	UNTRUSTED: "请在 Cline 中打开并信任提供 rules.md 的本地工作区。",
	UNAVAILABLE: "请启用工作区插件 cline-qa-pattern 后重试。",
	BAD_FILE: "请将 UTF-8 格式的 rules.md 放在工作区根目录。",
	TOO_LARGE: "rules.md 超出大小上限。",
	EMPTY: "没有可生成的规则。",
	NEED_LIMIT: "请补充比较符、阈值和单位，例如 A 最小宽度 ≥ 12 nm。",
	UNSUPPORTED: "该表达式暂不支持，不能忽略附加条件。",
	BAD_LAYER: "图层必须使用合法的脱敏别名。",
	AMBIGUOUS_LAYER: "混用不同布尔操作或多次 NOT 需要显式括号。",
	LAYER_CYCLE: "派生层声明存在循环依赖。",
	LAYER_DEPTH: "派生层嵌套深度超出上限。",
	LAYER_SIZE: "派生层展开后节点数超出上限。",
	BAD_DEFINITION: "派生层声明无效、重名或出现在规则之后。",
	NO_POSITIVE_BAD: "当前网格无法构造正尺寸的 Bad 用例。",
	REDUNDANT_MASK: "表达式中存在冗余或无效掩膜层，需工艺复核。",
	MASK_BUDGET: "单条规则物理掩膜层数超出上限（8 层）。",
	UNREACHABLE_BAND: "分段宽度无法在当前网格上严格递增到达。",
	INDISTINGUISHABLE_TIER: "相邻分段在当前网格上的首个合法值不可区分。",
	BAD_WHEN: "when 子句格式或条件重复无效。",
	BAD_TIER: "tier 分段必须严格递增且不超过 8 档。",
	BAD_MARKER: "except both inside 必须引用独立的原始标记层。",
	BAD_CLAUSE: "该测量类型或位置不支持此子句。",
	BAD_ID: "规则编号无效。",
	DUPLICATE_ID: "规则编号重复，所有冲突条目均需复核。",
	BAD_TABLE: "请使用 ID 与 Rule 两列表格。",
	BAD_GRID: "请只在首条规则前指定一次 Grid。",
	TOO_MANY: "规则条数超出上限。",
	UNIT_OR_RANGE: "尺寸必须能换算为 1 至 10000 的整数纳米。",
	AMBIGUOUS: "请明确下限是否包含等号。",
	INVALID: "任务号无效，或本地文件不完整。",
	BUSY: "正在生成，请稍后再试。",
	CONFIG: "请通过 run-desktop.command 启动。",
	OPEN: "无法打开本地目录。",
	ENGINE: "请检查 QA_PYTHON（批量编译需 klayout 与 z3-solver）和插件版本。",
};

function formatExpr(node: ExprNode): string {
	if (typeof node === "string") return node;
	const sym: Record<string, string> = {
		AND: "∩",
		OR: "∪",
		XOR: "⊕",
		NOT: "−",
	};
	return "(" + formatExpr(node.left) + " " + sym[node.op] + " " + formatExpr(node.right) + ")";
}

function expression(rule: LegacyRule) {
	if (rule.measure === "via_enclosure") return "Vn.3 · 金属对通孔的条件包围";
	const [a, b, c] = rule.layers;
	const layer = c ? "(" + a + " ∩ " + b + ") − " + c : b ? a + " 包围 " + b : a;
	return (
		layer +
		" · " +
		titles[rule.measure] +
		" " +
		(rule.op === ">=" ? "≥" : ">") +
		" " +
		rule.limitNm +
		" nm"
	);
}

function batchExpression(detail: CompiledRuleDetail) {
	const r = detail.rule;
	const layer = r.inner
		? formatExpr(r.expr) + " 包围 " + r.inner
		: formatExpr(r.expr);
	return (
		layer +
		" · " +
		titles[r.measure] +
		" " +
		(r.op === ">=" ? "≥" : ">") +
		" " +
		r.limitNm +
		" nm"
	);
}

function Diagram({
	cell,
	rule,
	hidden,
	scale,
}: {
	cell: LegacyCell;
	rule: LegacyRule;
	hidden: string[];
	scale: number;
}) {
	const id = useId().replaceAll(":", "");
	const minX = Math.min(...cell.boxes.map((b) => b[1])),
		maxX = Math.max(...cell.boxes.map((b) => b[3]));
	const minY = Math.min(...cell.boxes.map((b) => b[2])),
		maxY = Math.max(...cell.boxes.map((b) => b[4]));
	const x = (n: number) => 160 + scale * (n - (minX + maxX) / 2);
	const y = (n: number) => 125 - scale * (n - (minY + maxY) / 2);
	const good = cell.intent === "GOOD";
	const v = cell.axis === "Y";
	const offset = rule.measure === "spacing" ? (rule.firstGoodNm ?? 0) * 2 : 0;
	const mid = (rule.firstGoodNm ?? 0) * (rule.measure === "enclosure" ? 3 : 2);
	const start = offset + cell.targetNm / 2;
	const dx = x(v ? mid : start),
		dy = y(v ? start : mid);
	const half = (scale * cell.targetNm) / 2;
	return (
		<div className={s.diagram}>
			<div>
				<strong style={{ color: good ? "#62e5bb" : "#ff9f92" }}>
					{good ? "Good" : "Bad"}
				</strong>
				<code>{cell.targetNm} nm</code>
			</div>
			<svg role="img" aria-label={cell.cell} viewBox="0 0 320 250">
				<defs>
					<pattern id={id} patternUnits="userSpaceOnUse" width="16" height="16">
						<path d="M16 0H0V16" fill="none" stroke="#29384d" />
					</pattern>
				</defs>
				<rect width="320" height="250" fill={"url(#" + id + ")"} />
				{cell.boxes.map(([name, l, b, r, t], idx) => {
					const color =
						rule.measure === "via_enclosure"
							? palette[name.startsWith("M") ? 0 : 1]
							: palette[rule.layers.indexOf(name) % palette.length];
					return hidden.includes(name) ? null : (
						<rect
							key={name + idx + "," + l + "," + b}
							x={x(l)}
							y={y(t)}
							width={(r - l) * scale}
							height={(t - b) * scale}
							stroke={color}
							strokeWidth="1.6"
							fill={color + "40"}
						/>
					);
				})}
				{cell.ruler ? (
					<line
						x1={x(cell.ruler[0])}
						y1={y(cell.ruler[1])}
						x2={x(cell.ruler[2])}
						y2={y(cell.ruler[3])}
						stroke="white"
						strokeWidth={3}
						strokeLinecap="round"
					/>
				) : (
					<g
						transform={
							"translate(" + dx + " " + dy + ") rotate(" + (v ? 90 : 0) + ")"
						}
						stroke="white"
						strokeWidth="1.6"
					>
						<path d={"M" + -half + " -6v12m0 -6h" + half * 2 + "m0 -6v12"} />
					</g>
				)}
			</svg>
			<code>{cell.cell}</code>
			{cell.observed && (
				<div className={s.facts}>
					<span>
						线宽 {cell.observed.widthNm} nm ·{" "}
						{cell.observed.shortBranch
							? "短支路豁免线端"
							: cell.observed.endApplies
								? "适用线端"
								: "宽线"}
					</span>
					<span>
						{cell.observed.causes.length
							? "未满足 " +
								cell.observed.causes.map((k) => reasons[k]).join(" + ")
							: "满足强制项"}
					</span>
				</div>
			)}
		</div>
	);
}

function BatchDiagram({
	cell,
	evidence,
	layers,
	hidden,
	scale,
}: {
	cell: BatchCase;
	evidence?: BatchEvidence;
	layers: string[];
	hidden: string[];
	scale: number;
}) {
	const id = useId().replaceAll(":", "");
	const minX = Math.min(...cell.boxes.map((b) => b[1])),
		maxX = Math.max(...cell.boxes.map((b) => b[3]));
	const minY = Math.min(...cell.boxes.map((b) => b[2])),
		maxY = Math.max(...cell.boxes.map((b) => b[4]));
	const x = (n: number) => 160 + scale * (n - (minX + maxX) / 2);
	const y = (n: number) => 125 - scale * (n - (minY + maxY) / 2);
	const meta = intentMeta[cell.intent];
	return (
		<div className={s.diagram}>
			<div>
				<strong style={{ color: meta.color }}>{meta.label}</strong>
				<code>
					实测 {cell.targetNm} nm / 限值 {cell.limitNm} nm
				</code>
			</div>
			<svg role="img" aria-label={cell.cell} viewBox="0 0 320 250">
				<defs>
					<pattern id={id} patternUnits="userSpaceOnUse" width="16" height="16">
						<path d="M16 0H0V16" fill="none" stroke="#29384d" />
					</pattern>
				</defs>
				<rect width="320" height="250" fill={"url(#" + id + ")"} />
				{cell.boxes.map(([name, l, b, r, t], idx) => {
					const color =
						palette[Math.max(0, layers.indexOf(name)) % palette.length];
					return hidden.includes(name) ? null : (
						<rect
							key={name + idx + "," + l + "," + b}
							x={x(l)}
							y={y(t)}
							width={(r - l) * scale}
							height={(t - b) * scale}
							stroke={color}
							strokeWidth="1.6"
							fill={color + "40"}
						/>
					);
				})}
			</svg>
			<code>{cell.cell}</code>
			<div className={s.facts}>
				<span>
					W {cell.widthNm} nm · PRL {cell.prlNm} nm · 掩膜 {cell.pivot}
				</span>
				<span>
					{evidence?.marginsNm
						? "四边距 " + evidence.marginsNm.join(" / ") + " nm"
						: "标记 " + cell.marker + " · 已独立回读核验"}
				</span>
			</div>
		</div>
	);
}

export function QaPatternView() {
	const [batch, setBatch] = useState<AnyBatch>();
	const [selected, setSelected] = useState(0);
	const [axis, setAxis] = useState<"X" | "Y">("X");
	const [level, setLevel] = useState(1);
	const [scenario, setScenario] = useState("T275");
	const [plus, setPlus] = useState(false);
	const [pivotIdx, setPivotIdx] = useState(0);
	const [controlIdx, setControlIdx] = useState(0);
	const [hidden, hide] = useState<string[]>([]);
	const [busy, setBusy] = useState("");
	const [job, editJob] = useState("");
	const [error, showError] = useState("");
	const [sources, setSources] = useState<string[]>(["rules.md"]);
	const [sourceFile, setSourceFile] = useState("rules.md");
	const [sourcesLoaded, setSourcesLoaded] = useState(false);

	async function refreshSources() {
		try {
			const res = await desktopClient.invoke<{
				sources?: string[];
				error?: string;
			}>("qa_pattern_run", { action: "list_sources" }, { timeoutMs: 10000 });
			if (res.sources && res.sources.length > 0) {
				setSources(res.sources);
				setSourceFile((prev) =>
					res.sources!.includes(prev) ? prev : res.sources![0],
				);
				setSourcesLoaded(true);
			}
		} catch {
			showError("无法读取工作区 .md 文件列表。");
		}
	}

	async function invoke(action: string, extra?: Record<string, unknown>) {
		if (busy) return;
		setBusy(action);
		showError("");
		if (
			action === "generate" ||
			action === "compile_batch" ||
			action === "load"
		)
			setBatch(undefined);
		try {
			const args =
				action === "load"
					? { action, job: job.trim() }
					: action === "reveal"
						? { action, job: batch?.job }
						: action === "compile_batch" && sourceFile && sourceFile !== "rules.md"
							? { action, source: sourceFile }
							: { action, ...extra };
			const res = await desktopClient.invoke<{
				batch?: AnyBatch;
				detail?: CompiledRuleDetail;
				sources?: string[];
				error?: string;
				line?: number;
			}>("qa_pattern_run", args, {
				timeoutMs: action === "compile_batch" ? 130000 : 35000,
			});
			if (res.sources && res.sources.length > 0) {
				setSources(res.sources);
				setSourcesLoaded(true);
			}
			if (res.error) {
				showError(
					(res.line ? "rules.md 第 " + res.line + " 行 · " : "") +
						(errors[res.error] ?? "请检查规则格式。"),
				);
				return;
			}
			if (res.detail && extra?.ordinal && batch?.mode === "batch") {
				const ord = Number(extra.ordinal);
				setBatch({
					...batch,
					details: { ...batch.details, [ord]: res.detail },
				});
				return;
			}
			if (res.batch) {
				setBatch(res.batch);
				if (res.batch.mode === "batch" && res.batch.source) {
					setSourceFile(res.batch.source);
				}
				setSelected(0);
				setAxis("X");
				setPlus(false);
				setPivotIdx(0);
				setControlIdx(0);
				hide([]);
				editJob("");
			}
		} catch {
			showError("无法连接本地 QA 插件。请重新启动新版 Cline Dev。");
		} finally {
			setBusy("");
		}
	}

	const isCompiler = batch?.mode === "batch";
	const legacyBatch = !isCompiler ? batch : undefined;
	const compilerBatch = isCompiler ? batch : undefined;

	const legacyRule = legacyBatch?.rules[selected];
	const via = legacyRule?.measure === "via_enclosure";
	const legacyRows =
		legacyBatch?.cases.filter(
			(c) =>
				c.ruleId === legacyRule?.id &&
				c.axis === axis &&
				(!via || (c.level === level && c.scenario === scenario)),
		) ?? [];
	const legacyPair = [
		legacyRows.filter((c) => c.intent === "GOOD")[!via && plus ? 1 : 0],
		legacyRows.find((c) => c.intent === "BAD"),
	].filter((c): c is LegacyCell => !!c);
	const legacyScale = legacyPair.length
		? Math.min(
				...legacyPair.map((c) =>
					Math.min(
						272 /
							(Math.max(...c.boxes.map((b) => b[3])) -
								Math.min(...c.boxes.map((b) => b[1]))),
						202 /
							(Math.max(...c.boxes.map((b) => b[4])) -
								Math.min(...c.boxes.map((b) => b[2]))),
					),
				),
			)
		: 1;

	const batchEntry = compilerBatch?.rules[selected];
	const batchDetail =
		batchEntry?.status === "COMPILED"
			? compilerBatch?.details[batchEntry.ordinal]
			: undefined;
	const activePivot = batchDetail
		? (batchDetail.pivots[pivotIdx] ?? batchDetail.pivots[0])
		: undefined;
	const activeControl = batchDetail
		? (batchDetail.controls[controlIdx] ?? batchDetail.controls[0])
		: undefined;
	const batchPair =
		batchDetail && activePivot && activeControl
			? [activeControl.a, activeControl.b]
					.map((goalKey) =>
						batchDetail.cases.find(
							(c) =>
								c.axis === axis &&
								c.pivot === activePivot &&
								c.goals.includes(goalKey),
						),
					)
					.filter((c): c is BatchCase => !!c)
			: [];
	const batchScale = batchPair.length
		? Math.min(
				...batchPair.map((c) =>
					Math.min(
						272 /
							Math.max(
								1,
								Math.max(...c.boxes.map((b) => b[3])) -
									Math.min(...c.boxes.map((b) => b[1])),
							),
						202 /
							Math.max(
								1,
								Math.max(...c.boxes.map((b) => b[4])) -
									Math.min(...c.boxes.map((b) => b[2])),
							),
					),
				),
			)
		: 1;

	return (
		<div className={s.root}>
			<main>
				<header>
					<div>
						<h1>
							<Layers3 size={23} />
							QA Pattern
						</h1>
						<small>按规则生成 Good / Bad 版图 · 本地处理</small>
					</div>
					<div className={s.actions}>
						<button
							type="button"
							disabled={!!busy}
							onClick={() => invoke("compile_batch")}
						>
							{busy === "compile_batch" ? (
								<Loader2 className="animate-spin" size={16} />
							) : (
								<Cpu size={15} />
							)}
							{busy === "compile_batch" ? "编译中…" : "批量编译"}
						</button>
						<button
							className={s.primary}
							type="button"
							disabled={!!busy}
							onClick={() => invoke("generate")}
						>
							{busy === "generate" ? (
								<Loader2 className="animate-spin" size={16} />
							) : (
								<Play size={15} fill="currentColor" />
							)}
							{busy === "generate" ? "生成中…" : "生成 GDS"}
						</button>
					</div>
				</header>
				<div className={s.flow}>
					<button
						disabled={!!busy}
						type="button"
						onClick={() => invoke("source")}
						title="打开工作区"
					>
						<FileText size={16} />
					</button>
					<select
						aria-label="规则文件"
						className={s.sourceSelect}
						value={sourceFile}
						disabled={!!busy}
						onFocus={() => {
							if (!sourcesLoaded) void refreshSources();
						}}
						onChange={(e) => setSourceFile(e.target.value)}
					>
						{(sources.includes(sourceFile)
							? sources
							: [sourceFile, ...sources]
						).map((name) => (
							<option key={name} value={name}>
								{name}
							</option>
						))}
					</select>
					<button
						disabled={!!busy}
						type="button"
						onClick={() => void refreshSources()}
						title="刷新工作区 .md 列表"
					>
						刷新 .md
					</button>
					<ArrowRight size={15} />
					<code>rule.json</code>
					{isCompiler && (
						<>
							<ArrowRight size={15} />
							<code>coverage.json</code>
							<ArrowRight size={15} />
							<code>ssp.json</code>
						</>
					)}
					<ArrowRight size={15} />
					<code>pattern.json</code>
					<ArrowRight size={15} />
					<b>pattern.gds</b>
				</div>
				{error && (
					<p role="alert" className={s.warn}>
						{error}
					</p>
				)}
				{!batch && (
					<section className={s.start}>
						<h2>从工作区的 rules.md 开始</h2>
						<p>
							每行一条规则，或使用 ID 和 Rule 两列表格。默认网格 1
							nm。批量编译支持派生层、when 条件、tier 分段与豁免。示例使用虚构层名和尺寸。
						</p>
						<pre>
							{
								"Grid: 1 nm\n\n- R01: A 最小宽度 ≥ 12 nm\n- R02: (A AND B) NOT C 最小间距 ≥ 10 nm"
							}
						</pre>
						<button
							type="button"
							disabled={!!busy}
							onClick={() => invoke("source")}
						>
							<FolderOpen size={16} />
							打开工作区
						</button>
					</section>
				)}
				{compilerBatch && batchEntry && (
					<>
						{compilerBatch.status !== "GENERATED" && (
							<p role="alert" className={s.warn}>
								{compilerBatch.status === "PARTIAL"
									? "部分规则待复核（" +
										compilerBatch.summary.review +
										"/" +
										compilerBatch.summary.total +
										"），不可将本次结果视为完整覆盖。"
									: "全部规则待复核，未生成合并 pattern.gds。"}
							</p>
						)}
						<section>
							<div className={s.summary} aria-live="polite">
								<b>
									{compilerBatch.summary.compiled}/{compilerBatch.summary.total}{" "}
									条规则已编译
								</b>
								<span>{compilerBatch.summary.cases} 个用例</span>
								<span>Good {compilerBatch.summary.good}</span>
								<span>Bad {compilerBatch.summary.bad}</span>
								<span>Exempt {compilerBatch.summary.exempt}</span>
								<span>Inactive {compilerBatch.summary.inactive}</span>
								<span>网格 {compilerBatch.gridNm} nm</span>
							</div>
							<div className={s.grid}>
								<div className={s.list}>
									{compilerBatch.rules.map((r, i) => (
										<button
											key={r.ordinal + "_" + r.id}
											type="button"
											aria-pressed={selected === i}
											onClick={() => {
												setSelected(i);
												setPivotIdx(0);
												setControlIdx(0);
												hide([]);
												if (
													r.status === "COMPILED" &&
													!compilerBatch.details[r.ordinal]
												) {
													void invoke("load_rule", {
														job: compilerBatch.job,
														ordinal: r.ordinal,
													});
												}
											}}
										>
											<b>{r.id}</b>
											<small className={r.status === "NEEDS_REVIEW" ? s.warn : undefined}>
												{r.status === "COMPILED"
													? titles[r.measure] + " · " + r.cases + " 例"
													: "待复核 · " + r.error}
											</small>
										</button>
									))}
								</div>
								<div className={s.workspace}>
									{batchEntry.status === "NEEDS_REVIEW" ? (
										<div className={s.reviewBox}>
											<b>
												{batchEntry.id} · 待工程师复核（第 {batchEntry.sourceLine}
												{batchEntry.endLine > batchEntry.sourceLine
													? "-" + batchEntry.endLine
													: ""}{" "}
												行）
											</b>
											<p className={s.warn}>
												{batchEntry.error}：
												{errors[batchEntry.error] ?? "该规则未能通过编译校验。"}
											</p>
										</div>
									) : batchDetail ? (
										<>
											<div className={s.bar}>
												<b>{batchExpression(batchDetail)}</b>
												<small>
													第 {batchDetail.sourceLine}
													{batchDetail.endLine > batchDetail.sourceLine
														? "-" + batchDetail.endLine
														: ""}{" "}
													行 · 已独立回读校验
												</small>
											</div>
											{(batchDetail.rule.when.length > 0 ||
												batchDetail.rule.tiers.length > 0 ||
												batchDetail.rule.exceptInside) && (
												<div className={s.clauses}>
													{batchDetail.rule.when.map((w) => (
														<code key={w.metric}>
															when {w.metric} {w.op} {w.valueNm} nm
														</code>
													))}
													{batchDetail.rule.tiers.map((t) => (
														<code key={t.widthNm}>
															tier width ≥ {t.widthNm} nm : {t.limitNm} nm
														</code>
													))}
													{batchDetail.rule.exceptInside && (
														<code>
															except both inside {batchDetail.rule.exceptInside}
														</code>
													)}
												</div>
											)}
											<div className={s.bar}>
												<div className={s.tabs}>
													{(["X", "Y"] as const).map((v) => (
														<button
															type="button"
															key={v}
															aria-pressed={axis === v}
															onClick={() => setAxis(v)}
														>
															{v} 方向
														</button>
													))}
												</div>
												<div className={s.selectors}>
													{batchDetail.pivots.length > 1 && (
														<select
															aria-label="掩膜切换"
															value={pivotIdx}
															onChange={(e) =>
																setPivotIdx(Number(e.target.value))
															}
														>
															{batchDetail.pivots.map((p, idx) => (
																<option key={p} value={idx}>
																	切换掩膜 {p}
																</option>
															))}
														</select>
													)}
													<select
														aria-label="对照目标"
														value={controlIdx}
														onChange={(e) =>
															setControlIdx(Number(e.target.value))
														}
													>
														{batchDetail.controls.map((ctrl, idx) => (
															<option
																key={ctrl.kind + ctrl.a + ctrl.b}
																value={idx}
															>
																{controlTitles[ctrl.kind]} ({ctrl.a} vs {ctrl.b})
															</option>
														))}
													</select>
												</div>
											</div>
											<div className={s.stage}>
												<div className={s.legend}>
													{batchDetail.layers.map((l, i) => (
														<button
															type="button"
															key={l}
															aria-pressed={!hidden.includes(l)}
															onClick={() =>
																hide((prev) =>
																	prev.includes(l)
																		? prev.filter((x) => x !== l)
																		: [...prev, l],
																)
															}
														>
															<i
																style={{
																	background: palette[i % palette.length],
																}}
															/>
															{l}
														</button>
													))}
												</div>
												<div className={s.pair}>
													{batchPair.map((c) => (
														<BatchDiagram
															key={c.cell}
															cell={c}
															evidence={batchDetail.evidence.find(
																(ev) => ev.cell === c.cell,
															)}
															layers={batchDetail.layers}
															hidden={hidden}
															scale={batchScale}
														/>
													))}
												</div>
											</div>
											<p>
												单变量翻转对照经 KLayout 独立回读验证。Good / Bad / Exempt / Inactive 均按冻结规则计算，未执行 DRC。
											</p>
										</>
									) : (
										<p>正在载入该规则的编译产物…</p>
									)}
								</div>
							</div>
						</section>
						<div className={s.bar}>
							<code>{compilerBatch.job}</code>
							<button
								type="button"
								disabled={!!busy}
								onClick={() => invoke("reveal")}
							>
								<FolderOpen size={15} />
								打开 JSON 和 GDS 目录
							</button>
						</div>
					</>
				)}
				{legacyBatch && legacyRule && (
					<>
						<section>
							<div className={s.summary} aria-live="polite">
								<b>{legacyBatch.rules.length} 条规则</b>
								<span>{legacyBatch.cases.length} 个 Cell</span>
								<span>
									Good{" "}
									{legacyBatch.cases.filter((c) => c.intent === "GOOD").length}
								</span>
								<span>
									Bad{" "}
									{legacyBatch.cases.filter((c) => c.intent === "BAD").length}
								</span>
								<span>网格 {legacyBatch.gridNm} nm</span>
							</div>
							<div className={s.grid}>
								<div className={s.list}>
									{legacyBatch.rules.map((r, i) => (
										<button
											key={r.id}
											type="button"
											aria-pressed={selected === i}
											onClick={() => {
												setSelected(i);
												hide([]);
											}}
										>
											<b>{r.id}</b>
											<small>
												{titles[r.measure]}{" "}
												{r.limitNm ? r.limitNm + " nm" : " · 5 层"}
											</small>
										</button>
									))}
								</div>
								<div className={s.workspace}>
									<div className={s.bar}>
										<b>{expression(legacyRule)}</b>
										<small>
											{via
												? legacyRule.interpretation === "checked_prediction"
													? "条款映射已复核"
													: "已核对模板"
												: "第 " + legacyRule.sourceLine + " 行"}
										</small>
									</div>
									<div className={s.bar}>
										<div className={s.tabs}>
											{(["X", "Y"] as const).map((v) => (
												<button
													type="button"
													key={v}
													aria-pressed={axis === v}
													onClick={() => setAxis(v)}
												>
													{v} 方向
												</button>
											))}
										</div>
										{via ? (
											<div className={s.selectors}>
												<select
													aria-label="通孔层级"
													value={level}
													onChange={(e) => {
														hide([]);
														setLevel(Number(e.target.value));
													}}
												>
													{[1, 2, 3, 4, 5].map((n) => (
														<option key={n} value={n}>
															M{n} / V{n}
														</option>
													))}
												</select>
												<select
													aria-label="覆盖场景"
													value={scenario}
													onChange={(e) => setScenario(e.target.value)}
												>
													{Object.entries(scenarios).map(([k, v]) => (
														<option value={k} key={k}>
															{v}
														</option>
													))}
												</select>
											</div>
										) : (
											<div className={s.tabs}>
												<button
													type="button"
													aria-pressed={!plus}
													onClick={() => setPlus(false)}
												>
													首个合法值
												</button>
												<button
													type="button"
													aria-pressed={plus}
													onClick={() => setPlus(true)}
												>
													再加一格
												</button>
											</div>
										)}
									</div>
									<div className={s.stage}>
										<div className={s.legend}>
											{legacyRule.layers
												.filter(
													(l) => !via || l === "M" + level || l === "V" + level,
												)
												.map((l, i) => (
													<button
														type="button"
														key={l}
														aria-pressed={!hidden.includes(l)}
														onClick={() =>
															hide((prev) =>
																prev.includes(l)
																	? prev.filter((x) => x !== l)
																	: [...prev, l],
															)
														}
													>
														<i style={{ background: palette[i] }} />
														{l}
													</button>
												))}
										</div>
										<div className={s.pair}>
											{legacyPair.map((c) => (
												<Diagram
													key={c.cell}
													cell={c}
													rule={legacyRule}
													hidden={hidden}
													scale={legacyScale}
												/>
											))}
										</div>
									</div>
									{via && (
										<p>
											{scenario === "ADVICE"
												? "120 nm 仅为电阻波动建议值，不决定 Good / Bad。"
												: scenario === "T275"
													? "短支路只豁免线端。Bad 仍未满足相邻边包围要求。"
													: "260 nm 孔的窄线会同时触发相邻边条件，不能单独归因于线端。"}
										</p>
									)}
									<p>白线表示构造尺寸。Good / Bad 是按规则设计的预期分组。</p>
								</div>
							</div>
						</section>
						<div className={s.bar}>
							<code>{legacyBatch.job}</code>
							<button
								type="button"
								disabled={!!busy}
								onClick={() => invoke("reveal")}
							>
								<FolderOpen size={15} />
								打开 JSON 和 GDS 目录
							</button>
						</div>
					</>
				)}
				<form
					onSubmit={(e) => {
						e.preventDefault();
						void invoke("load");
					}}
				>
					<input
						aria-label="任务号"
						placeholder="粘贴历史任务号"
						value={job}
						onChange={(e) => editJob(e.target.value)}
						disabled={!!busy}
					/>
					<button type="submit" disabled={!job.trim() || !!busy}>
						载入任务
					</button>
				</form>
				<small>
					在本地聊天中输入 <code>/qa-batch</code> 或 <code>/qa-gds</code>{" "}
					也可以生成版图。仅使用脱敏规则。
				</small>
			</main>
		</div>
	);
}
