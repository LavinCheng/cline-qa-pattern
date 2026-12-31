// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { QaPatternView } from "./view";

const invoke = vi.hoisted(() => vi.fn());
vi.mock("@/lib/desktop-client", () => ({ desktopClient: { invoke } }));
let container: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
beforeEach(async () => {
	vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
	invoke.mockReset();
	container = document.createElement("div");
	document.body.append(container);
	root = createRoot(container);
	await act(async () => root.render(<QaPatternView />));
});
afterEach(async () => {
	await act(async () => root.unmount());
	container.remove();
	vi.unstubAllGlobals();
});
async function click(name: string) {
	const btn = Array.from(container.querySelectorAll("button")).find(
		(b) => b.textContent === name,
	);
	if (!btn) throw Error("Missing " + name);
	await act(async () => btn.click());
}
const batch = {
	job: "a".repeat(32),
	gridNm: 1,
	rules: [
		{
			id: "R1",
			sourceLine: 2,
			measure: "width",
			layers: ["A"],
			limitNm: 15,
			op: ">=",
			firstGoodNm: 15,
		},
	],
	cases: [15, 14, 16].flatMap((n, i) =>
		["X", "Y"].map((axis) => ({
			cell: "R1_" + ["GOOD", "BAD", "GOOD_PLUS"][i] + "_" + axis,
			axis,
			ruleId: "R1",
			intent: i === 1 ? "BAD" : "GOOD",
			targetNm: n,
			boxes: [axis === "X" ? ["A", 0, 0, n, 60] : ["A", 0, 0, 60, n]],
		})),
	),
};

const compilerBatch = {
	mode: "batch" as const,
	job: "b".repeat(32),
	status: "PARTIAL" as const,
	gridNm: 5,
	summary: {
		total: 2,
		compiled: 1,
		review: 1,
		cases: 4,
		good: 2,
		bad: 2,
		exempt: 0,
		inactive: 0,
	},
	layerMap: { A: [1, 0], B: [2, 0] },
	rules: [
		{
			ordinal: 1,
			id: "S1",
			sourceLine: 3,
			endLine: 4,
			status: "COMPILED" as const,
			dir: "rules/0001_S1",
			measure: "spacing" as const,
			goals: 3,
			controls: 1,
			families: 1,
			cases: 4,
			good: 2,
			bad: 2,
			exempt: 0,
			inactive: 0,
		},
		{
			ordinal: 2,
			id: "BadMask",
			sourceLine: 5,
			endLine: 5,
			status: "NEEDS_REVIEW" as const,
			error: "REDUNDANT_MASK",
		},
	],
	details: {
		1: {
			id: "S1",
			sourceLine: 3,
			endLine: 4,
			rule: {
				measure: "spacing" as const,
				expr: { op: "AND" as const, left: "A", right: "B" },
				inner: null,
				op: ">=" as const,
				limitNm: 20,
				when: [{ metric: "width" as const, op: ">=" as const, valueNm: 40 }],
				tiers: [],
				exceptInside: null,
			},
			layers: ["A", "B"],
			pivots: ["A"],
			goals: [
				{
					key: "G001",
					purpose: "below",
					widthNm: 40,
					prlNm: 80,
					limitNm: 20,
					targetNm: 15,
					intent: "BAD" as const,
					marker: "none",
				},
				{
					key: "G002",
					purpose: "at",
					widthNm: 40,
					prlNm: 80,
					limitNm: 20,
					targetNm: 20,
					intent: "GOOD" as const,
					marker: "none",
				},
				{
					key: "G003",
					purpose: "above",
					widthNm: 40,
					prlNm: 80,
					limitNm: 20,
					targetNm: 25,
					intent: "GOOD" as const,
					marker: "none",
				},
			],
			controls: [{ kind: "boundary" as const, a: "G001", b: "G002" }],
			cases: [
				{
					cell: "Q0001_0001_X_BAD",
					axis: "X" as const,
					pivot: "A",
					goals: ["G001"],
					boxes: [
						["A", 0, 0, 40, 80],
						["A", 55, 0, 95, 80],
						["B", 0, 0, 95, 80],
					],
					intent: "BAD" as const,
					limitNm: 20,
					targetNm: 15,
					widthNm: 40,
					prlNm: 80,
					marker: "none" as const,
				},
				{
					cell: "Q0001_0002_X_GOOD",
					axis: "X" as const,
					pivot: "A",
					goals: ["G002"],
					boxes: [
						["A", 0, 0, 40, 80],
						["A", 60, 0, 100, 80],
						["B", 0, 0, 100, 80],
					],
					intent: "GOOD" as const,
					limitNm: 20,
					targetNm: 20,
					widthNm: 40,
					prlNm: 80,
					marker: "none" as const,
				},
			],
			evidence: [
				{
					cell: "Q0001_0001_X_BAD",
					intent: "BAD" as const,
					targetNm: 15,
					limitNm: 20,
					widthNm: 40,
					prlNm: 80,
					marker: "none" as const,
				},
				{
					cell: "Q0001_0002_X_GOOD",
					intent: "GOOD" as const,
					targetNm: 20,
					limitNm: 20,
					widthNm: 40,
					prlNm: 80,
					marker: "none" as const,
				},
			],
		},
	},
};

it("generates from rules.md without sending text or file paths", async () => {
	expect(invoke).not.toHaveBeenCalled();
	expect(container.textContent).toContain("rules.md");
	invoke.mockResolvedValueOnce({ batch });
	await click("生成 GDS");
	expect(invoke.mock.calls[0].slice(0, 2)).toEqual([
		"qa_pattern_run",
		{ action: "generate" },
	]);
	expect(container.textContent).toContain(batch.job);
	expect(container.textContent).toContain("Good 4");
	expect(container.textContent).toContain("Bad 2");
	expect(container.textContent).not.toContain("DRC");
	await click("Y 方向");
	await click("再加一格");
	expect(container.textContent).toContain("R1_GOOD_PLUS_Y");
	expect(container.textContent).toContain("R1_BAD_Y");
});
it("clears stale geometry and shows rejected line", async () => {
	invoke
		.mockResolvedValueOnce({ batch })
		.mockResolvedValueOnce({ error: "UNSUPPORTED", line: 7 });
	await click("生成 GDS");
	await click("生成 GDS");
	expect(container.querySelector('[role="alert"]')?.textContent).toContain(
		"第 7 行",
	);
	expect(container.textContent).not.toContain(batch.job);
});
it("does not display generated cells for untrusted workspaces", async () => {
	invoke.mockResolvedValueOnce({ error: "UNTRUSTED" });
	await click("生成 GDS");
	expect(container.querySelector('[role="alert"]')?.textContent).toContain(
		"信任",
	);
	expect(container.querySelectorAll("svg[role=img]").length).toBe(0);
});
it("compiles batch rules, warns on partial review and switches to review diagnostics", async () => {
	invoke.mockResolvedValueOnce({ batch: compilerBatch });
	await click("批量编译");
	expect(invoke.mock.calls[0].slice(0, 2)).toEqual([
		"qa_pattern_run",
		{ action: "compile_batch" },
	]);
	expect(container.querySelector('[role="alert"]')?.textContent).toContain(
		"不可将本次结果视为完整覆盖",
	);
	expect(container.textContent).toContain("1/2 条规则已编译");
	expect(container.textContent).toContain("Q0001_0001_X_BAD");
	expect(container.textContent).toContain("Q0001_0002_X_GOOD");
	expect(container.textContent).toContain("when width >= 40 nm");
	const reviewBtn = Array.from(container.querySelectorAll("button")).find((b) =>
		b.textContent?.includes("BadMask"),
	);
	expect(reviewBtn).toBeTruthy();
	await act(async () => reviewBtn!.click());
	expect(container.textContent).toContain("REDUNDANT_MASK");
	expect(container.textContent).toContain("冗余或无效掩膜层");
});
it("refreshes workspace .md files and compiles the selected file", async () => {
	invoke
		.mockResolvedValueOnce({ sources: ["rules.md", "asap7-m1-m3.md"] })
		.mockResolvedValueOnce({
			batch: { ...compilerBatch, source: "asap7-m1-m3.md" },
			sources: ["rules.md", "asap7-m1-m3.md"],
		});
	await click("刷新 .md");
	expect(invoke.mock.calls[0].slice(0, 2)).toEqual([
		"qa_pattern_run",
		{ action: "list_sources" },
	]);
	const select = container.querySelector(
		'select[aria-label="规则文件"]',
	) as HTMLSelectElement;
	expect(select).toBeTruthy();
	await act(async () => {
		const setter = Object.getOwnPropertyDescriptor(
			HTMLSelectElement.prototype,
			"value",
		)?.set;
		setter?.call(select, "asap7-m1-m3.md");
		select.dispatchEvent(new Event("change", { bubbles: true }));
	});
	await click("批量编译");
	expect(invoke.mock.calls[1].slice(0, 2)).toEqual([
		"qa_pattern_run",
		{ action: "compile_batch", source: "asap7-m1-m3.md" },
	]);
});
