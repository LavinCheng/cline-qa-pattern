import { execFile } from "node:child_process";
import { randomUUID } from "node:crypto";

import { lstat, readdir, readFile } from "node:fs/promises";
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
const batchRuleId = z.string().regex(/^[A-Za-z][A-Za-z0-9_.-]{0,31}$/);
const sourceFile = z
	.string()
	.regex(/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\.md$/)
	.refine((v) => !v.includes(".."));
const errorCode = z.string().regex(/^[A-Z_]{1,32}$/);
const integer = z.number().int().positive().max(20000);
const nonNeg = z.number().int().nonnegative();
const coord = z.number().int().min(-300000).max(300000);
const batchCoord = z.number().int().min(0).max(2147483647);
const batchDir = z
	.string()
	.regex(/^rules\/[0-9]{4}_[A-Za-z][A-Za-z0-9_.-]{0,31}$/);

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
		error: errorCode,
		line: nonNeg,
	}),
	z.object({ status: z.literal("UNAVAILABLE") }),
]);

const batchReviewItem = z.object({
	id: batchRuleId,
	sourceLine: z.number().int().positive(),
	endLine: z.number().int().positive(),
	error: errorCode,
});

const batchToolSummary = z.union([
	z.object({
		status: z.enum(["GENERATED", "PARTIAL", "NEEDS_REVIEW"]),
		profile: z.literal("batch"),
		job: id,
		total: z.number().int().min(1).max(4096),
		compiled: nonNeg,
		review: nonNeg,
		cases: nonNeg,
		good: nonNeg,
		bad: nonNeg,
		exempt: nonNeg,
		inactive: nonNeg,
		reviews: z.array(batchReviewItem).max(50),
		reviewsTruncated: z.boolean(),
	}),
	z.object({
		status: z.literal("NEEDS_REVIEW"),
		error: errorCode,
		line: nonNeg,
	}),
	z.object({ status: z.literal("UNAVAILABLE") }),
]);

const request = z.discriminatedUnion("action", [
	z.object({ action: z.literal("generate") }).strict(),
	z
		.object({
			action: z.literal("compile_batch"),
			source: sourceFile.optional(),
		})
		.strict(),
	z.object({ action: z.literal("list_sources") }).strict(),
	z.object({ action: z.literal("load"), job: id }).strict(),
	z
		.object({
			action: z.literal("load_rule"),
			job: id,
			ordinal: z.number().int().min(1).max(4096),
		})
		.strict(),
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
				layers: z.array(alias).min(1).max(10),
				measure: z.enum(["width", "spacing", "enclosure", "via_enclosure"]),
				op: z.enum([">=", ">"]).optional(),
				limitNm: integer.optional(),
				firstGoodNm: integer.optional(),
				interpretation: z
					.enum(["checked_prediction", "reviewed_profile"])
					.optional(),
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
				level: z.number().int().min(1).max(5).optional(),
				scenario: z
					.string()
					.regex(/^[A-Z_0-9]{1,12}$/)
					.optional(),
				ruler: z.tuple([coord, coord, coord, coord]).optional(),
				branchNm: coord.optional(),
				observed: z
					.object({
						widthNm: integer,
						shortBranch: z.boolean(),
						endApplies: z.boolean(),
						causes: z.array(z.enum(["base", "adjacent", "end"])).max(3),
						meetsAdvice: z.boolean(),
					})
					.optional(),
				boxes: z
					.array(z.tuple([alias, coord, coord, coord, coord]))
					.min(1)
					.max(6),
			}),
		)
		.max(1200),
});

type ExprNode = string | { op: "AND" | "OR" | "NOT" | "XOR"; left: ExprNode; right: ExprNode };
const exprSchema: z.ZodType<ExprNode> = z.lazy(() =>
	z.union([
		alias,
		z.object({
			op: z.enum(["AND", "OR", "NOT", "XOR"]),
			left: exprSchema,
			right: exprSchema,
		}),
	]),
);

const batchIntent = z.enum(["GOOD", "BAD", "INACTIVE", "EXEMPT"]);
const batchMarker = z.enum(["none", "left", "right", "both"]);
const batchLayerMap = z.record(
	alias,
	z.tuple([z.number().int().min(1).max(65535), z.literal(0)]),
);

const manifestRuleSchema = z.discriminatedUnion("status", [
	z.object({
		ordinal: z.number().int().min(1).max(4096),
		id: batchRuleId,
		sourceLine: z.number().int().positive(),
		endLine: z.number().int().positive(),
		status: z.literal("COMPILED"),
		dir: batchDir,
		measure: z.enum(["spacing", "width", "enclosure"]),
		goals: z.number().int().min(3),
		controls: z.number().int().min(1),
		families: z.number().int().min(1).max(8),
		cases: z.number().int().min(1),
		good: nonNeg,
		bad: nonNeg,
		exempt: nonNeg,
		inactive: nonNeg,
	}),
	z.object({
		ordinal: z.number().int().min(1).max(4096),
		id: batchRuleId,
		sourceLine: z.number().int().positive(),
		endLine: z.number().int().positive(),
		status: z.literal("NEEDS_REVIEW"),
		error: errorCode,
	}),
]);

const manifestDoc = z.object({
	version: z.literal(1),
	job: id,
	status: z.enum(["GENERATED", "PARTIAL", "NEEDS_REVIEW"]),
	source: sourceFile,
	gridNm: z.number().int().min(1).max(10000),
	combinedGds: z.union([z.literal("pattern.gds"), z.null()]),
	layerMap: batchLayerMap,
	summary: z.object({
		total: z.number().int().min(1).max(4096),
		compiled: nonNeg,
		review: nonNeg,
		cases: nonNeg,
		good: nonNeg,
		bad: nonNeg,
		exempt: nonNeg,
		inactive: nonNeg,
	}),
	rules: z.array(manifestRuleSchema).min(1).max(4096),
});

const batchRuleArtifact = z.object({
	version: z.literal(1),
	gridNm: z.number().int().min(1).max(10000),
	entry: z.object({
		id: batchRuleId,
		sourceLine: z.number().int().positive(),
		endLine: z.number().int().positive(),
		rule: z.object({
			measure: z.enum(["spacing", "width", "enclosure"]),
			expr: exprSchema,
			inner: z.union([alias, z.null()]),
			op: z.enum([">=", ">"]),
			limitNm: z.number().int().min(1).max(10000),
			when: z
				.array(
					z.object({
						metric: z.enum(["width", "prl"]),
						op: z.enum([">=", ">"]),
						valueNm: z.number().int().min(1).max(10000),
					}),
				)
				.max(2),
			tiers: z
				.array(
					z.object({
						widthNm: z.number().int().min(1).max(10000),
						limitNm: z.number().int().min(1).max(10000),
					}),
				)
				.max(8),
			exceptInside: z.union([alias, z.null()]),
		}),
	}),
});

const batchCoverageArtifact = z.object({
	version: z.literal(1),
	gridNm: z.number().int().min(1).max(10000),
	goals: z
		.array(
			z.object({
				key: z.string().regex(/^G[0-9]{3}$/),
				purpose: z.enum([
					"below",
					"at",
					"above",
					"both_inside",
					"one_inside",
					"prl_off",
					"width_off",
					"tier_before",
					"tier_after",
				]),
				widthNm: z.number().int().positive(),
				prlNm: z.number().int().positive(),
				limitNm: z.number().int().min(1).max(10000),
				targetNm: z.number().int().positive(),
				intent: batchIntent,
				marker: batchMarker,
			}),
		)
		.min(3),
	controls: z
		.array(
			z.object({
				kind: z.enum([
					"boundary",
					"width",
					"prl",
					"tier",
					"exception_left",
					"exception_right",
				]),
				a: z.string().regex(/^G[0-9]{3}$/),
				b: z.string().regex(/^G[0-9]{3}$/),
			}),
		)
		.min(1),
});

const batchSspArtifact = z.object({
	version: z.literal(1),
	measure: z.enum(["spacing", "width", "enclosure"]),
	markerLayer: z.union([alias, z.null()]),
	families: z
		.array(
			z.object({
				pivot: alias,
			}),
		)
		.min(1)
		.max(8),
});

const batchPatternArtifact = z.object({
	version: z.literal(1),
	gridNm: z.number().int().min(1).max(10000),
	layerMap: batchLayerMap,
	cases: z
		.array(
			z.object({
				cell: z
					.string()
					.regex(/^Q[0-9]{4}_[0-9]{4}_[XY]_(GOOD|BAD|EXEMPT|INACTIVE)$/),
				axis: z.enum(["X", "Y"]),
				pivot: alias,
				goals: z.array(z.string().regex(/^G[0-9]{3}$/)).min(1),
				boxes: z
					.array(z.tuple([alias, batchCoord, batchCoord, batchCoord, batchCoord]))
					.min(1),
				intent: batchIntent,
				limitNm: z.number().int().min(1).max(10000),
				targetNm: z.number().int().positive(),
				widthNm: z.number().int().positive(),
				prlNm: z.number().int().positive(),
				marker: batchMarker,
			}),
		)
		.min(1),
	evidence: z
		.array(
			z.object({
				cell: z
					.string()
					.regex(/^Q[0-9]{4}_[0-9]{4}_[XY]_(GOOD|BAD|EXEMPT|INACTIVE)$/),
				intent: batchIntent,
				targetNm: z.number().int().positive(),
				limitNm: z.number().int().min(1).max(10000),
				widthNm: z.number().int().positive().optional(),
				prlNm: z.number().int().positive().optional(),
				marker: batchMarker.optional(),
				marginsNm: z.tuple([integer, integer, integer, integer]).optional(),
			}),
		)
		.min(1),
});

async function runTool(
	cwd: string,
	entry: string,
	toolName: "qa_generate_gds" | "qa_compile_batch",
	toolInput: Record<string, unknown> = {},
) {
	const sessionId = randomUUID();
	const loaded = await getProcessPluginRegistry().loadForSession({
		cwd,
		sessionId,
		pluginPaths: [entry],
		policy: { "*": { enabled: false }, "qa-pattern": { enabled: true } },
		setupContext: { client: { name: "cline-desktop" }, session: { sessionId } },
		callTimeoutMs: toolName === "qa_compile_batch" ? 125000 : 25000,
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
			.tools.find((t) => t.name === toolName);
		if (!tool) throw Error("Missing tool");
		const response = await tool.execute(toolInput, {
			sessionId,
			agentId: "qa-pattern",
			iteration: 1,
		});
		return toolName === "qa_compile_batch"
			? batchToolSummary.parse(response)
			: summary.parse(response);
	} finally {
		await loaded.release();
	}
}

async function listSources(cwd: string): Promise<string[]> {
	try {
		const entries = await readdir(cwd);
		const found: string[] = [];
		for (const name of entries) {
			if (!sourceFile.safeParse(name).success) continue;
			try {
				if ((await lstat(join(cwd, name))).isFile()) {
					found.push(name);
				}
			} catch {}
		}
		found.sort((a, b) => {
			if (a === "rules.md") return -1;
			if (b === "rules.md") return 1;
			return a.localeCompare(b);
		});
		return found;
	} catch {
		return [];
	}
}

async function small(path: string) {
	const stat = await lstat(path);
	if (!stat.isFile() || stat.size > 5_000_000) throw Error("Invalid file");
	return JSON.parse(await readFile(path, "utf8"));
}

async function isRegularFile(path: string) {
	try {
		return (await lstat(path)).isFile();
	} catch {
		return false;
	}
}

async function loadCompiledRuleDetail(jobDir: string, relDir: string) {
	if (relDir.includes("..")) throw Error("Invalid rule dir");
	const ruleDir = join(jobDir, relDir);
	if (!(await lstat(ruleDir)).isDirectory()) throw Error("Missing rule dir");
	if (!(await isRegularFile(join(ruleDir, "pattern.gds"))))
		throw Error("Missing rule GDS");
	const frozen = batchRuleArtifact.parse(await small(join(ruleDir, "rule.json")));
	const cov = batchCoverageArtifact.parse(
		await small(join(ruleDir, "coverage.json")),
	);
	const ssp = batchSspArtifact.parse(await small(join(ruleDir, "ssp.json")));
	const pat = batchPatternArtifact.parse(
		await small(join(ruleDir, "pattern.json")),
	);
	return {
		id: frozen.entry.id,
		sourceLine: frozen.entry.sourceLine,
		endLine: frozen.entry.endLine,
		rule: frozen.entry.rule,
		layers: Object.keys(pat.layerMap),
		pivots: ssp.families.map((f) => f.pivot),
		goals: cov.goals,
		controls: cov.controls,
		cases: pat.cases,
		evidence: pat.evidence,
	};
}

async function readCompilerBatch(dir: string, job: string) {
	const manifest = manifestDoc.parse(await small(join(dir, "manifest.json")));
	if (manifest.job !== job) throw Error("Job mismatch");
	if (
		manifest.summary.compiled > 0 &&
		!(await isRegularFile(join(dir, "pattern.gds")))
	)
		throw Error("Missing combined GDS");

	const compiledRules = manifest.rules.filter(
		(r): r is Extract<(typeof manifest.rules)[number], { status: "COMPILED" }> =>
			r.status === "COMPILED",
	);
	const eagerAll =
		compiledRules.length <= 25 && manifest.summary.cases <= 2500;
	const toLoad = eagerAll ? compiledRules : compiledRules.slice(0, 1);
	const details: Record<number, Awaited<ReturnType<typeof loadCompiledRuleDetail>>> =
		{};
	for (const item of toLoad) {
		details[item.ordinal] = await loadCompiledRuleDetail(dir, item.dir);
	}
	return {
		mode: "batch" as const,
		job,
		source: manifest.source,
		status: manifest.status,
		gridNm: manifest.gridNm,
		summary: manifest.summary,
		layerMap: manifest.layerMap,
		rules: manifest.rules,
		details,
	};
}

async function readBatch(root: string, job: string) {
	const dir = join(root, id.parse(job));
	if (!(await lstat(dir)).isDirectory()) throw Error("Missing batch");
	if (await isRegularFile(join(dir, "manifest.json"))) {
		return readCompilerBatch(dir, job);
	}
	if (!(await isRegularFile(join(dir, "pattern.gds"))))
		throw Error("Missing batch");
	const doc = ruleDoc.parse(await small(join(dir, "rule.json")));
	const { cases } = patternDoc.parse(await small(join(dir, "pattern.json")));
	if (doc.rules[0].measure === "via_enclosure") {
		const r = doc.rules[0];
		const seen = new Set<string>();
		if (
			doc.rules.length !== 1 ||
			r.id !== "Vn.3" ||
			r.layers.length !== 10 ||
			cases.length !== 280 ||
			cases.some((c) => {
				const key = [c.level, c.scenario, c.axis, c.intent].join("_");
				if (
					!c.level ||
					!c.scenario ||
					!c.observed ||
					!c.ruler ||
					c.ruleId !== r.id ||
					seen.has(key) ||
					c.cell !== "V" + key ||
					!c.boxes.every(
						([layer]) => layer === "V" + c.level || layer === "M" + c.level,
					) ||
					(c.intent === "BAD") !== !!c.observed.causes.length
				)
					return true;
				seen.add(key);
				return false;
			})
		)
			throw Error("Invalid via batch");
	} else if (
		doc.rules.some(
			(r) => !r.limitNm || !r.op || !r.firstGoodNm || r.layers.length > 3,
		) ||
		cases.length !== doc.rules.length * 6 ||
		cases.some((c, i) => c.ruleId !== doc.rules[Math.floor(i / 6)].id)
	)
		throw Error("Invalid batch");
	return { job, ...doc, cases };
}

async function readBatchRule(root: string, job: string, ordinal: number) {
	const dir = join(root, id.parse(job));
	const manifest = manifestDoc.parse(await small(join(dir, "manifest.json")));
	const target = manifest.rules.find(
		(r) => r.ordinal === ordinal && r.status === "COMPILED",
	);
	if (!target || target.status !== "COMPILED") throw Error("Missing rule");
	return loadCompiledRuleDetail(dir, target.dir);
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
		if (req.action === "list_sources") {
			return { sources: await listSources(cwd) };
		}
		if (req.action === "load_rule") {
			const detail = await readBatchRule(root, req.job, req.ordinal);
			return { detail };
		}
		let job: string;
		if (req.action === "generate") {
			const r = await runTool(cwd, entry, "qa_generate_gds");
			if (r.status === "NEEDS_REVIEW" && "error" in r)
				return { error: r.error, line: r.line };
			if (r.status !== "GENERATED" || !("job" in r)) return { error: "ENGINE" };
			job = r.job;
		} else if (req.action === "compile_batch") {
			const r = await runTool(
				cwd,
				entry,
				"qa_compile_batch",
				req.source ? { source: req.source } : {},
			);
			if (r.status === "UNAVAILABLE") return { error: "ENGINE" };
			if (!("job" in r)) return { error: r.error, line: r.line };
			job = r.job;
		} else job = req.job;
		const batch = await readBatch(root, job);
		if (req.action === "reveal") {
			await promisify(execFile)("/usr/bin/open", [join(root, job)], {
				timeout: 5000,
			});
			return { ok: true };
		}
		return { batch, sources: await listSources(cwd) };
	} catch {
		return {
			error:
				req.action === "generate" || req.action === "compile_batch"
					? "ENGINE"
					: req.action === "load" || req.action === "load_rule"
						? "INVALID"
						: "OPEN",
		};
	} finally {
		busy = false;
	}
}
