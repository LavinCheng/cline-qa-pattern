# Cline 原生插件如何加载和执行 QA Pattern

本说明依据本地检出的 [Cline 9989d14323](https://github.com/cline/cline/tree/9989d14323e87ca176c90916100e9437751b9129) 和本仓库的 [MVP 入口](../index.ts)。不同版本的插件接口可能有变化。

**业务代码可以独立于 Cline 开发。** Cline 在运行时从工作区发现插件，加载入口并注册工具和命令。只把两个源码仓库放在同一目录不会建立关联。当前 QA Pattern 专属侧栏还依赖 Desktop 宿主补丁，单独安装插件不会出现该页面。

## 1. 先选调用路径

| 工程师的操作 | 实际执行路径 | 模型参与 |
|---|---|---|
| 在支持插件命令的会话中输入 `/qa-gds` | Cline 命令处理器 → `generate()` | 生成逻辑无需模型 |
| 用自然语言要求生成版图 | 模型选择 `qa_generate_gds` → Cline 调度工具 → `execute()` → `generate()` | 取决于适配器、工具权限和模型选择 |
| 在定制 Desktop 点「生成 GDS」 | Webview → `qa_pattern_run` → Sidecar → Worker 工具 `execute({})` → `generate()` | 按钮直接执行 |
| 在面板输入已有任务号 | Sidecar 校验任务目录并读回 JSON | 不重新生成 |

三条生成路径共用同一个 Python 引擎。斜杠命令直接调用共享函数，因此工具和命令都必须经过的校验应放在共享函数或引擎里。只写在工具描述、Skill 或 `execute()` 中的约束无法覆盖所有入口。

## 2. 插件放在哪里

工作区布局如下。这里的工作区是工程师打开的项目，和开发插件的 Git 仓库可以是两个目录。

```text
project/
├── rules.md
└── .cline/plugins/qa-pattern/
    ├── package.json
    ├── index.ts
    ├── engine/
    │   ├── patterns.py
    │   └── via.py
    └── skills/qa-pattern/SKILL.md   # 可选，本文演示，MVP 未交付
```

[package.json](../package.json) 通过 `cline.plugins[].paths` 指定入口。扫描器识别到有效入口后，会停止递归扫描该插件包的其余文件。保留清单可以避免把辅助 TypeScript 文件当成其他插件入口。

```json
{
  "name": "cline-qa-pattern",
  "type": "module",
  "cline": {
    "plugins": [
      { "paths": ["./index.ts"], "capabilities": ["tools", "commands"] }
    ]
  }
}
```

这里有三个不同的名字。移动或改名时要同步检查引用。

| 名字 | 用途 |
|---|---|
| `cline-qa-pattern` | 包名，当前 Desktop 补丁在已启用的插件设置中匹配它 |
| `qa-pattern` | 插件对象的 `name`，也是本项目约定的安装目录名。Sidecar 按此插件名设置 Worker 策略 |
| `qa_generate_gds` / `qa-gds` | 工具名和命令名。注册命令时省略开头的斜杠 |

Cline 还支持另一种带 `plugin.json` 的 Agent Plugins 包，默认在 `.agents/plugins/` 下发现。本项目使用 `.cline/plugins/` 下的 JS/TS 原生插件。即便入口的 TypeScript 类型名为 `AgentPlugin`，仍应按本节的目录与清单安装。

## 3. Cline 源码中的加载链

以下链接均固定到本次核对的 Cline 提交。查问题时按顺序定位。

1. **会话启动。** [local-runtime-bootstrap.ts](https://github.com/cline/cline/blob/9989d14323e87ca176c90916100e9437751b9129/sdk/packages/core/src/services/local-runtime-bootstrap.ts) 在插件扩展启用时调用 `resolveAndLoadAgentPlugins()`，传入工作区、会话、模型、客户端及插件策略。
2. **查找入口。** [paths.ts](https://github.com/cline/cline/blob/9989d14323e87ca176c90916100e9437751b9129/sdk/packages/shared/src/storage/paths.ts) 的 `resolvePluginConfigSearchPaths()` 和 `discoverPluginModulePaths()` 负责搜索工作区、用户级目录和兼容目录，解析包清单或独立模块。
3. **加载与筛选。** [plugin-config-loader.ts](https://github.com/cline/cline/blob/9989d14323e87ca176c90916100e9437751b9129/sdk/packages/core/src/extensions/plugin/plugin-config-loader.ts) 合并显式入口与发现路径，去重并处理禁用项。默认 Worker 模式通过 [PluginRegistry](https://github.com/cline/cline/blob/9989d14323e87ca176c90916100e9437751b9129/sdk/packages/core/src/extensions/plugin/plugin-registry.ts) 的 `loadForSession()` 应用会话策略，返回扩展、诊断和释放方法。
4. **注册能力。** 插件默认导出带 `setup(api, ctx)` 的对象。宿主初始化扩展后，工具和命令出现在注册表中。可以分别找到工具的 `execute` 和命令的 `handler`。手动创建的会话要在 `finally` 中调用相应的 `shutdown()` 或 `release()`。
5. **加载配套 Skill。** 运行时通过 `resolvePluginSkillDirectoriesFromPaths()` 查找声明了入口的包所拥有的 `skills/`，再交给 [user-instruction-config-loader.ts](https://github.com/cline/cline/blob/9989d14323e87ca176c90916100e9437751b9129/sdk/packages/core/src/extensions/config/user-instruction-config-loader.ts) 发现和解析 `SKILL.md`。

Worker 负责隔离插件执行和故障。插件仍能读写文件和启动子进程。只安装审核过的代码，使用可信工作区，另外控制宿主、模型、日志和网络权限。此版本可选的 `sandbox` 子进程模式不应用同一套会话插件策略，不应依赖切换模式实现访问控制。

## 4. 工具、命令和核心算法如何分工

下面是独立的最小注册示例，便于理解 SDK。它只返回固定文本，不会写文件。实际项目请阅读 [index.ts](../index.ts)。

```ts
import { createTool, type AgentPlugin } from "@cline/core"

const plugin: AgentPlugin = {
  name: "qa-example",
  manifest: { capabilities: ["tools", "commands"] },
  setup(api) {
    const check = () => "QA plugin ready"
    api.registerTool(createTool({
      name: "qa_example_check",
      description: "Check whether the QA example plugin is available.",
      inputSchema: { type: "object", properties: {}, additionalProperties: false },
      async execute() { return { message: check() } },
    }))
    api.registerCommand({
      name: "qa-example-check",
      description: "检查示例插件",
      async handler() { return check() },
    })
  },
}
export default plugin
```

MVP 通过 `ctx.workspaceInfo?.rootPath` 或 `ctx.cwd` 确定根目录。引擎脚本相对于插件入口定位。这样即使插件装在子目录，输入仍来自工程师工作区的 `rules.md`。

- **输入。** 常规调用为 `qa_generate_gds({})`。工具不接受自定义文件路径、原始规则正文或任意脚本。只有 [Vn.3 实验](vn3.md)额外支持六个证据号组成的 `bindings`，命令也支持对应顺序的六个参数。证据冲突后应交给工程师复核。
- **执行。** TypeScript 校验参数，通过 `execFile` 启动绝对路径 `QA_PYTHON`，以 `-I -B` 运行 [patterns.py](../engine/patterns.py)，传入输出目录 `QA_OUTPUT_DIR`。常规与 [Vn.3 专项](../engine/via.py)共享入口。工具调用传递取消信号，子进程超时为 20 秒。
- **输出。** 引擎执行 `rules.md → rule.json → pattern.json → pattern.gds`。成功后在 `QA_OUTPUT_DIR/<job>/` 发布文件。模型收到任务号、规则数、Good / Bad 数量等摘要。整个流程不执行 DRC。
- **错误。** `INVALID_INPUT` 检查工具参数，`NEEDS_REVIEW` 检查行号与错误码，`UNAVAILABLE` 检查工作目录、解释器、依赖、超时和引擎返回格式。不要把执行失败计为 Bad Pattern。

后续扩展建议保留一个完整生成入口，把几何、布尔、求解和独立校验放在引擎内部。只在确实需要模型选择策略、补充证据或定位失败时暴露额外工具。这样可以减少模型调用次数，并让所有入口执行相同的校验。

## 5. Skill 如何配套

有两种交付位置。通用操作说明适合放入插件包内的 `skills/qa-pattern/SKILL.md`，随插件版本更新。项目特有说明可放入 `.cline/skills/<name>/SKILL.md`，使用独立名称，避免同名。不要在公开包内写入私有工艺定义。

以下是可选示例，复制时保留 YAML 头和正文。

```markdown
---
name: qa-pattern
description: 当工程师要求从当前工作区 rules.md 生成 Good 和 Bad QA Pattern 或导出 GDS 时使用。
---

1. 常规生成调用 qa_generate_gds，参数为 {}。不要将原始规则粘贴到工具参数中。
2. GENERATED 时报告任务号和 Good / Bad 数量，明确未运行 DRC。
3. NEEDS_REVIEW 时报告行号与错误码，停止生成，等待工程师确认。
4. 工具不可用时提示检查插件加载状态，或在支持命令的会话中使用 /qa-gds。
```

Skill 提供任务描述和操作指导。插件的 `setup()` 负责注册工具。模型能否在普通对话里选择 Skill 并发出工具调用，还取决于宿主配置和模型适配器。必须通过真实调用记录及对应任务产物验收。现有 Vn.3 回放是脚本桥接，无法证明 DeepSeek 已自主调用成功。

## 6. Desktop 专属侧栏为什么需要补丁

当前实现用 [host.patch](../desktop/host.patch) 接入导航和 `qa_pattern_run`，并由 [Webview](../desktop/view/view.tsx) 展示任务。[Sidecar](../desktop/qa-pattern.ts) 用显式入口创建临时会话，调用同一个已注册工具，校验返回值并读取本地 JSON。

补丁要求连接有工具批准权限、启动工作区受信任、插件已启用，且入口为 `.cline/plugins/qa-pattern/index.ts`。它拒绝远程环境或附带会话 ID 的面板请求。面板使用启动工作区，聊天命令使用会话工作区。两者指向不同目录时可用任务号核对结果。

只需要命令和工具时无需应用补丁。需要专属侧栏时按 [Desktop 安装和构建说明](../desktop/README.md) 操作。改插件后同步安装副本并新建会话。改 Sidecar 或页面后重新构建对应的 Desktop 产物，仅重启未打补丁的客户端不会出现侧栏。

## 7. 最小安装与验证

假设已经有兼容的 Cline 运行时、Python 3.11 和本仓库。以下命令在仓库根目录执行，使用新的临时项目与公开样例。依赖安装在允许获取依赖的环境中完成，内网改用已审核的依赖源。

```sh
demo="$(mktemp -d)"
project="$demo/project"
plugin="$project/.cline/plugins/qa-pattern"
mkdir -p "$plugin/engine" "$demo/artifacts"
cp package.json index.ts "$plugin/"
cp engine/patterns.py engine/via.py "$plugin/engine/"
cp examples/rules.md "$project/"
python3 -m venv "$demo/venv"
"$demo/venv/bin/python" -m pip install -r requirements.txt
export QA_PYTHON="$demo/venv/bin/python"
export QA_OUTPUT_DIR="$demo/artifacts"
cd "$project"
pwd
```

从继承这两个环境变量的进程启动 Cline，打开上面打印的项目目录。若宿主已有后台进程，确认实际运行插件的进程也获得了环境变量。仅在核对项目内容后信任工作区。

| 检查 | 预期或排障方法 |
|---|---|
| 发现插件 | 在兼容 CLI 中运行 `cline config tools --json`，检查 `qa_generate_gds` 及启用状态。找不到时先检查打开的目录、包清单和插件设置 |
| 执行命令 | 新会话执行 `/qa-gds`。公开样例应返回 5 条规则、20 Good、10 Bad 和任务号 |
| 核对产物 | 检查任务号目录下两个 JSON 和一个 GDS。模型回复文本不能替代产物检查 |
| 工具可用但没有侧栏 | 确认启动的是已应用宿主补丁并重新构建的 Desktop |
| 命令成功但自然语言失败 | 检查适配器是否提供自定义工具、Skill 是否可见、调用权限和实际工具事件 |

**本次核验范围。** 在临时工作区以 `workspacePath` 触发本地 SDK 自动发现，没有显式传入插件路径。通过 Worker 分别执行工具和命令，均得到 5 条规则、20 Good、10 Bad。另用临时示例确认包内 Skill 能被发现和解析。未调用模型，未验证模型自动触发，也未把示例 Skill 安装进仓库。

仓库另有 [Worker 回归测试](../tests/worker.mjs)，使用显式入口检查注册、非法参数、缺失文件和生成结果。[本地验证脚本](../scripts/local/verify-local.command) 还会检查 CLI 工具清单。二者依赖已准备好的本地开发环境。
