// One public fixture only. Never interpolate a user's workspace rules into the prompt.
import assert from "node:assert/strict"
import { createHash } from "node:crypto"
import { execFile } from "node:child_process"
import { promisify } from "node:util"
import { readFileSync, mkdtempSync, writeFileSync, rmSync } from "node:fs"
import { join, resolve } from "node:path"
import { tmpdir } from "node:os"
import { resolveAndLoadAgentPlugins, createContributionRegistry } from "@cline/core"

const root = resolve(import.meta.dir,"..")
const source = readFileSync(join(root,"examples/vn3/rules.md"),"utf8")
assert.equal(createHash("sha256").update(source).digest("hex"),
  "d0c8c186ec47c9a857837c88f3ca06d21ab5eb3f577f5d85db1df3436a90f6cb")
const keys = ["base1","baseN","end","adjacent","exception","advice"]
const prompt = "仅分类下列公开规则条款。不要使用任何工具。只返回一个紧凑JSON对象，所有值是条款号字符串E1到E6，各用一次，无Markdown。键名是base1(第一层基础下限)、baseN(高层基础下限)、end(线端要求)、adjacent(相邻侧联动)、exception(线端例外)、advice(不参与强制判定)。不计算坐标。\n"+source

async function predict(){
  if(process.argv[2]==="--replay") return JSON.parse(readFileSync(process.argv[3],"utf8"))
  if(process.argv[2]!=="--live") throw Error("Specify --live or --replay <prediction.json>")
  const cli=resolve(root,"../.cline-qa-local/run-cli.command")
  const pending=promisify(execFile)(cli,["--provider","openai-codex-cli","--model","gpt-6-luna",
    "--thinking","low","--auto-approve","false","--json",prompt],{timeout:120000,maxBuffer:1048576})
  pending.child.stdin?.end()
  const {stdout}=await pending
  for(const line of stdout.split("\n")){
    if(!line.startsWith("{"))continue
    const r=JSON.parse(line)
    if(r.type==="run_result"){
      assert.equal(r.model.id,"gpt-6-luna")
      assert.equal(r.finishReason,"completed")
      return JSON.parse(r.text.trim().replace(/^```json\s*|\s*```$/g,""))
    }
  }
  throw Error("No model output")
}

const bindings=await predict()
assert.deepEqual(Object.keys(bindings).sort(),[...keys].sort())
assert.deepEqual(Object.values(bindings).sort(),["E1","E2","E3","E4","E5","E6"])
const cwd=mkdtempSync(join(tmpdir(),"public-vn3-"))
writeFileSync(join(cwd,"rules.md"),source)
const loaded=await resolveAndLoadAgentPlugins({cwd,pluginPaths:[join(root,"index.ts")],mode:"worker",
  session:{sessionId:"vn3"},client:{name:"cline-desktop"},policy:{"*":{enabled:false},"qa-pattern":{enabled:true}}})
try{
  assert.deepEqual(loaded.failures,[])
  const reg=createContributionRegistry({extensions:loaded.extensions})
  await reg.initialize()
  const tool=reg.getRegistrySnapshot().tools.find(t=>t.name==="qa_generate_gds")
  const ctx={agentId:"vn3",iteration:1,sessionId:"vn3"}
  const result=await tool.execute({bindings},ctx)
  assert.equal(result.status,"GENERATED",JSON.stringify(result))
  assert.equal(result.good,140)
  assert.equal(result.bad,140)
  const corrupted={...bindings,end:bindings.advice,advice:bindings.end}
  const reject=await tool.execute({bindings:corrupted},ctx)
  assert.equal(reject.error,"VIA_ROLE_CONFLICT")
  console.log(JSON.stringify({mode:process.argv[2],bindings,result,negativeControl:reject.error}))
}finally{
  await loaded.shutdown?.()
  rmSync(cwd,{recursive:true,force:true})
}
