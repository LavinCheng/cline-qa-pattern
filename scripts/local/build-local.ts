import {compileCliBinary} from "../cline/apps/cli/script/compile-binary"
import {cpSync, mkdirSync} from "node:fs"
import {resolve} from "node:path"
const app = resolve(import.meta.dir, "../cline/apps/examples/desktop-app")
const dir = resolve(app, "src-tauri/bin")
const backend = resolve(dir, "desktop-backend")
mkdirSync(backend, {recursive:true})
cpSync(resolve(app, "../../../sdk/packages/core/dist/plugin-runtime"), resolve(backend, "plugin-runtime"), {recursive:true})
await compileCliBinary({bunTarget:"bun-darwin-arm64",outfile:resolve(dir,"cline-cli-aarch64-apple-darwin"),autoloadLaunchDirectoryConfig:false,execArgv:["--use-system-ca"]})
const result = await Bun.build({entrypoints:[resolve(app,"sidecar/index.ts")],minify:true,target:"bun",outdir:backend})
if(!result.success) throw new AggregateError(result.logs)
console.log("Compiled local macOS CLI and Desktop backend")
