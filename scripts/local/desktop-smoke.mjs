import assert from "node:assert/strict"
import { mkdtempSync, readFileSync } from "node:fs"
import { resolve, dirname } from "node:path"
import {createServer} from "node:net"
const base = resolve(import.meta.dir, "../cline/apps/examples/desktop-app/src-tauri/bin")
const cli = resolve(base, "cline-cli-aarch64-apple-darwin")
const bundle = resolve(base, "desktop-backend/index.js")
const work = resolve(import.meta.dir, "demo")
const root = mkdtempSync(resolve(import.meta.dir, "transport-"))
// Mirror Desktop's session-test-helpers.ts, restricted to this disposable test profile.
process.env.CLINE_DATA_DIR = root + "/data"
const { trustWorkspace } = await import("../cline/sdk/packages/shared/dist/storage/index.js")
trustWorkspace(work)
const port = await new Promise(resolve => {
  const s = createServer()
  s.listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(()=>resolve(p)) })
})
const discovery = root + "/hub.json"
const child = Bun.spawn([cli, "run", "--use-system-ca", "--no-env-file", bundle], {
  cwd: dirname(bundle), stdout: "pipe", stderr: "inherit",
  env: {PATH:process.env.PATH, QA_OUTPUT_DIR:process.env.QA_OUTPUT_DIR, QA_PYTHON:process.env.QA_PYTHON,
    CLINE_DIR:root, CLINE_DATA_DIR:root+"/data", CLINE_HUB_DISCOVERY_PATH:discovery,
    CLINE_HUB_PORT:String(port), CLINE_TRUST_WORKSPACE:"1", CLINE_NO_AUTO_UPDATE:"1",
    CLINE_TELEMETRY_DISABLED:"1", BUN_BE_BUN:"1", CLINE_DESKTOP_CLI_PATH:cli,
    CLINE_DESKTOP_WORKSPACE_ROOT:work }
})
const messages = []
let socket
async function until(fn) {
  const end = Date.now()+25000
  while (Date.now()<end) {
    const result = fn()
    if (result) return result
    if (child.exitCode!==null) throw Error("Desktop backend exited")
    await Bun.sleep(60)
  }
  throw Error("Timeout")
}
async function call(command,args) {
  const id=crypto.randomUUID()
  socket.send(JSON.stringify({type:"command",id,command,args}))
  const response=await until(()=>messages.find(m=>m.id===id))
  if(!response.ok) throw Error(response.error)
  return response.result
}
try {
  let endpoint, buf=""
  void (async()=>{for await(const data of child.stdout) {
    buf+=new TextDecoder().decode(data)
    let parts=buf.split("\n")
    buf=parts.pop()
    for(const line of parts){try {const msg=JSON.parse(line); if(msg.type==="ready") endpoint=msg.wsEndpoint}catch{}}
  }})()
  socket=new WebSocket(await until(()=>endpoint), {headers:{Origin:"http://localhost:3125"}})
  socket.onmessage=e=>messages.push(JSON.parse(String(e.data)))
  await until(()=>messages.find(m=>m.event?.name==="hub_status" && m.event.payload.state==="ready"))
  const catalog=await call("list_plugin_commands",{workspacePath:work})
  console.log("catalog",catalog)
  assert(catalog.commands.some(c=>c.name==="qa-gds"))
  assert(await call("is_workspace_trusted",{path:work}))
  const {sessionId}=await call("chat_session_command",{request:{action:"start",config:{
    provider:"openai", model:"qa-local",baseUrl:"http://127.0.0.1:1/v1",apiKey:"local-test-only",
    workspaceRoot:work,cwd:work,mode:"act",enableTools:true,
  }}})
  if(process.argv.includes("--panel")){
    const result=await call("qa_pattern_run",{action:"generate"})
    assert.equal(result.batch?.rules.length,5,JSON.stringify(result).slice(0,180))
    assert.equal(result.batch.cases.length,30)
    const loaded=await call("qa_pattern_run",{action:"load",job:result.batch.job})
    assert.deepEqual(loaded,result)
    assert.equal((await call("qa_pattern_run",{action:"load",job:"../outside"})).error,"INVALID")
    console.log("Generated and reloaded 30 cells",result.batch.job)
  }
  const ans=await call("chat_session_command",{request:{action:"send",sessionId,prompt:"/qa-gds"}})
  assert(ans.commandHandled)
  const event=await until(()=>messages.find(m=>m.event?.name==="chat_command_output"))
  console.log(event.event.payload.text)
  assert(event.event.payload.text.includes("Good 20 · Bad 10"))
} finally {
  socket?.close()
  child.kill()
  await child.exited
  try{const hub=JSON.parse(readFileSync(discovery,"utf8")); if(hub.port===port) process.kill(hub.pid,"SIGTERM")}catch{}
}
