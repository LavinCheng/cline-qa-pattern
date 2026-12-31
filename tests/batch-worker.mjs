import assert from "node:assert/strict"
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join, resolve } from "node:path"
import {
  createContributionRegistry,
  resolveAndLoadAgentPlugins,
  resolvePluginSkillDirectoriesFromPaths,
} from "@cline/core"

const repoRoot = resolve(import.meta.dir, "..")
const pluginEntry = join(repoRoot, "index.ts")
const cwd = mkdtempSync(join(tmpdir(), "qa-batch-"))

const skillDirs = resolvePluginSkillDirectoriesFromPaths([pluginEntry])
assert.equal(skillDirs.length, 1, `Expected bundled skills dir, got ${JSON.stringify(skillDirs)}`)
assert.equal(skillDirs[0], join(repoRoot, "skills"))
assert(existsSync(join(skillDirs[0], "qa-pattern", "SKILL.md")))

const loaded = await resolveAndLoadAgentPlugins({
  cwd,
  pluginPaths: [pluginEntry],
  mode: "worker",
  client: { name: "cline-desktop" },
  session: { sessionId: "qa-batch-test" },
  policy: { "*": { enabled: false }, "qa-pattern": { enabled: true } },
})

try {
  assert.deepEqual(loaded.failures, [])
  const registry = createContributionRegistry({ extensions: loaded.extensions })
  await registry.initialize()
  const { tools, commands } = registry.getRegistrySnapshot()

  const batchTool = tools.find((t) => t.name === "qa_compile_batch")
  const analyzeTool = tools.find((t) => t.name === "qa_analyze_rules")
  const batchCmd = commands.find((c) => c.name === "qa-batch")
  assert(batchTool, "qa_compile_batch tool must be registered")
  assert(analyzeTool, "qa_analyze_rules tool must be registered")
  assert(batchCmd, "qa-batch command must be registered")
  assert(tools.some((t) => t.name === "qa_generate_gds"), "legacy qa_generate_gds must stay registered")
  assert(commands.some((c) => c.name === "qa-gds"), "legacy qa-gds must stay registered")

  const ctx = { agentId: "qa", iteration: 1, sessionId: "qa-batch-test" }

  // 1. Reject unexpected parameters and missing rules.md
  assert.equal((await batchTool.execute({ path: "rules.md" }, ctx)).status, "INVALID_INPUT")
  assert.equal((await batchTool.execute({ source: "../evil.md" }, ctx)).status, "INVALID_INPUT")
  assert.equal((await analyzeTool.execute({ path: "rules.md" }, ctx)).status, "INVALID_INPUT")
  assert.equal((await analyzeTool.execute({ source: "sub/a.md" }, ctx)).status, "INVALID_INPUT")
  const missing = await batchTool.execute({}, ctx)
  assert.deepEqual(missing, { status: "NEEDS_REVIEW", error: "BAD_FILE", line: 0 })

  // 2. Full valid batch example (dry-run analyze + compile)
  copyFileSync(join(repoRoot, "examples/batch/rules.md"), join(cwd, "rules.md"))
  const analyzed = await analyzeTool.execute({}, ctx)
  assert.equal(analyzed.status, "READY")
  assert.equal(analyzed.total, 3)
  assert.equal(analyzed.ready, 3)
  assert.equal(analyzed.gaps, 0)
  assert.deepEqual(analyzed.routes, { REUSE: 3 })
  const generated = await batchTool.execute({}, ctx)
  assert.equal(generated.status, "GENERATED")
  assert.equal(generated.profile, "batch")
  assert.equal(generated.total, 3)
  assert.equal(generated.compiled, 3)
  assert.equal(generated.review, 0)
  assert.equal(generated.cases, 194)
  assert.deepEqual(generated.reviews, [])
  assert.equal(generated.reviewsTruncated, false)

  const jobDir = join(process.env.QA_OUTPUT_DIR, generated.job)
  assert(existsSync(join(jobDir, "manifest.json")))
  assert(existsSync(join(jobDir, "pattern.gds")))
  const manifest = JSON.parse(readFileSync(join(jobDir, "manifest.json"), "utf8"))
  assert.equal(manifest.status, "GENERATED")

  // 3. Slash command happy path, custom source file & argument rejection
  assert.match(await batchCmd.handler("../evil.md"), /用法 \/qa-batch/)
  const reply = await batchCmd.handler("")
  assert.match(reply, /3\/3 条规则已编译 · 194 个用例/)
  assert.match(reply, /未执行 DRC/)

  copyFileSync(join(repoRoot, "examples/open-pdk/asap7-m1-m3.md"), join(cwd, "custom.md"))
  const customTool = await batchTool.execute({ source: "custom.md" }, ctx)
  assert.equal(customTool.status, "GENERATED")
  assert.equal(customTool.total, 9)
  const customManifest = JSON.parse(readFileSync(join(process.env.QA_OUTPUT_DIR, customTool.job, "manifest.json"), "utf8"))
  assert.equal(customManifest.source, "custom.md")
  const customReply = await batchCmd.handler("custom.md")
  assert.match(customReply, /9\/9 条规则已编译/)

  // 4. Partial batch isolates per-rule errors and warns about incomplete coverage
  writeFileSync(
    join(cwd, "rules.md"),
    "Grid: 5 nm\n- OK: width(A) >= 15 nm\n- Bad: width(A NOT A) >= 20 nm\n",
  )
  const partial = await batchTool.execute({}, ctx)
  assert.equal(partial.status, "PARTIAL")
  assert.equal(partial.compiled, 1)
  assert.equal(partial.review, 1)
  assert.deepEqual(partial.reviews, [{ id: "Bad", sourceLine: 3, endLine: 3, error: "REDUNDANT_MASK" }])
  const partialReply = await batchCmd.handler("")
  assert.match(partialReply, /不可将本次结果视为完整覆盖/)
  assert.match(partialReply, /REDUNDANT_MASK/)

  // 5. Document-wide error aborts without creating a job
  writeFileSync(join(cwd, "rules.md"), "Layer A = B\nLayer B = A\n- R1: width(A) >= 10 nm\n")
  const globalErr = await batchTool.execute({}, ctx)
  assert.deepEqual(globalErr, { status: "NEEDS_REVIEW", error: "LAYER_CYCLE", line: 1 })

  console.log("Batch worker, slash command and bundled skill OK", generated.job)
} finally {
  await loaded.shutdown?.()
  rmSync(cwd, { recursive: true, force: true })
}

// 6. Verify zero-env-var fallback via workspace .cline/qa-pattern.json
const savedPy = process.env.QA_PYTHON
const savedOut = process.env.QA_OUTPUT_DIR
const cfgCwd = mkdtempSync(join(tmpdir(), "qa-cfg-"))
const cfgOut = mkdtempSync(join(tmpdir(), "qa-cfg-out-"))
let cfgLoaded
try {
  delete process.env.QA_PYTHON
  delete process.env.QA_OUTPUT_DIR
  mkdirSync(join(cfgCwd, ".cline"), { recursive: true })
  writeFileSync(
    join(cfgCwd, ".cline", "qa-pattern.json"),
    JSON.stringify({ python: savedPy, outputDir: cfgOut }),
  )
  copyFileSync(join(repoRoot, "examples/open-pdk/asap7-m1-m3.md"), join(cfgCwd, "rules.md"))
  cfgLoaded = await resolveAndLoadAgentPlugins({
    cwd: cfgCwd,
    pluginPaths: [pluginEntry],
    mode: "worker",
    client: { name: "cline-desktop" },
    session: { sessionId: "qa-cfg-test" },
    policy: { "*": { enabled: false }, "qa-pattern": { enabled: true } },
  })
  assert.deepEqual(cfgLoaded.failures, [])
  const reg2 = createContributionRegistry({ extensions: cfgLoaded.extensions })
  await reg2.initialize()
  const tool2 = reg2.getRegistrySnapshot().tools.find((t) => t.name === "qa_compile_batch")
  const res2 = await tool2.execute({}, { agentId: "qa", iteration: 1, sessionId: "qa-cfg-test" })
  assert.equal(res2.status, "GENERATED")
  assert.equal(res2.total, 9)
  assert(existsSync(join(cfgOut, res2.job, "manifest.json")))
  console.log("Zero-env qa-pattern.json fallback OK", res2.job)
} finally {
  if (savedPy !== undefined) process.env.QA_PYTHON = savedPy
  if (savedOut !== undefined) process.env.QA_OUTPUT_DIR = savedOut
  await cfgLoaded?.shutdown?.()
  rmSync(cfgCwd, { recursive: true, force: true })
  rmSync(cfgOut, { recursive: true, force: true })
}
