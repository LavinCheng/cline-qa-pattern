"use client";
import { useId, useState } from "react";
import {
	Layers3,
	FolderOpen,
	FileText,
	ArrowRight,
	Play,
	Loader2,
} from "lucide-react";
import { desktopClient } from "@/lib/desktop-client";
import s from "./view.module.css";

type Rule = {
	id: string;
	sourceLine: number;
	measure: "width" | "spacing" | "enclosure" | "via_enclosure";
	layers: string[];
	limitNm?: number;
	interpretation?: string;
	firstGoodNm?: number;
	op?: string;
};
type Cell = {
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
type Batch = { job: string; gridNm: number; rules: Rule[]; cases: Cell[] };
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
const palette = ["#63c7ff", "#c0a6ff", "#ffbc6a"];
const errors: Record<string, string> = {
	VIA_HEADER: "请核实 Vn.3 标题、网格与孔尺寸。",
	VIA_MISSING: "缺少 Vn.3 条款或脚注。",
	VIA_UNREVIEWED: "规则已变更，需要工程师重新核对。",
	VIA_EVIDENCE: "条款编号无效或重复。",
	VIA_GEOMETRY: "回读与设计预期不符，已停止发布。",
	UNTRUSTED: "请在 Cline 中打开并信任提供 rules.md 的本地工作区。",
	UNAVAILABLE: "请启用工作区插件 cline-qa-pattern 后重试。",
	BAD_FILE: "请将 UTF-8 格式的 rules.md 放在工作区根目录，最大 256 KiB。",
	EMPTY: "没有可生成的规则。",
	NEED_LIMIT: "请补充比较符、阈值和单位，例如 A 最小宽度 ≥ 12 nm。",
	UNSUPPORTED: "该表达式暂不支持，不能忽略附加条件。",
	BAD_LAYER: "图层必须使用不同的脱敏别名。",
	NO_POSITIVE_BAD: "当前网格无法构造正尺寸的 Bad 用例。",
	BAD_ID: "规则编号重复或无效。",
	BAD_TABLE: "请使用 ID 与 Rule 两列表格。",
	BAD_GRID: "请只在首条规则前指定一次 Grid。",
	TOO_MANY: "单批最多 200 条规则。",
	UNIT_OR_RANGE: "尺寸必须能换算为 1 至 10000 的整数纳米。",
	AMBIGUOUS: "请明确下限是否包含等号。",
	INVALID: "任务号无效，或本地文件不完整。",
	BUSY: "正在生成，请稍后再试。",
	CONFIG: "请通过 run-desktop.command 启动。",
	OPEN: "无法打开本地目录。",
	ENGINE: "请检查 QA_PYTHON、KLayout 和插件版本。",
};
function expression(rule: Rule) {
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
function Diagram({
	cell,
	rule,
	hidden,
	scale,
}: {
	cell: Cell;
	rule: Rule;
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
				{cell.boxes.map(([name, l, b, r, t]) => {
					const color =
						rule.measure === "via_enclosure"
							? palette[name.startsWith("M") ? 0 : 1]
							: palette[rule.layers.indexOf(name)];
					return hidden.includes(name) ? null : (
						<rect
							key={name + l + "," + b}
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
export function QaPatternView() {
	const [batch, setBatch] = useState<Batch>();
	const [selected, setSelected] = useState(0);
	const [axis, setAxis] = useState("X");
	const [level, setLevel] = useState(1);
	const [scenario, setScenario] = useState("T275");
	const [plus, setPlus] = useState(false);
	const [hidden, hide] = useState<string[]>([]);
	const [busy, setBusy] = useState("");
	const [job, editJob] = useState("");
	const [error, showError] = useState("");
	async function invoke(action: string) {
		if (busy) return;
		setBusy(action);
		showError("");
		if (action === "generate" || action === "load") setBatch(undefined);
		try {
			const args =
				action === "load"
					? { action, job: job.trim() }
					: action === "reveal"
						? { action, job: batch?.job }
						: { action };
			const res = await desktopClient.invoke<{
				batch?: Batch;
				error?: string;
				line?: number;
			}>("qa_pattern_run", args, { timeoutMs: 35000 });
			if (res.error) {
				showError(
					(res.line ? "rules.md 第 " + res.line + " 行 · " : "") +
						(errors[res.error] ?? "请检查规则格式。"),
				);
				return;
			}
			if (res.batch) {
				setBatch(res.batch);
				setSelected(0);
				setAxis("X");
				setPlus(false);
				hide([]);
				editJob("");
			}
		} catch {
			showError("无法连接本地 QA 插件。请重新启动新版 Cline Dev。");
		} finally {
			setBusy("");
		}
	}
	const rule = batch?.rules[selected];
	const via = rule?.measure === "via_enclosure";
	const rows =
		batch?.cases.filter(
			(c) =>
				c.ruleId === rule?.id &&
				c.axis === axis &&
				(!via || (c.level === level && c.scenario === scenario)),
		) ?? [];
	const pair = [
		rows.filter((c) => c.intent === "GOOD")[!via && plus ? 1 : 0],
		rows.find((c) => c.intent === "BAD"),
	].filter((c): c is Cell => !!c);
	const scale = Math.min(
		...pair.map((c) =>
			Math.min(
				272 /
					(Math.max(...c.boxes.map((b) => b[3])) -
						Math.min(...c.boxes.map((b) => b[1]))),
				202 /
					(Math.max(...c.boxes.map((b) => b[4])) -
						Math.min(...c.boxes.map((b) => b[2]))),
			),
		),
	);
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
				</header>
				<div className={s.flow}>
					<button
						disabled={!!busy}
						type="button"
						onClick={() => invoke("source")}
						title="打开工作区"
					>
						<FileText size={16} />
						rules.md
					</button>
					<ArrowRight size={15} />
					<code>rule.json</code>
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
							nm。示例使用虚构层名和尺寸。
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
				{batch && rule && (
					<>
						<section>
							<div className={s.summary} aria-live="polite">
								<b>{batch.rules.length} 条规则</b>
								<span>{batch.cases.length} 个 Cell</span>
								<span>
									Good {batch.cases.filter((c) => c.intent === "GOOD").length}
								</span>
								<span>
									Bad {batch.cases.filter((c) => c.intent === "BAD").length}
								</span>
								<span>网格 {batch.gridNm} nm</span>
							</div>
							<div className={s.grid}>
								<div className={s.list}>
									{batch.rules.map((r, i) => (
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
										<b>{expression(rule)}</b>
										<small>
											{via
												? rule.interpretation === "checked_prediction"
													? "条款映射已复核"
													: "已核对模板"
												: "第 " + rule.sourceLine + " 行"}
										</small>
									</div>
									<div className={s.bar}>
										<div className={s.tabs}>
											{["X", "Y"].map((v) => (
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
											{rule.layers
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
											{pair.map((c) => (
												<Diagram
													key={c.cell}
													cell={c}
													rule={rule}
													hidden={hidden}
													scale={scale}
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
							<code>{batch.job}</code>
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
					在本地聊天中输入 <code>/qa-gds</code>{" "}
					也可以生成同一批版图。仅使用脱敏规则。
				</small>
			</main>
		</div>
	);
}
