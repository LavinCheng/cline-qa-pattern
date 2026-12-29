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
	measure: "width" | "spacing" | "enclosure";
	layers: string[];
	limitNm: number;
	firstGoodNm: number;
	op: string;
};
type Cell = {
	cell: string;
	ruleId: string;
	intent: "GOOD" | "BAD";
	axis: string;
	targetNm: number;
	boxes: [string, number, number, number, number][];
};
type Batch = { job: string; gridNm: number; rules: Rule[]; cases: Cell[] };
const titles = { spacing: "间距", width: "宽度", enclosure: "包围距离" };
const palette = ["#63c7ff", "#c0a6ff", "#ffbc6a"];
const errors: Record<string, string> = {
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
	const offset = rule.measure === "spacing" ? rule.firstGoodNm * 2 : 0;
	const mid = rule.firstGoodNm * (rule.measure === "enclosure" ? 3 : 2);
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
					const color = palette[rule.layers.indexOf(name)];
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
				<g
					transform={
						"translate(" + dx + " " + dy + ") rotate(" + (v ? 90 : 0) + ")"
					}
					stroke="white"
					strokeWidth="1.6"
				>
					<path d={"M" + -half + " -6v12m0 -6h" + half * 2 + "m0 -6v12"} />
				</g>
			</svg>
			<code>{cell.cell}</code>
		</div>
	);
}
export function QaPatternView() {
	const [batch, setBatch] = useState<Batch>();
	const [selected, setSelected] = useState(0);
	const [axis, setAxis] = useState("X");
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
	const rows =
		batch?.cases.filter((c) => c.ruleId === rule?.id && c.axis === axis) ?? [];
	const pair = [
		rows.filter((c) => c.intent === "GOOD")[plus ? 1 : 0],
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
												{titles[r.measure]} · {r.limitNm} nm
											</small>
										</button>
									))}
								</div>
								<div className={s.workspace}>
									<div className={s.bar}>
										<b>{expression(rule)}</b>
										<small>第 {rule.sourceLine} 行</small>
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
									</div>
									<div className={s.stage}>
										<div className={s.legend}>
											{rule.layers.map((l, i) => (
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
