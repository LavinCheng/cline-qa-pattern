import { execFile } from "node:child_process"
import { lstatSync, readFileSync } from "node:fs"
import { homedir } from "node:os"
import { isAbsolute, join } from "node:path"
import { fileURLToPath } from "node:url"
import { promisify } from "node:util"
import { createTool, type AgentPlugin } from "@cline/core"

const run = promisify(execFile)
const script = fileURLToPath(new URL("./engine/patterns.py", import.meta.url))
const batchScript = fileURLToPath(new URL("./engine/batch.py", import.meta.url))
const unavailable = { status: "UNAVAILABLE", error: "ENGINE" } as const

const roles = ["base1", "baseN", "end", "adjacent", "exception", "advice"]
const invalid = { status: "INVALID_INPUT" } as const
const hexJob = /^[a-f0-9]{32}$/
const errorCode = /^[A-Z_]{1,32}$/
const ruleIdPattern = /^[A-Za-z][A-Za-z0-9_.-]{0,31}$/
const sourceFilePattern = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\.md$/

function validSourceName(value: unknown): value is string {
  return typeof value === "string" && !value.includes("..") && sourceFilePattern.test(value)
}

type ReviewItem = {
  id: string
  sourceLine: number
  endLine: number
  error: string
}

type BatchResult =
  | typeof unavailable
  | { readonly status: "NEEDS_REVIEW"; readonly error: string; readonly line: number }
  | {
      readonly status: "GENERATED" | "PARTIAL" | "NEEDS_REVIEW"
      readonly profile: "batch"
      readonly job: string
      readonly total: number
      readonly compiled: number
      readonly review: number
      readonly cases: number
      readonly good: number
      readonly bad: number
      readonly exempt: number
      readonly inactive: number
      readonly reviews: readonly ReviewItem[]
      readonly reviewsTruncated: boolean
    }

function valid(value: unknown): value is Record<string, string> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false
  const entries = Object.entries(value)
  return entries.length === roles.length && entries.every(([k, v]) => roles.includes(k) && typeof v === "string" && /^E[1-6]$/.test(v))
    && new Set(Object.values(value)).size === roles.length
}

function nonNegInt(value: unknown): value is number {
  return Number.isInteger(value) && (value as number) >= 0
}

function validReview(value: unknown): value is ReviewItem {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false
  const r = value as Record<string, unknown>
  return typeof r.id === "string" && ruleIdPattern.test(r.id)
    && Number.isInteger(r.sourceLine) && (r.sourceLine as number) >= 1
    && Number.isInteger(r.endLine) && (r.endLine as number) >= (r.sourceLine as number)
    && typeof r.error === "string" && errorCode.test(r.error)
}

function readConfigFile(path: string): { python?: string; outputDir?: string } {
  try {
    const stat = lstatSync(path)
    if (!stat.isFile() || stat.size > 16384) return {}
    const parsed = JSON.parse(readFileSync(path, "utf8")) as Record<string, unknown>
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {}
    const out: { python?: string; outputDir?: string } = {}
    if (typeof parsed.python === "string" && isAbsolute(parsed.python)) out.python = parsed.python
    if (typeof parsed.outputDir === "string" && isAbsolute(parsed.outputDir)) out.outputDir = parsed.outputDir
    return out
  } catch {
    return {}
  }
}

function resolveRuntimePaths(cwd?: string): { python?: string; out?: string } {
  let python = process.env.QA_PYTHON && isAbsolute(process.env.QA_PYTHON) ? process.env.QA_PYTHON : undefined
  let out = process.env.QA_OUTPUT_DIR && isAbsolute(process.env.QA_OUTPUT_DIR) ? process.env.QA_OUTPUT_DIR : undefined
  if (python && out) return { python, out }
  const home = homedir()
  const candidates = [
    ...(cwd && isAbsolute(cwd) ? [join(cwd, ".cline", "qa-pattern.json")] : []),
    join(home, "Documents", "Cline", "qa-pattern.json"),
    join(home, ".cline", "qa-pattern.json"),
  ]
  for (const cfgPath of candidates) {
    const cfg = readConfigFile(cfgPath)
    if (!python && cfg.python) python = cfg.python
    if (!out && cfg.outputDir) out = cfg.outputDir
    if (python && out) break
  }
  return { python, out }
}

async function generate(cwd?: string, signal?: AbortSignal, bindings?: Record<string, string>) {
  const { python, out } = resolveRuntimePaths(cwd)
  if (!cwd || !isAbsolute(cwd) || !python || !isAbsolute(python) || !out || !isAbsolute(out)) return unavailable
  try {
    const { stdout } = await run(python, ["-I", "-B", script, ...(bindings ? [JSON.stringify(bindings)] : [])], {
      cwd, env: { QA_OUTPUT_DIR: out }, signal, timeout: 20000, maxBuffer: 8192,
    })
    const r = JSON.parse(stdout)
    if (r.status === "NEEDS_REVIEW" && Number.isInteger(r.line) && r.line >= 0 &&
      typeof r.error === "string" && errorCode.test(r.error)) {
      return { status: "NEEDS_REVIEW", error: r.error as string, line: r.line as number } as const
    }
    if (r.status !== "GENERATED" || typeof r.job !== "string" || !hexJob.test(r.job) ||
      !Number.isInteger(r.rules) || r.rules < 1 || r.rules > 200 || !Number.isInteger(r.good) || !Number.isInteger(r.bad) ||
      (r.profile === "vn3" ? r.rules !== 1 || r.good !== r.bad || r.good < 1 || r.good > 600 :
        r.profile !== "standard" || r.good !== 4 * r.rules || r.bad !== 2 * r.rules)) return unavailable
    return { status: "GENERATED", profile: r.profile as string, job: r.job as string, rules: r.rules as number, good: r.good as number, bad: r.bad as number } as const
  } catch { return unavailable }
}

async function compileBatch(cwd?: string, signal?: AbortSignal, source?: string): Promise<BatchResult> {
  const { python, out } = resolveRuntimePaths(cwd)
  if (!cwd || !isAbsolute(cwd) || !python || !isAbsolute(python) || !out || !isAbsolute(out)) return unavailable
  if (source !== undefined && !validSourceName(source)) return unavailable
  try {
    const args = ["-I", "-B", batchScript, ...(source ? ["--source", source] : [])]
    const { stdout } = await run(python, args, {
      cwd, env: { QA_OUTPUT_DIR: out }, signal, timeout: 120000, maxBuffer: 65536,
    })
    const r = JSON.parse(stdout) as Record<string, unknown>
    if (r.status === "NEEDS_REVIEW" && !("job" in r)) {
      if (nonNegInt(r.line) && typeof r.error === "string" && errorCode.test(r.error)) {
        return { status: "NEEDS_REVIEW", error: r.error, line: r.line } as const
      }
      return unavailable
    }
    if ((r.status !== "GENERATED" && r.status !== "PARTIAL" && r.status !== "NEEDS_REVIEW")
      || r.profile !== "batch"
      || typeof r.job !== "string" || !hexJob.test(r.job)
      || !Number.isInteger(r.total) || (r.total as number) < 1 || (r.total as number) > 4096
      || !nonNegInt(r.compiled) || !nonNegInt(r.review)
      || (r.compiled as number) + (r.review as number) !== (r.total as number)
      || !nonNegInt(r.cases) || !nonNegInt(r.good) || !nonNegInt(r.bad)
      || !nonNegInt(r.exempt) || !nonNegInt(r.inactive)
      || (r.good as number) + (r.bad as number) + (r.exempt as number) + (r.inactive as number) !== (r.cases as number)
      || !Array.isArray(r.reviews) || r.reviews.length > 50 || typeof r.reviewsTruncated !== "boolean"
      || !r.reviews.every(validReview)) {
      return unavailable
    }
    const compiled = r.compiled as number
    const review = r.review as number
    const cases = r.cases as number
    const reviews = r.reviews.map((item) => ({
      id: item.id, sourceLine: item.sourceLine, endLine: item.endLine, error: item.error,
    }))
    if (r.reviewsTruncated ? (review <= 50 || reviews.length !== 50) : reviews.length !== review) {
      return unavailable
    }
    if ((r.status === "GENERATED" && (review !== 0 || compiled !== r.total || cases < 1))
      || (r.status === "PARTIAL" && (compiled < 1 || review < 1 || cases < 1))
      || (r.status === "NEEDS_REVIEW" && (compiled !== 0 || review !== r.total || cases !== 0))) {
      return unavailable
    }
    return {
      status: r.status,
      profile: "batch",
      job: r.job,
      total: r.total as number,
      compiled,
      review,
      cases,
      good: r.good as number,
      bad: r.bad as number,
      exempt: r.exempt as number,
      inactive: r.inactive as number,
      reviews,
      reviewsTruncated: r.reviewsTruncated,
    } as const
  } catch { return unavailable }
}

async function analyzeBatch(cwd?: string, signal?: AbortSignal, source?: string) {
  const { python } = resolveRuntimePaths(cwd)
  if (!cwd || !isAbsolute(cwd) || !python || !isAbsolute(python)) return unavailable
  if (source !== undefined && !validSourceName(source)) return unavailable
  try {
    const args = ["-I", "-B", batchScript, "--analyze", ...(source ? ["--source", source] : [])]
    const { stdout } = await run(python, args, {
      cwd, env: {}, signal, timeout: 30000, maxBuffer: 65536,
    })
    const r = JSON.parse(stdout) as Record<string, unknown>
    if (r.version !== 1) return unavailable
    if (r.status === "DOCUMENT_ERROR") {
      if (nonNegInt(r.line) && typeof r.error === "string" && errorCode.test(r.error)
        && typeof r.route === "string" && errorCode.test(r.route)) {
        return { status: "DOCUMENT_ERROR", error: r.error, line: r.line, route: r.route } as const
      }
      return unavailable
    }
    if ((r.status !== "READY" && r.status !== "PARTIAL" && r.status !== "BLOCKED")
      || !r.summary || typeof r.summary !== "object" || Array.isArray(r.summary)
      || !Array.isArray(r.items) || r.items.length > 50 || typeof r.itemsTruncated !== "boolean") {
      return unavailable
    }
    const s = r.summary as Record<string, unknown>
    if (!Number.isInteger(s.total) || (s.total as number) < 1 || (s.total as number) > 4096
      || !nonNegInt(s.ready) || !nonNegInt(s.gaps)
      || (s.ready as number) + (s.gaps as number) !== (s.total as number)) {
      return unavailable
    }
    const safeCounts = (obj: unknown) => {
      if (!obj || typeof obj !== "object" || Array.isArray(obj)) return null
      const out: Record<string, number> = {}
      for (const [k, v] of Object.entries(obj)) {
        if (!/^[A-Za-z_]{1,32}$/.test(k) || !nonNegInt(v)) return null
        out[k] = v
      }
      return out
    }
    const routes = safeCounts(s.routes)
    const errorsMap = safeCounts(s.errors)
    const measures = safeCounts(s.measures)
    if (!routes || !errorsMap || !measures) return unavailable
    const items = []
    for (const rawItem of r.items) {
      if (!rawItem || typeof rawItem !== "object" || Array.isArray(rawItem)) return unavailable
      const it = rawItem as Record<string, unknown>
      if (typeof it.id !== "string" || !ruleIdPattern.test(it.id)
        || !Number.isInteger(it.sourceLine) || (it.sourceLine as number) < 1
        || !Number.isInteger(it.endLine) || (it.endLine as number) < (it.sourceLine as number)
        || typeof it.route !== "string" || !errorCode.test(it.route)) return unavailable
      if (it.status === "READY") {
        if (it.measure !== "width" && it.measure !== "spacing" && it.measure !== "enclosure") return unavailable
        items.push({
          id: it.id, sourceLine: it.sourceLine as number, endLine: it.endLine as number,
          status: "READY" as const, route: it.route, measure: it.measure,
        })
      } else if (it.status === "GAP") {
        if (typeof it.error !== "string" || !errorCode.test(it.error)) return unavailable
        items.push({
          id: it.id, sourceLine: it.sourceLine as number, endLine: it.endLine as number,
          status: "GAP" as const, route: it.route, error: it.error,
        })
      } else return unavailable
    }
    return {
      status: r.status,
      total: s.total as number,
      ready: s.ready as number,
      gaps: s.gaps as number,
      routes,
      errors: errorsMap,
      measures,
      items,
      itemsTruncated: r.itemsTruncated,
    } as const
  } catch { return unavailable }
}

function formatBatchReply(result: BatchResult): string {
  if (result.status === "UNAVAILABLE") {
    return "批量编译失败，请检查工作区、QA_PYTHON / QA_OUTPUT_DIR 或 ~/Documents/Cline/qa-pattern.json（需包含 klayout 和 z3-solver）。"
  }
  if (!("job" in result)) {
    return "rules.md " + (result.line ? "第 " + result.line + " 行 " : "") + result.error + "，未生成文件。"
  }
  const lines = [
    result.compiled + "/" + result.total + " 条规则已编译 · " + result.cases + " 个用例（Good " + result.good
      + " · Bad " + result.bad + " · Exempt " + result.exempt + " · Inactive " + result.inactive + "）",
  ]
  if (result.status === "GENERATED") {
    lines.push("rule.json → coverage.json → ssp.json → pattern.json → pattern.gds（已独立回读校验，未执行 DRC）")
  } else if (result.status === "PARTIAL") {
    lines.push("注意：有 " + result.review + " 条规则待复核，不可将本次结果视为完整覆盖。")
  } else {
    lines.push("全部 " + result.review + " 条规则待复核，未生成 pattern.gds。")
  }
  if (result.reviews.length > 0) {
    for (const item of result.reviews.slice(0, 10)) {
      const span = item.sourceLine === item.endLine ? "第 " + item.sourceLine + " 行" : "第 " + item.sourceLine + "-" + item.endLine + " 行"
      lines.push("- " + item.id + "（" + span + "）: " + item.error)
    }
    if (result.review > 10) {
      lines.push("其余待复核项请查看本地 manifest.json。")
    }
  }
  lines.push("本地任务 " + result.job)
  return lines.join("\n")
}

const plugin: AgentPlugin = {
  name: "qa-pattern", manifest: { capabilities: ["tools", "commands"] },
  setup(api, ctx) {
    const root = ctx.workspaceInfo?.rootPath || ctx.cwd
    api.registerTool(createTool({
      name: "qa_generate_gds",
      description: "Generate Good and Bad cells from the local workspace rules.md via rule.json and pattern.json. For the reviewed public Vn.3 profile optionally supply six clause IDs in bindings. On VIA_ROLE_CONFLICT ask for review, never retry without bindings. Never send raw rule text. Report unsupported lines for human review. No DRC.",
      inputSchema: {
        type: "object", properties: {
          bindings: {
            type: "object", required: roles,
            properties: Object.fromEntries(roles.map(role => [role, { type: "string", enum: roles.map((_, i) => "E" + (i + 1)) }])), additionalProperties: false,
          },
        }, additionalProperties: false,
      },
      async execute(input: unknown, context) {
        if (!input || typeof input !== "object" || Array.isArray(input) || Object.keys(input).some(k => k !== "bindings")) return invalid
        if ("bindings" in input) {
          if (!valid(input.bindings)) return invalid
          return generate(root || context.cwd, context.signal, input.bindings)
        }
        return generate(root || context.cwd, context.signal)
      },
    }))
    api.registerTool(createTool({
      name: "qa_compile_batch",
      description: "Compile a local workspace .md rule file (default rules.md) with the batch QA compiler (Layer definitions, boolean expressions, when/tier/except clauses) into independently verified per-rule JSON contracts, manifest.json and combined pattern.gds. Never pass raw rule text or paths; optional source must be a single-segment .md filename in the workspace root. On PARTIAL or NEEDS_REVIEW report every review item and never claim complete coverage. No DRC.",
      inputSchema: {
        type: "object",
        properties: {
          source: { type: "string", pattern: "^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\\.md$" },
        },
        additionalProperties: false,
      },
      async execute(input: unknown, context) {
        if (!input || typeof input !== "object" || Array.isArray(input) || Object.keys(input).some(k => k !== "source")) return invalid
        const rec = input as Record<string, unknown>
        if ("source" in rec && !validSourceName(rec.source)) return invalid
        return compileBatch(root || context.cwd, context.signal, rec.source as string | undefined)
      },
    }))
    api.registerTool(createTool({
      name: "qa_analyze_rules",
      description: "Dry-run capability and gap analysis on a local workspace .md rule file (default rules.md) without writing GDS. Returns sanitized readiness counts, error codes and remediation routes (REUSE, REVIEW_SEMANTICS, EXTEND_OPERATOR). Optional source must be a single-segment .md filename in the workspace root.",
      inputSchema: {
        type: "object",
        properties: {
          source: { type: "string", pattern: "^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\\.md$" },
        },
        additionalProperties: false,
      },
      async execute(input: unknown, context) {
        if (!input || typeof input !== "object" || Array.isArray(input) || Object.keys(input).some(k => k !== "source")) return invalid
        const rec = input as Record<string, unknown>
        if ("source" in rec && !validSourceName(rec.source)) return invalid
        return analyzeBatch(root || context.cwd, context.signal, rec.source as string | undefined)
      },
    }))
    api.registerCommand({
      name: "qa-gds", description: "将工作区 rules.md 转成 Good / Bad Pattern 和 GDS",
      async handler(input) {
        const ids = input.trim().split(/\s+/)
        let proposal: Record<string, string> | undefined
        if (input.trim()) {
          proposal = Object.fromEntries(roles.map((role, i) => [role, ids[i]]))
          if (ids.length !== 6 || !valid(proposal)) return "用法 /qa-gds 或 /qa-gds <base1 baseN end adjacent exception advice 对应的六个证据号>"
        }
        const result = await generate(root, undefined, proposal)
        if (result.status === "NEEDS_REVIEW") return "rules.md " + (result.line ? "第 " + result.line + " 行 " : "") + result.error + "，未生成文件。"
        if (result.status !== "GENERATED") return "生成失败，请检查工作区、KLayout 以及 QA_PYTHON / QA_OUTPUT_DIR 或 ~/Documents/Cline/qa-pattern.json。"
        return [result.rules + " 条规则 · Good " + result.good + " · Bad " + result.bad,
          "rule.json → pattern.json → pattern.gds", "本地任务 " + result.job].join("\n")
      },
    })
    api.registerCommand({
      name: "qa-batch", description: "用批量编译器编译工作区 .md 规则文件并独立校验合并后的 GDS",
      async handler(input) {
        const arg = input.trim()
        if (arg && !validSourceName(arg)) return "用法 /qa-batch 或 /qa-batch <工作区根目录下的 .md 文件名>"
        return formatBatchReply(await compileBatch(root, undefined, arg || undefined))
      },
    })
  },
}
export default plugin
