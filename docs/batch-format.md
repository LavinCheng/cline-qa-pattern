# 批量编译的 rules.md 格式

批量入口读取工作区根目录已有的 UTF-8 文档。请保留原稿，工艺手册的任意长段自然语言、图表和脚注需要先由工艺团队确认语义。编译器只接受下述受限语法，不会为排除错误改写规则。样例数值和层名均虚构。

```markdown
# QA Patterns
Grid: 5 nm
Layer D = AB NOT C
Layer AB = A AND B

- M2.S.1: spacing(D) >= 80 nm
  when width >= 100 nm and prl > 200 nm
  tier width >= 300 nm : 120 nm
  except both inside E
- R2: width(A XOR B) > 0.012 um
- R3: enclosure(A, V) >= 20 nm

| ID | Rule |
| --- | --- |
| R4 | A 最小宽度 ≥ 10 nm |
| R5 | (A AND B) NOT C 最小间距 ≥ 10 nm |
| R6 | A 对 V 的最小包围距离 ≥ 5 nm |
```

该示例共有六条规则。第一条占用四行。原始层 A 和 B 的交集扣除 C 得到有效区域 D。在本语法的间距测试中，两个有效矩形等宽且端点对齐，宽度沿局部间距方向测量，平行长度 PRL 沿另一轴测量。宽度至少 100 nm 且 PRL 严格大于 200 nm 时检查间距。宽度小于 300 nm 要求至少 80 nm，达到 300 nm 后要求至少 120 nm。只有两个有效矩形都完全被 E 覆盖时豁免。此定义仅约束本样例所表示的几何场景，不能推断任意多边形、不同宽度线段或版图网络的工艺语义。

## 文档结构

- 可选网格声明 `Grid: 5 nm` 或 `网格：5 nm`，最多一次，须在所有规则之前。缺省值 1 nm。网格只决定能生成哪些测试尺寸，原阈值保持不变。
- 派生层在第一条规则前用 `Layer 名称 = 表达式` 声明，允许前向引用。层名区分大小写，以 ASCII 字母开头，仅含字母、数字和下划线，最长 16 字符。未声明的名称视为原始层，因此层名拼写和映射需在内部核实。
- 支持二元几何操作 AND（交集）、OR（并集）、XOR（对称差）、NOT（左侧扣除右侧）。混用不同运算或多次使用 NOT 需要显式加括号，如 `(A AND B) NOT (C OR F)`。NOT 不表示无限平面补集。保留操作符不能作层名。
- 每条规则从行首开始，可用 `- R1: ...`、`R1: ...` 或两列表格。表头为 `ID | Rule` 或 `规则编号 | 规则`。建议保留显式编号，省略时采用原文行号生成编号。编号以 ASCII 字母开头，可含字母、数字、点、下划线和连字符，最长 32 字符。重复编号涉及的所有条目均待复核，按行生成唯一占位编号。
- 一级至六级 Markdown 标题仅作标题使用，禁止将规则、适用范围或豁免写入标题。空行不分割子句。所有缩进行都归入前一条规则，不能用缩进开始下一条。
- 距离单位可用 `nm`、`um`、`µm`、`μm`、纳米、微米。换算后必须为 1 到 10000 的整数纳米。推荐显式使用 `>=`、`≥` 或 `>`，仅写等号不能表达下限，除非文字已明确指出最小值。

## 测量与子句

| 写法 | 含义 |
|---|---|
| `width(D) >= 12 nm` | 有效矩形沿局部测量轴的宽度 |
| `spacing(D) > 12 nm` | 两个有效矩形之间沿局部测量轴的间距 |
| `enclosure(A, V) >= 12 nm` | 两个不同原始层，外层 A 包围内层 V |
| `when width >= 100 nm and prl > 200 nm` | 可选，一个 when 子句，可只给出一个条件，每个度量至多一次 |
| `tier width >= 300 nm : 120 nm` | 可选，达到宽度分界后用新间距下限，继承主句比较符。分界严格递增 |
| `except both inside E` | 可选，至多一次。E 必须是独立的原始标记层 |

只有 spacing 支持这些缩进子句，不支持的子句会令整条规则待复核。编译器保留 `sourceLine` 至 `endLine` 的行号，按文档顺序输出条目。无法识别的带编号或列表项规则单独标记错误。无法归属的正文、错误的全局配置、表格错列、派生层循环或重名会阻止整份文档编译。不要跳过这些诊断后直接把结果视为完整覆盖。

## 输入边界、产物与回归

文档上限 4 MiB，单行 2048 字符，最多 4096 条规则和 256 条派生层声明。每条规则最多 8 个分段。派生层展开深度上限 16，展开后最多 127 个表达式节点。几何后端另有可用能力边界（例如每条规则最多 8 个原始掩膜且不得包含冗余层），能通过语法解析不代表一定能构造有效样例。

### 编译产物与状态

批量编译器入口为 [engine/batch.py](../engine/batch.py)，在 Cline 中对应原生工具 `qa_compile_batch`、斜杠命令 `/qa-batch` 与插件内置 Skill [skills/qa-pattern/SKILL.md](../skills/qa-pattern/SKILL.md)。每次编译原子发布到 `QA_OUTPUT_DIR/<job>/`：

```text
<job>/
├── manifest.json             # 批量索引、统一 layerMap、布局与待复核列表（schemas/manifest.schema.json）
├── pattern.gds               # 合并后的 QA_TOP 版图（全部通过独立回读与无重叠校验）
└── rules/<ordinal>_<id>/
    ├── rule.json             # 冻结规则 IR（schemas/rule.schema.json）
    ├── coverage.json         # 网格边界与单变量翻转对照（schemas/coverage.schema.json）
    ├── ssp.json              # 符号条带族（schemas/ssp.schema.json）
    ├── pattern.json          # 物理用例与独立回读证据（schemas/pattern.schema.json）
    └── pattern.gds           # 单规则独立 GDS
```

- `GENERATED`：所有规则通过编译与独立 GDS 回读校验。
- `PARTIAL`：部分规则通过并已产出 `pattern.gds`，其余规则在 `manifest.json` 列出编号、行号和错误码，**不得视为完整覆盖**。
- `NEEDS_REVIEW`：全局错误直接中止且不建任务目录；全部为局部错误时只发布 `manifest.json`（不写 `pattern.gds`）。

### 安装与验证命令

批量编译依赖 `klayout` 与 `z3-solver`（见 [requirements-compiler.txt](../requirements-compiler.txt)），契约测试额外依赖 `jsonschema`（见 [requirements-test.txt](../requirements-test.txt)）。

```sh
# 安装完整插件（含批量编译器、Schema 与内置 Skill）到目标 Cline 工作区
python3 scripts/install-batch.py /path/to/workspace --copy-example
python3 scripts/install-batch.py /path/to/workspace --check

# 离线编译、能力预检、失败最小化、独立复验、离线 DRC 比对与故障注入基准
python3 -I -B engine/batch.py --capabilities
python3 -I -B engine/batch.py --sdk
python3 -I -B engine/batch.py --analyze
python3 -I -B engine/batch.py --diagnose
QA_OUTPUT_DIR=/tmp/qa-out python3 -I -B engine/batch.py
python3 -I -B engine/batch.py --verify /tmp/qa-out/<job>
python3 -I -B engine/compiler/compare.py /tmp/qa-out/<job> verdicts.csv --out report.json
python3 -I -B engine/compiler/benchmark.py --seed 42 --count 12

# 运行全部 Python 单元测试（不依赖模型和版图软件）
python3 -B -m unittest discover -s tests -v
```
