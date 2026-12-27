# QA Pattern · Cline 原生插件

参阅 [PDK QA Pattern 技术方案](docs/pdk-qa-architecture.md)，了解从规则建模、版图生成到 EDA 执行、脱敏与版本回归的设计。当前插件仅实现合成用例生成与二值结果比对。

只安装 qa-pattern.ts。sanitize.py 是独立的离线转换器，example.csv 全部为虚构数据。无需把工艺包放进 Cline 工作区。

## 安装

在支持原生插件的 Cline CLI 中，从本目录执行以下命令，然后新建会话。

```sh
cline plugin install ./qa-pattern.ts
```

也可以单独复制 qa-pattern.ts 到目标工作区的 .cline/plugins/。使用宿主提供的 @cline/core。参考 [Cline 官方插件示例](https://github.com/cline/cline/tree/main/sdk/examples/plugins)。

## 使用

在 Cline 中输入 “调用 qa_pattern_generate，suite 选 spacing，列出边界和预期结果”。可选 all、width、spacing、enclosure、pcell。

每个用例独立放置。矩形为 [抽象层, 左, 下, 右, 上]，无物理单位。W 测 A 宽度，S 测两个 A 的间距，E 测 A 包围 B 的左边距。合成最小值 10，LOW / AT / HIGH 对应 9 / 10 / 11。仅适用于下限包含等号的规则。FAIL 表示目标规则报违规，PASS 表示无该违规。不要把工具执行失败当成违规。

P01 到 P24 是两档宽度、两档长度、三档指数量和有无保护环的笛卡尔积。以生成工具返回的编号映射为准。假定组合均合法，PASS 仅指 PCell 创建成功。若实际工艺有非法组合，不要按这套预期评估它们。

## 私有结果离线转换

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

## 数据边界

插件无文件读写、网络请求和自定义日志。脱敏采用固定字段和枚举白名单，输出仍透露测试类别、覆盖情况和结果。若这些也受保密约束，仅使用合成生成器。插件无法清除已经发送到对话或宿主日志的内容，也不限制其他工具读取文件。切勿要求 Cline 读取原始 CSV 或代为执行真实数据转换。

输出为抽象测试向量，不生成 GDS，不调用 EDA，不包含真实 PDK，也不验证 LVS、PEX 或模型。
