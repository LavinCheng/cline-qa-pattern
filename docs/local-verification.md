# 历史 V2 运行记录

> 旧版固定样例及检查流程已退出当前插件入口。请按[新版安装与生成步骤](../desktop/README.md)操作。

2026-12-28 在 Apple Silicon Mac 上完成。所有路径以含 cline 和 cline-qa-pattern 的 work 目录为起点。文中 logs 为本机证据，仓库只收录合成样例和可复用脚本。

## 在新环境复现

仅重跑几何引擎时，在 work 下执行以下命令即可，不依赖 Cline 或模型账号。

```sh
python3 -m venv .cline-qa-local/venv
.cline-qa-local/venv/bin/python -m pip install -r cline-qa-pattern/requirements.txt
QA_OUTPUT_DIR="$PWD/.cline-qa-local/artifacts" .cline-qa-local/venv/bin/python -I -B cline-qa-pattern/engine/demo.py boolean
```

完整桌面复现需要相邻的 [Cline 源码](https://github.com/cline/cline/tree/9989d14323e87ca176c90916100e9437751b9129)、Bun 1.4.2、Node 22、Rust 和 macOS 开发工具。将仓库内的 [本地脚本](../scripts/local) 复制到独立运行目录再执行，脚本按这个目录布局解析路径。只在新建的测试工作区中运行，避免覆盖已有配置。

```sh
mkdir -p .cline-qa-local/{logs,state,artifacts,demo/.cline/plugins/qa-pattern}
cp cline-qa-pattern/scripts/local/* .cline-qa-local/
cp -R cline-qa-pattern/{index.ts,qa-pattern.ts,package.json,engine,fixtures} .cline-qa-local/demo/.cline/plugins/qa-pattern/
mkdir -p cline-qa-pattern/node_modules/@cline
ln -s ../../../cline/sdk/packages/core cline-qa-pattern/node_modules/@cline/core
cd cline
HUSKY=0 bun install --frozen-lockfile
bun run build:sdk
bun -F @cline/cli build
bun ../.cline-qa-local/build-local.ts
cd apps/examples/desktop-app
bun run build:web
export TAURI_CONFIG='{"productName":"Cline Dev","identifier":"bot.cline.app.dev","bundle":{"resources":["icons/app/*.png","icons/app/macos/*.png","bin/desktop-backend/**/*"]}}'
cargo build --locked --manifest-path src-tauri/Cargo.toml
bun run tauri bundle --debug --bundles app --ci --no-sign --no-binary-patching --config "$TAURI_CONFIG"
cd ../../../..
./.cline-qa-local/verify-local.command
QA_PYTHON="$PWD/.cline-qa-local/venv/bin/python" QA_OUTPUT_DIR="$PWD/.cline-qa-local/artifacts" bun .cline-qa-local/desktop-smoke.mjs
```

## 快速使用

打开终端，进入 work 后选择需要的入口。两个启动器使用 .cline-qa-local/state 保存独立配置，设置 Python 解释器和结果目录，并以 .cline-qa-local/demo 为工作区。直接打开裸 .app 不会自动继承这些环境变量。

```sh
./.cline-qa-local/run-desktop.command
```

```sh
./.cline-qa-local/run-cli.command config tools --json
```

在应用中选用该 demo 工作区。桌面本地会话可使用 `/qa-demo spacing` 和 `/qa-demo boolean`。交互式 CLI 通过 `./.cline-qa-local/run-cli.command -i` 启动。首次进入可能需要完成客户端的工作区信任和模型配置。未对个人账号做登录或配置。桌面命令的 handler 自己返回结果，不把数据送给模型。

无需账号的引擎复现方式如下。

```sh
cd cline-qa-pattern
export QA_PYTHON="$(cd ../.cline-qa-local/venv/bin && pwd)/python"
export QA_OUTPUT_DIR="$(cd ../.cline-qa-local && pwd)/artifacts"
"$QA_PYTHON" -I -B engine/demo.py boolean
"$QA_PYTHON" -I -B engine/demo.py spacing
"$QA_PYTHON" -B -m unittest discover -s tests -v
```

## 已核实的结果

| 检查 | 结果 | 本地证据 |
|---|---|---|
| Cline 9989d14323，Bun 1.4.2，CLI 3.0.77 | 六个 SDK 包、Plugin Runtime、CLI、Hub WebView 和本机 ARM64 CLI 编译完成 | logs/sdk.log、logs/cli.log、logs/native-cli.log |
| 原生 CLI 工具发现 | qa_pattern_generate、qa_pattern_compare、qa_drc_demo 全部启用 | logs/native-cli-tools.json |
| CLI 插件安装相关逻辑与聊天命令 | 两个测试文件共 38 项通过 | logs/cli-tests.log |
| 插件严格类型检查和 Cline Worker | 通过。调用新工具、斜杠命令及原有两工具，检查额外字段拒绝与缺项处理 | tests/worker.mjs、logs/worker.log |
| Python 3.11.6、KLayout 0.30.14 | 3 项测试通过，包括正向回读、阈值变异及损坏几何拒绝 | tests/test_demo.py |
| Desktop 0.0.52 | Tauri 调试构建、WebView 静态导出、桌面 TypeScript 检查及本机 .app 打包成功 | logs/web-clean.log、logs/desktop-types.log、logs/rust-embedded.log、logs/bundle.log |
| Desktop 原生启动与 Hub | 官方 11 项通过，涵盖启动、复用 Hub 和加载插件等 | logs/desktop-loopback.log |
| Desktop 会话与输入框 | Node 22.23.2 下两个文件共 195 项通过 | logs/desktop-components-node22.log |
| Desktop 实际通信 | 在独立测试配置中，打包的后端通过本机 WebSocket 列举命令、创建会话、执行两次命令，收到 chat_command_output | desktop-smoke.mjs、logs/desktop-qa3.log |

表中的 logs、desktop-smoke.mjs 位于 .cline-qa-local。测试只在一次性会话夹具内信任合成工作区。Node 26.8.2 首次执行组件测试时有 77 项因 localStorage 初始化失败，切换为本机 Node 22 后相同文件全部通过。未修改上游测试。

## Desktop 任务样本

在 .cline-qa-local/artifacts 下按任务号打开 report.json 或 pattern.gds。场景 LOW 的违规是预期结果。

| 任务 | 用例 | 实际有违规 | 不符 | 任务号 |
|---|---:|---:|---:|---|
| spacing | 6 | 2 | 0 | a739d840eeaf44f5a7d7472c4c13a550 |
| boolean | 8 | 2 | 0 | a82e2680f28a47d1b4f89b592de63e0e |

把检查阈值单独从 10 改为 11 时，两套规则均检出 X、Y 方向的 AT 误报。降至 9 时均检出两个 LOW 漏报。另有一次修改 C 层坐标的故障注入，在回读时被拒绝。这些测试验证固定样例的判定路径，不能推导未知规则的生成准确率。

## 再次验证与构建边界

在 work 目录运行 `./.cline-qa-local/verify-local.command`。它运行 Python 测试、插件 TypeScript 严格检查、真实 SDK Worker、开发源码与 demo 副本逐文件比对、编译后 CLI 工具发现。将输出重定向到 .cline-qa-local/logs/verify.log 可复核结果。demo 是本地拷贝，修改插件后需重新同步 index.ts、qa-pattern.ts、package.json、fixtures 和 engine，并新建会话。

本机使用 .cline-qa-local/bin 中的 Bun、toolchain 中的 Rust 1.101.0、venv 中的 KLayout。插件开发目录的 node_modules/@cline/core 本地链接到相邻仓库的 sdk/packages/core。运行时由 Cline 提供 @cline/core。

上游执行顺序为冻结锁文件安装、build:sdk、CLI build、构建当前架构 CLI 与 sidecar、Next.js 静态导出、Cargo 离线编译、Tauri 调试打包。为限制本地构建范围，.cline-qa-local/build-local.ts 调用上游 compileCliBinary，仅编译 Apple Silicon 版和桌面后端。省略 Linux SSH 远端二进制、安装器、签名和公证，不作分发。应用标识为 bot.cline.app.dev。

**限制**：桌面自动化没有获得该应用的窗口读取权限，未做像素、点击或登录验证。桌面通信测试走真实桌面后端协议，未连接外部模型，也没有评估自然语言选工具能力。没有处理真实客户 Word 或 PDK。前端和 Cline 上游源码未改动。
