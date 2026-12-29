import { execFile } from "node:child_process";
import { randomUUID } from "node:crypto";

import { lstat, readFile } from "node:fs/promises";
import { isAbsolute, join } from "node:path";
import { promisify } from "node:util";
import {
	type AgentTool,
	type Message,
	createContributionRegistry,
	getProcessPluginRegistry,
} from "@cline/core";
import { z } from "zod";

const id = z.string().regex(/^[a-f0-9]{32}$/);
const alias = z.string().regex(/^[A-Za-z][A-Za-z0-9_]{0,15}$/);
const label = z.string().regex(/^[A-Za-z][A-Za-z0-9_.-]{0,15}$/);
const integer = z.number().int().positive().max(20000);
const coord = z.number().int().min(-300000).max(300000);
const summary = z.discriminatedUnion("status", [
	z.object({
		status: z.literal("GENERATED"),
		job: id,
		rules: integer,
		good: integer,
		bad: integer,
	}),
	z.object({
		status: z.literal("NEEDS_REVIEW"),
		error: z.string().regex(/^[A-Z_]+$/),
		line: z.number().int().nonnegative(),
	}),
	z.object({ status: z.literal("UNAVAILABLE") }),
]);
const request = z.discriminatedUnion("action", [
	z.object({ action: z.literal("generate") }).strict(),
	z.object({ action: z.literal("load"), job: id }).strict(),
	z.object({ action: z.literal("reveal"), job: id }).strict(),
	z.object({ action: z.literal("source") }).strict(),
]);
const ruleDoc = z.object({
	gridNm: integer,
	rules: z
		.array(
			z.object({
				id: label,
				sourceLine: z.number().int().positive().max(262144),
				layers: z.array(alias).min(1).max(3),
				measure: z.enum(["width", "spacing", "enclosure"]),
				op: z.enum([">=", ">"]),
				limitNm: integer,
				firstGoodNm: integer,
			}),
		)
		.min(1)
		.max(200),
});
const patternDoc = z.object({
	cases: z
		.array(
			z.object({
				cell: z.string().regex(/^[A-Za-z0-9_.-]{1,32}$/),
				ruleId: label,
				axis: z.enum(["X", "Y"]),
				intent: z.enum(["GOOD", "BAD"]),
				targetNm: coord,
				boxes: z
					.array(z.tuple([alias, coord, coord, coord, coord]))
					.min(1)
					.max(6),
			}),
		)
		.max(1200),
});
async function runTool(cwd: string, entry: string) {
	const sessionId = randomUUID();
	const loaded = await getProcessPluginRegistry().loadForSession({
		cwd,
		sessionId,
		pluginPaths: [entry],
		policy: { "*": { enabled: false }, "qa-pattern": { enabled: true } },
		setupContext: { client: { name: "cline-desktop" }, session: { sessionId } },
		callTimeoutMs: 25000,
	});
	try {
		const registry = createContributionRegistry<
			(typeof loaded.extensions)[number],
			AgentTool,
			Message[]
		>({ extensions: loaded.extensions });
		await registry.initialize();
		const tool = registry
			.getRegistrySnapshot()
			.tools.find((t) => t.name === "qa_generate_gds");
		if (!tool) throw Error("Missing tool");
		const response = await tool.execute(
			{},
			{ sessionId, agentId: "qa-pattern", iteration: 1 },
		);
		return summary.parse(response);
	} finally {
		await loaded.release();
	}
}

async function small(path: string) {
	const stat = await lstat(path);
	if (!stat.isFile() || stat.size > 3_000_000) throw Error("Invalid file");
	return JSON.parse(await readFile(path, "utf8"));
}
async function readBatch(root: string, job: string) {
	const dir = join(root, id.parse(job));
	if (
		!(await lstat(dir)).isDirectory() ||
		!(await lstat(join(dir, "pattern.gds"))).isFile()
	)
		throw Error("Missing batch");
	const doc = ruleDoc.parse(await small(join(dir, "rule.json")));
	const { cases } = patternDoc.parse(await small(join(dir, "pattern.json")));
	if (
		cases.length !== doc.rules.length * 6 ||
		cases.some((c, i) => c.ruleId !== doc.rules[Math.floor(i / 6)].id)
	)
		throw Error("Invalid batch");
	return { job, ...doc, cases };
}
let busy = false;
export async function runQaPattern(cwd: string, entry: string, input: unknown) {
	const parsed = request.safeParse(input);
	if (!parsed.success) return { error: "INVALID" };
	const req = parsed.data,
		root = process.env.QA_OUTPUT_DIR;
	if (!root || !isAbsolute(root)) return { error: "CONFIG" };
	if (busy) return { error: "BUSY" };
	busy = true;
	try {
		if (req.action === "source") {
			await promisify(execFile)("/usr/bin/open", [cwd], { timeout: 5000 });
			return { ok: true };
		}
		let job: string;
		if (req.action === "generate") {
			const r = await runTool(cwd, entry);
			if (r.status === "NEEDS_REVIEW") return { error: r.error, line: r.line };
			if (r.status !== "GENERATED") return { error: "ENGINE" };
			job = r.job;
		} else job = req.job;
		const batch = await readBatch(root, job);
		if (req.action === "reveal") {
			await promisify(execFile)("/usr/bin/open", [join(root, job)], {
				timeout: 5000,
			});
			return { ok: true };
		}
		return { batch };
	} catch {
		return {
			error:
				req.action === "generate"
					? "ENGINE"
					: req.action === "load"
						? "INVALID"
						: "OPEN",
		};
	} finally {
		busy = false;
	}
}
