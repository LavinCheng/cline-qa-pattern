# Cline Dev · 从 rules.md 生成 QA Pattern

适配 Cline 9989d14323 的 macOS 本地开发版。Cline 命令和工具来自 [index.ts](../index.ts)。侧栏页面需要安装宿主补丁并重新编译 Desktop。

## 使用

1. 将脱敏的 [rules.md](../examples/rules.md) 存在工作区根目录。独立演示环境中，文件位置是 `.cline-qa-local/demo/rules.md`。每次生成重新读取文件。
2. 用 run-desktop.command 启动，信任已核对的本地工作区。在 QA Pattern 页面点「生成 GDS」，也可在本地聊天输入 `/qa-gds`。面板使用启动工作区，聊天命令使用会话工作区。
3. 左侧逐条选择规则，右侧同时显示 Good 和 Bad。可切换 X / Y、隐藏原始层、查看首个合法尺寸与再加一格。白线表示设计尺寸。面板读取任务 JSON，未执行 DRC。
4. 点击「打开 JSON 和 GDS 目录」。聊天任务可复制任务号到面板底部重新载入。输出位于 QA_OUTPUT_DIR 下按随机任务号命名的目录，每次生成保留旧任务。

| 文件 | 内容 |
|---|---|
| rule.json | 输入摘要、原文行号、规则编号、度量、层表达式、比较符、下限和网格 |
| pattern.json | 每例的 Cell 名、规则编号、预期分组、方向、目标尺寸、矩形和 GDS 层映射 |
| pattern.gds | QA_TOP 按行放置所有用例，矩形坐标与 pattern.json 逐个 Cell 对应 |

两次转换都从磁盘回读上一阶段 JSON。暂存目录只在整批成功后发布。复现或修订请保留原始 rules.md，修改后生成新任务。手工改动已有 JSON 不会自动重写其 GDS。

## 规则格式

单条复杂规则的专用格式、弱模型评测和限制见 [Vn.3](../docs/vn3.md)。下面的语法用于常规规则。

- UTF-8，最多 256 KiB、200 条规则，每行最多 1024 个字符。可用 Markdown 列表、单行或 ID 与 Rule 两列表格。标题用于章节名，规则正文独占一行。ID 以英文字母起始，其后可用字母、数字、下划线、点和短横线，总长不超过 16。列表省略 ID 时按行号编号。
- 层别名以字母起始，后接字母、数字或下划线，总长不超过 16。映射按本批别名排序，从 GDS 1/0 开始。未使用实际工艺层号。
- 允许 A 最小宽度、A 最小间距、A 对 B 的最小包围距离，以及 (A AND B) NOT C 的宽度或间距。英语可写 `width(A) >= 10 nm` 或 `The minimum spacing between regions of (A AND B) NOT C shall be 10 nm.`。
- 下限支持 ≥、>=、>，单位使用 nm 或 um，可精确换算为 1 至 10000 整数纳米。DBU 为 1 nm，默认网格为 1 nm，可在第一条规则前写 `Grid: 2 nm`。严格大于 10 nm 且网格为 2 nm 时，Good 为 12 和 14，Bad 为 10。
- 同一规则各做 X 和 Y 两个方向。间距用两条平行矩形，宽度用单条矩形，包围只改变一侧边距。三层表达式先构造交集，再用第三层裁剪，层名与目标尺寸来自文件。支持范围外的拓扑、例外、网络条件或无法构造正尺寸 Bad 的阈值应退回工程师确认。
- 引擎使用本地语法解析，未通过 LLM 自动理解任意手册。现有 Codex CLI 适配器的普通聊天不能可靠调用插件工具，可用斜杠命令或面板。生成不需要模型账号。使用前请先脱敏，原始输入、JSON 与版图均按敏感数据保管。

## 从源码重建

在共同的 work 目录下准备相邻的 cline 和 cline-qa-pattern，使用 Node 22、Bun 1.4.2、Python 3.11、Rust 和 macOS 开发工具。以下步骤用于新建的独立测试工作区。

```sh
python3 -m venv .cline-qa-local/venv
.cline-qa-local/venv/bin/python -m pip install -r cline-qa-pattern/requirements.txt
mkdir -p .cline-qa-local/{logs,state,artifacts,demo/.cline/plugins/qa-pattern/engine}
cp cline-qa-pattern/{index.ts,package.json} .cline-qa-local/demo/.cline/plugins/qa-pattern/
cp cline-qa-pattern/engine/{patterns,via}.py .cline-qa-local/demo/.cline/plugins/qa-pattern/engine/
cp -n cline-qa-pattern/examples/rules.md .cline-qa-local/demo/
mkdir -p cline-qa-pattern/node_modules/@cline
ln -s ../../../cline/sdk/packages/core cline-qa-pattern/node_modules/@cline/core
python3 cline-qa-pattern/desktop/install.py cline
cp cline-qa-pattern/scripts/local/* .cline-qa-local/
cd cline
HUSKY=0 bun install --frozen-lockfile
bun run build:sdk
bun -F @cline/cli build
bun ../.cline-qa-local/build-local.ts
cd apps/examples/desktop-app
NEXT_PUBLIC_QA_LUNA_DEFAULT=1 bun run build:web
export TAURI_CONFIG='{"productName":"Cline Dev","identifier":"bot.cline.app.dev","bundle":{"resources":["icons/app/*.png","icons/app/macos/*.png","bin/desktop-backend/**/*"]}}'
cargo build --locked --manifest-path src-tauri/Cargo.toml
bun run tauri bundle --debug --bundles app --ci --no-sign --no-binary-patching --config "$TAURI_CONFIG"
bun run typecheck
bun run vitest run webview/components/views/qa-pattern webview/components/agent-sidebar.test.tsx webview/components/views/settings/settings-view.test.tsx --config vitest.config.ts
cd ../../../..
.cline-qa-local/verify-local.command
QA_PYTHON="$PWD/.cline-qa-local/venv/bin/python" QA_OUTPUT_DIR="$PWD/.cline-qa-local/artifacts" bun .cline-qa-local/desktop-smoke.mjs --panel
```

安装器会检查已有文件，遇到不同的本地副本时停止。请勿把 desktop 源码复制进插件扫描路径。可选构建开关 NEXT_PUBLIC_QA_LUNA_DEFAULT 只影响没有预设模型的普通本地聊天。

## 验证记录

本机用合成样例验证了 5 条规则、20 个 Good、10 个 Bad。检查包括 GDS 回读、层号与坐标逐项比对、严格边界、200 条批量生成、失败清理、插件 Worker、Desktop 传输、任务回读和浏览器面板操作。7 个 Python 测试、37 个组件测试通过。完整 Webview 类型检查仍存在历史报错。
