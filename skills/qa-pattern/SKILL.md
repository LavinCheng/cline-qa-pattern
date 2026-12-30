---
name: qa-pattern
description: 当工程师要求从当前工作区 rules.md 编译或生成 Good / Bad QA Pattern 及 GDS 时使用。
---

1. 批量规则或包含派生层（`Layer`）、适用条件（`when`）、分段（`tier`）、豁免（`except both inside`）及独立回读验证时，调用 `qa_compile_batch`，参数固定为 `{}`。需要只做能力缺口预检且不写 GDS 时，先调用 `qa_analyze_rules`（参数 `{}`）。
2. 常规单行规则或已核对的公开 `Vn.3` 专项规则可调用 `qa_generate_gds`（常规传 `{}`，`Vn.3` 可选传六个证据号 `bindings`）。遇到 `VIA_ROLE_CONFLICT` 时交由工程师复核，切勿自动去掉 `bindings` 重试。
3. 严禁把原始工艺规则文本、坐标、层号映射或本地文件路径粘贴到工具参数中。
4. `GENERATED` 时报告任务号、规则数和 Good / Bad / Exempt / Inactive 数量，并明确说明仅完成了独立几何回读校验，未执行 DRC。
5. `PARTIAL` 或 `NEEDS_REVIEW` 时，逐项报告待复核规则编号、行号和错误码，明确告知不能将部分结果视为完整覆盖，停止猜测或改写规则。
6. 工具不可用时提示检查插件启用状态、`QA_PYTHON`（批量编译需要 `klayout` 与 `z3-solver`）与 `QA_OUTPUT_DIR`，或建议在支持插件命令的会话中运行 `/qa-batch` 或 `/qa-gds`。
