// Run with Bun and a compiled @cline/core in the developer environment.
import assert from "node:assert/strict"
import { fileURLToPath } from "node:url"
import { resolveAndLoadAgentPlugins, createContributionRegistry } from "@cline/core"

const cwd = fileURLToPath(new URL("../", import.meta.url))
const loaded = await resolveAndLoadAgentPlugins({
  cwd, pluginPaths: [cwd], mode: "worker", client: { name: "cline-desktop" },
  session: {sessionId: "qa-synthetic-test"},
  policy: {"*": false, "qa-pattern": true},
})
try {
  assert.deepEqual(loaded.failures, [])
  const registry = createContributionRegistry({ extensions: loaded.extensions })
  await registry.initialize()
  const { tools, commands } = registry.getRegistrySnapshot()
  const findTool = name => tools.find(t => t.name === name)
  const ctx = { agentId: "qa", iteration: 1, sessionId: "qa-synthetic-test" }
  const demo = findTool("qa_drc_demo")
  assert.ok(demo)
  const run = await demo.execute({ suite: "boolean" }, ctx)
  assert.equal(run.status, "MATCH", JSON.stringify(run))
  assert.equal(run.total, 8)
  assert.equal(run.violations, 2)
  const denied = await demo.execute({ suite: "boolean", path: "ignored" }, ctx)
  assert.equal(denied.status, "INCONCLUSIVE")
  const command = commands.find(c => c.name === "qa-demo")
  const reply = await command.handler("spacing")
  assert.match(reply, /spacing · MATCH/)
  const cases = await findTool("qa_pattern_generate").execute({suite:"spacing"}, ctx)
  assert.equal(cases.count, 3)
  const partial = await findTool("qa_pattern_compare").execute({
    suite: "spacing", results: [{id: "S_LOW", actual: "FAIL"}],
  }, ctx)
  assert.equal(partial.status, "INCOMPLETE")
  console.log(run, reply, partial)
} finally {
  await loaded.shutdown?.()
}
