import assert from "node:assert/strict"
import { copyFileSync, mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join, resolve } from "node:path"
import { runQaPattern } from "../desktop/qa-pattern.ts"

const repoRoot = resolve(import.meta.dir, "..")
const entry = join(repoRoot, "index.ts")
const cwd = mkdtempSync(join(tmpdir(), "qa-sidecar-"))

try {
  // 1. Batch compiler workflow through Desktop sidecar
  copyFileSync(join(repoRoot, "examples/batch/rules.md"), join(cwd, "rules.md"))
  const compiled = await runQaPattern(cwd, entry, { action: "compile_batch" })
  assert(compiled.batch && "mode" in compiled.batch && compiled.batch.mode === "batch", JSON.stringify(compiled))
  assert.equal(compiled.batch.status, "GENERATED")
  assert.equal(compiled.batch.summary.total, 3)
  assert.equal(compiled.batch.summary.compiled, 3)
  assert.equal(compiled.batch.summary.cases, 194)
  assert.equal(Object.keys(compiled.batch.details).length, 3)

  // 2. Reload batch job by ID and fetch single compiled rule on demand
  const reloaded = await runQaPattern(cwd, entry, { action: "load", job: compiled.batch.job })
  assert.deepEqual(reloaded, compiled)

  const ruleDetail = await runQaPattern(cwd, entry, {
    action: "load_rule",
    job: compiled.batch.job,
    ordinal: 1,
  })
  assert(ruleDetail.detail)
  assert.equal(ruleDetail.detail.id, "S.17")
  assert.equal(ruleDetail.detail.pivots.length, 5)
  assert.equal(ruleDetail.detail.cases.length, 170)

  // 3. Reject invalid/traversal requests
  assert.deepEqual(await runQaPattern(cwd, entry, { action: "load", job: "../escape" }), { error: "INVALID" })
  assert.deepEqual(
    await runQaPattern(cwd, entry, { action: "load_rule", job: compiled.batch.job, ordinal: 999 }),
    { error: "INVALID" },
  )

  // 4. Legacy standard workflow still works seamlessly
  copyFileSync(join(repoRoot, "examples/rules.md"), join(cwd, "rules.md"))
  const legacy = await runQaPattern(cwd, entry, { action: "generate" })
  assert(legacy.batch && !("mode" in legacy.batch), JSON.stringify(legacy))
  assert.equal(legacy.batch.rules.length, 5)
  assert.equal(legacy.batch.cases.length, 30)

  // 5. Partial batch still loads cleanly with needs_review diagnostics
  writeFileSync(join(cwd, "rules.md"), "Grid: 5 nm\n- OK: width(A) >= 15 nm\n- Bad: width(A NOT A) >= 20 nm\n")
  const partial = await runQaPattern(cwd, entry, { action: "compile_batch" })
  assert(partial.batch && "mode" in partial.batch && partial.batch.mode === "batch")
  assert.equal(partial.batch.status, "PARTIAL")
  assert.equal(partial.batch.summary.compiled, 1)
  assert.equal(partial.batch.summary.review, 1)

  // 6. list_sources & custom .md source selection with traversal rejection
  copyFileSync(join(repoRoot, "examples/open-pdk/asap7-m1-m3.md"), join(cwd, "asap7.md"))
  const listed = await runQaPattern(cwd, entry, { action: "list_sources" })
  assert.deepEqual(listed.sources, ["rules.md", "asap7.md"])

  const customCompiled = await runQaPattern(cwd, entry, { action: "compile_batch", source: "asap7.md" })
  assert(customCompiled.batch && "mode" in customCompiled.batch && customCompiled.batch.mode === "batch")
  assert.equal(customCompiled.batch.source, "asap7.md")
  assert.equal(customCompiled.batch.summary.total, 9)
  assert.deepEqual(await runQaPattern(cwd, entry, { action: "compile_batch", source: "../evil.md" }), { error: "INVALID" })

  console.log("Desktop sidecar batch + legacy OK", compiled.batch.job)
} finally {
  rmSync(cwd, { recursive: true, force: true })
}
