# QA Pattern · Cline 原生插件

从工作区的 [rules.md 示例](examples/rules.md) 或 [批量规则示例](examples/batch/rules.md) 生成 Good / Bad 版图。Cline 提供两套入口：

- **批量编译器**：命令 `/qa-batch`、工具 `qa_compile_batch`、内置 Skill [SKILL.md](skills/qa-pattern/SKILL.md)。支持派生层声明（`Layer`）、多级布尔（`AND`/`OR`/`XOR`/`NOT`）、适用条件（`when`）、宽度分段（`tier`）与豁免（`except both inside`），经 Z3 逆向见证求解与 KLayout 独立回读验证，产出 5 份带 Draft 2020-12 Schema 的 JSON 契约与合并 `pattern.gds`。详见[批量格式与命令](docs/batch-format.md)及[安装脚本](scripts/install-batch.py)。
- **常规 / Vn.3 入口**：命令 `/qa-gds`、工具 `qa_generate_gds`。常规生成无需参数，Vn.3 实验可选传入条款证据号。Desktop 左侧 QA Pattern 提供相同的生成入口和按规则并排预览。[安装与使用](desktop/README.md) · [Cline 插件实现、Skills 与 Desktop 接入](docs/cline-plugin-implementation.md)

```text
rules.md  →  rule.json  →  coverage.json  →  ssp.json  →  pattern.json  →  pattern.gds (+ manifest.json)
```

本地引擎按明确语法解析每条规则，按网格生成 X / Y 两个方向的边界用例。批量模式下每条规则独立落盘并经 KLayout 回读核验，未通过的规则单独标记待复核而不冒充完整覆盖；常规模式下每条规则生成 4 个 Good 和 2 个 Bad。Good / Bad 代表预期，当前入口不调用 DRC，也不生成 DRC 报告。

### 单条复杂规则实验

[Vn.3 规则说明和复现方法](docs/vn3.md) · [公开测试输入](examples/vn3/rules.md)。这个专用模板覆盖分层条件、相邻边联动及短支路例外，具有独立的用例数量和回读验证。

### 最小输入

```markdown
# QA Patterns
Grid: 1 nm

- R01: A 最小宽度 ≥ 12 nm
- R02: (A AND B) NOT C 最小间距 ≥ 10 nm
```

使用脱敏层别名和规则编号。代码不会自动清除工艺值，不能将真实规范交给外部模型。当前不支持任意手册文法。无法解释的规则会中止整批生成并返回行号。完整支持范围见[规则格式](desktop/README.md#规则格式)。

## 后续开发方案（设计阶段）

[复杂规则通用引擎与内网扩展方案](docs/private-rule-generalization.md) — 公开环境开发通用算法，内网模型组合私有规则，通过独立盲测和工程师审核验证。

1. [Word 规则解析](docs/word-rule-parsing.md) — 从 DOCX 提取证据，生成脱敏 Markdown，审核并冻结 Rule IR。
2. [复杂布尔规则](docs/boolean-rules.md) — 区分派生图层与适用条件，构造 Good / Bad 对照并逐边检查。
3. [工程师反馈记忆](docs/engineer-feedback.md) — 处理改图、个人偏好、版本冲突和团队审核。

## 技术方案模块落地与开源 PDK 测试集

对照 `docs/` 中四份设计文档的核心能力均已实现并纳入测试（不依赖真实厂内 NDA 数据）：

1. **[复杂几何与多断言引擎](engine/compiler/complex_geom.py)**：区分裁剪布尔与整图选择（`SELECT_INTERACTING`/`SELECT_INSIDE`/`SELECT_OUTSIDE`）、三值逻辑（`UNKNOWN → INCONCLUSIVE`）、R02 拓扑套件（切分/孔洞/完全遮挡/边点接触）及 [9 层多断言规则](docs/private-rule-generalization.md)（独立例外作用域），另含最小面积、EOL 间距与非对称双边包围模板。
2. **[DOCX 安全提取与 IR 冻结](engine/ingest/)**：[docx_extract.py](engine/ingest/docx_extract.py)（防 XXE/穿越/宏/外部引用、合并单元格与续表校验、脚注/图注/注入指令标记）与 [ir_store.py](engine/ingest/ir_store.py)（`EXTRACTED → DRAFT → REVIEW_REQUIRED → FROZEN`、十进制精确网格邻点、证据交叉核对与旧版依赖失效）。
3. **[工程师改图与治理记忆](engine/feedback/store.py)**：SQLite 关系存储，强制 `(tenant, project, user)` 隔离、CAS 乐观锁与幂等键、改图触发分支变化拦截（`h=20→19`）、个人展示偏好/补充模板、团队维护者审批及 `RULE_DISPUTE` 路由。
4. **[开源工业 PDK 规则集](examples/open-pdk/)**：收录公开的 [ASAP7 7nm](examples/open-pdk/asap7-m1-m3.md)、[SKY130 130nm](examples/open-pdk/sky130-metal-via.md) 与 [GF180MCU 180nm](examples/open-pdk/gf180mcu-metal-via.md) 子集，以及 11 条复杂脱敏综合套 [complex-rules.md](examples/batch/complex-rules.md)。

## 历史 V2 合成样例

以下是旧演示的归档产物，当前入口不使用这些固定套件。[旧版设计](docs/qa-pattern-v2.md) 和[历史运行记录](docs/local-verification.md) 仅供追溯。

下列样例仅使用虚构图层和网格。每组有两个刻意构造的违规，用来检查漏报。

| 套件 | GDS | 中间文件 | 检查报告 |
|---|---|---|---|
| 最小间距 | [6 例](examples/synthetic/spacing/pattern.gds) | [规则、计划与坐标](examples/synthetic/spacing) | [report.json](examples/synthetic/spacing/report.json) |
| 布尔派生层宽度 | [8 例](examples/synthetic/boolean/pattern.gds) | [规则、计划与坐标](examples/synthetic/boolean) | [report.json](examples/synthetic/boolean/report.json) |

## 旧版单文件插件

下文仅适用于只安装 qa-pattern.ts 的兼容模式，和 V2 目录包二选一。sanitize.py 是独立的离线转换器，example.csv 全部为虚构数据。无需把工艺包放进 Cline 工作区。

### 单文件安装

在支持原生插件的 Cline CLI 中，从本目录执行以下命令，然后新建会话。

```sh
cline plugin install ./qa-pattern.ts
```

也可以单独复制 qa-pattern.ts 到目标工作区的 .cline/plugins/。使用宿主提供的 @cline/core。参考 [Cline 官方插件示例](https://github.com/cline/cline/tree/main/sdk/examples/plugins)。

### 单文件使用

在 Cline 中输入 “调用 qa_pattern_generate，suite 选 spacing，列出边界和预期结果”。可选 all、width、spacing、enclosure、pcell。

每个用例独立放置。矩形为 [抽象层, 左, 下, 右, 上]，无物理单位。W 测 A 宽度，S 测两个 A 的间距，E 测 A 包围 B 的左边距。合成最小值 10，LOW / AT / HIGH 对应 9 / 10 / 11。仅适用于下限包含等号的规则。FAIL 表示目标规则报违规，PASS 表示无该违规。不要把工具执行失败当成违规。

P01 到 P24 是两档宽度、两档长度、三档指数量和有无保护环的笛卡尔积。以生成工具返回的编号映射为准。假定组合均合法，PASS 仅指 PCell 创建成功。若实际工艺有非法组合，不要按这套预期评估它们。

### 私有结果离线转换

在 Cline 访问范围外的本地环境，先把检查结果整理为 CSV。每批每类只放一个目标规则、一个条件组合。不要把原始报告、真实参数、映射表或路径交给模型。脚本不解析厂商专有格式。

- 必填 family、actual。actual 仅接受 PASS 或 FAIL。
- DRC 需要 value、minimum、grid，分别为被测尺寸、规则下限和网格步长，用同一正整数数据库单位。下限须对齐网格，只接受下限及上下一个网格。family 为 width、spacing 或 enclosure。
- pcell 需要 case_id，对应生成的 P01 至 P24。混合输入时保留全部列，不适用的单元格留空。
- 其他列丢弃。重复编号、无效输入会整体拒绝。输出按编号排序，不保留原始行序。

```sh
python3 sanitize.py < example.csv > sanitized.json
```

仅将审阅过的输出数组作为 results 传入 qa_pattern_compare。以下是虚构调用参数。

```json
{"suite":"spacing","results":[{"id":"S_LOW","actual":"FAIL"},{"id":"S_AT","actual":"PASS"},{"id":"S_HIGH","actual":"PASS"}]}
```

MATCH 表示所选套件全部符合预期，INCOMPLETE 表示缺项，MISMATCH 表示存在不符。两者同时出现时以 MISMATCH 为主并列出 missing。单个用例预期 FAIL 且实际 FAIL 也算符合。

### 单文件数据边界

插件无文件读写、网络请求和自定义日志。脱敏采用固定字段和枚举白名单，输出仍透露测试类别、覆盖情况和结果。若这些也受保密约束，仅使用合成生成器。插件无法清除已经发送到对话或宿主日志的内容，也不限制其他工具读取文件。切勿要求 Cline 读取原始 CSV 或代为执行真实数据转换。

输出为抽象测试向量，不生成 GDS，不调用 EDA，不包含真实 PDK，也不验证 LVS、PEX 或模型。
