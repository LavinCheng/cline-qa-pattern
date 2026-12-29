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
