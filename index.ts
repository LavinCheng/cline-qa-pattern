import { execFile } from "node:child_process"
import { isAbsolute } from "node:path"
import { fileURLToPath } from "node:url"
import { promisify } from "node:util"
import { createTool, type AgentPlugin } from "@cline/core"

const run = promisify(execFile)
const script = fileURLToPath(new URL("./engine/patterns.py", import.meta.url))
const unavailable = { status: "UNAVAILABLE", error: "ENGINE" } as const

async function generate(cwd?: string, signal?: AbortSignal) {
  const python = process.env.QA_PYTHON
  const out = process.env.QA_OUTPUT_DIR
  if (!cwd || !isAbsolute(cwd) || !python || !isAbsolute(python) || !out || !isAbsolute(out)) return unavailable
  try {
    const {stdout} = await run(python, ["-I", "-B", script], {
      cwd, env:{ QA_OUTPUT_DIR:out }, signal, timeout:20000, maxBuffer:8192,
    })
    const r = JSON.parse(stdout)
    if (r.status === "NEEDS_REVIEW" && Number.isInteger(r.line) && r.line >= 0 &&
        typeof r.error === "string" && /^[A-Z_]{1,32}$/.test(r.error)) {
      return {status:"NEEDS_REVIEW", error:r.error as string, line:r.line as number} as const
    }
    if (r.status !== "GENERATED" || typeof r.job !== "string" || !/^[a-f0-9]{32}$/.test(r.job) ||
      !Number.isInteger(r.rules) || r.rules<1 || r.rules>200 || r.good!==4*r.rules || r.bad!==2*r.rules) return unavailable
    return {status:"GENERATED",job:r.job as string,rules:r.rules as number, good:r.good as number,bad:r.bad as number} as const
  } catch { return unavailable }
}

const plugin: AgentPlugin = {
  name:"qa-pattern", manifest:{capabilities:["tools","commands"]},
  setup(api,ctx) {
    const root = ctx.workspaceInfo?.rootPath || ctx.cwd
    api.registerTool(createTool({
      name:"qa_generate_gds",
      description:"Generate Good and Bad cells from the local workspace rules.md via rule.json and pattern.json. Never send raw rule text. Report unsupported lines for human review. No DRC.",
      inputSchema:{type:"object",properties:{},additionalProperties:false},
      async execute(input:unknown,context) {
        if (!input || typeof input!=="object" || Array.isArray(input) || Object.keys(input).length) return {status:"INVALID_INPUT"}
        return generate(root || context.cwd,context.signal)
      },
    }))
    api.registerCommand({
      name:"qa-gds",description:"将工作区 rules.md 转成 Good / Bad Pattern 和 GDS",
      async handler(input) {
        if (input.trim()) return "请在工作区保存 rules.md，然后输入 /qa-gds，无需参数。"
        const result=await generate(root)
        if (result.status==="NEEDS_REVIEW") return "rules.md "+(result.line?"第 "+result.line+" 行 ":"")+result.error+"，未生成文件。"
        if (result.status!=="GENERATED") return "生成失败，请检查工作区、QA_PYTHON、KLayout 和 QA_OUTPUT_DIR。"
        return [result.rules+" 条规则 · Good "+result.good+" · Bad "+result.bad,
          "rule.json → pattern.json → pattern.gds","本地任务 "+result.job].join("\n")
      },
    })
  },
}
export default plugin
