import { execFile } from "node:child_process"
import { isAbsolute } from "node:path"
import { fileURLToPath } from "node:url"
import { promisify } from "node:util"
import { createTool, type AgentPlugin } from "@cline/core"
import legacy from "./qa-pattern.ts"

const run = promisify(execFile)
const script = fileURLToPath(new URL("./engine/demo.py", import.meta.url))
const unavailable = { status: "INCONCLUSIVE", error: "ENGINE_UNAVAILABLE" } as const
const invalid = { status: "INCONCLUSIVE", error: "USE_SPACING_OR_BOOLEAN" } as const

// Accept no paths, raw documents, command strings or private geometry from the model.
async function demo(suite: unknown, signal?: AbortSignal) {
  if (suite !== "spacing" && suite !== "boolean") return invalid
  const python = process.env.QA_PYTHON
  const out = process.env.QA_OUTPUT_DIR
  if (!python || !out || !isAbsolute(python) || !isAbsolute(out)) return unavailable
  try {
    const { stdout } = await run(python, ["-I", "-B", script, suite], {
      env: { QA_OUTPUT_DIR: out },
      maxBuffer: 8192, timeout: 20000, signal,
    })
    const result = JSON.parse(stdout)
    const count = suite === "spacing" ? 6 : 8
    if (result.suite !== suite || result.synthetic !== true || result.total !== count ||
        typeof result.job !== "string" || !/^[a-f0-9]{32}$/.test(result.job) ||
        !Number.isInteger(result.violations) || result.violations < 0 || result.violations > count ||
        !Array.isArray(result.mismatches) || result.mismatches.length > count ||
        result.status !== (result.mismatches.length ? "MISMATCH" : "MATCH")) return unavailable
    return {
      suite, synthetic: true, job: result.job as string, total: count,
      violations: result.violations as number, mismatches: result.mismatches.length as number,
      status: result.status as "MATCH" | "MISMATCH",
    }
  } catch {
    return unavailable
  }
}

const plugin: AgentPlugin = {
  name: "qa-pattern",
  manifest: { capabilities: ["tools", "commands"] },
  async setup(api, ctx) {
    await legacy.setup?.(api, ctx)
    api.registerTool(createTool({
      name: "qa_drc_demo",
      description: "Write synthetic GDS locally, read it back and run KLayout space or derived width checks. No PDK input. MATCH includes expected violations.",
      inputSchema: {
        type: "object", additionalProperties: false,
        properties: { suite: { type: "string", enum: ["spacing", "boolean"] } },
        required: ["suite"],
      },
      async execute(input: unknown, context) {
        if (!input || typeof input !== "object" || Array.isArray(input) ||
            !Object.hasOwn(input, "suite") || Object.keys(input).length !== 1) return invalid
        return demo((input as { suite: unknown }).suite, context.signal)
      },
    }))
    api.registerCommand({
      name: "qa-demo",
      description: "合成 GDS 与 KLayout 验证。用法 /qa-demo spacing 或 /qa-demo boolean",
      async handler(input) {
        const result = await demo(input.trim())
        if ("error" in result) return result.error === "USE_SPACING_OR_BOOLEAN"
          ? "用法 /qa-demo spacing 或 /qa-demo boolean"
          : "INCONCLUSIVE · 请检查本地 QA_PYTHON、KLayout 和 QA_OUTPUT_DIR。"
        return [
          `合成规则 ${result.suite} · ${result.status}`,
          `共 ${result.total} 例，实际违规 ${result.violations} 例，与预期不符 ${result.mismatches} 例。`,
          `本地任务 ${result.job}`,
        ].join("\n")
      },
    })
  },
}
export default plugin
