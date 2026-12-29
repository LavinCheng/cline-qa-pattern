import assert from "node:assert/strict"
import { mkdtempSync, copyFileSync, rmSync, readdirSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { resolveAndLoadAgentPlugins, createContributionRegistry } from "@cline/core"

const cwd = mkdtempSync(join(tmpdir(),"qa-rules-"))
const loaded = await resolveAndLoadAgentPlugins({
  cwd, pluginPaths: [join(import.meta.dir,"../index.ts")], mode: "worker", client: {name:"cline-desktop"},
  session:{sessionId:"qa-test"},policy:{"*":{enabled:false},"qa-pattern":{enabled:true}},
})
try {
  assert.deepEqual(loaded.failures,[])
  const registry=createContributionRegistry({extensions:loaded.extensions})
  await registry.initialize()
  const {tools,commands}=registry.getRegistrySnapshot()
  const tool=tools.find(t=>t.name==="qa_generate_gds")
  const ctx={agentId:"qa",iteration:1,sessionId:"qa-test"}
  assert.equal((await tool.execute({path:"other"},ctx)).status,"INVALID_INPUT")
  assert.equal((await tool.execute({},ctx)).error,"BAD_FILE")
  copyFileSync(join(import.meta.dir,"../examples/rules.md"),join(cwd,"rules.md"))
  const result=await tool.execute({},ctx)
  assert.equal(result.status,"GENERATED")
  assert.equal(result.rules,5)
  assert.deepEqual(readdirSync(join(process.env.QA_OUTPUT_DIR,result.job)).sort(),["pattern.gds","pattern.json","rule.json"])
  const reply=await commands.find(c=>c.name==="qa-gds").handler("")
  assert.match(reply,/Good 20 · Bad 10/)
  console.log("Worker and slash command OK",result.job)
} finally {await loaded.shutdown?.();rmSync(cwd,{recursive:true,force:true})}
