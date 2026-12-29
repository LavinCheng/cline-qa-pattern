# Vn.3 单规则实验

目标是测较小模型能否区分六个子句，尤其是条件、例外和建议项。只使用 [GF180MCU Vn.3](https://gf180mcu-pdk.readthedocs.io/en/latest/physical_verification/design_manual/drm_07_15.html) 的公开语义和手写的[中文测试输入](../examples/vn3/rules.md)。通孔尺寸 260 nm 取自同页 Vn.1，作为给定几何参数。[手册 3.4](https://gf180mcu-pdk.readthedocs.io/en/latest/physical_verification/design_manual/drm_03.html) 的 5 nm 网格用作采样步长。只生成 QA Pattern，不执行 DRC。

## 能力边界

这是为一个明确版本手写的规则模板，条款编号和顺序可交换。引擎用逐条白名单核对原文、数字、比较符与作用域。改写、缺项或新增限定均会退回人工检查。不能直接解析原厂手册、其他规则或任意中文。物理层用本地合成映射，仅用于展示。方向为正交 X/Y，单孔、直线或 T 形支路。支路长度假定从主干边缘量到端部，局部宽度在端部测量。短支路下孔可以跨过主干边缘，须由工艺工程师核实真实 Deck 的支路识别方式。

| 字段 | 解释 | 输入证据 |
|---|---|---|
| base1 | 第一层最小包围为 0 nm | E6 |
| baseN | 第 2 至 5 层最小包围为 10 nm | E3 |
| end | 局部宽度 < 340 nm，端部至少 60 nm | E1 |
| adjacent | 任一边 < 40 nm，相邻两边分别至少 60 nm | E4 |
| exception | 支路长度 < 280 nm 只豁免端部要求 | E5 |
| advice | 120 nm 为建议，不能单独使样例变成 Bad | E2 |

### 如何解释结果

- 260 nm 的孔两侧若均有至少 40 nm，线宽至少为 340 nm。故本模板中的窄线必然触发相邻边联动。仅靠这组直线几何无法证明端部要求独立生效。pattern.json 中的 isolatedEnd 为 false。
- 选 T275 和 T280 对比。线宽均为 335 nm，一侧为 35 nm。Bad 的端部仅 55 nm，前者只有相邻边条件不满足，后者同时不满足两项。Good 端部为 60 nm，两者均达标。
- 14 个对照场景 × 5 个层级 × 2 个方向 × Good / Bad，共 280 个用例。部分对照共享同一组图形，含层别名按矩形数组去重为 230 组。不能将 280 当作独立规则覆盖数。ADVICE 是推荐值不影响强制结论的正对照，其 Bad 样例另行违反相邻边要求。
- rule.json 记录证据、角色、单位与假设。pattern.json 记录局部四边余量（左、下、右、上，Y 方向先转回局部坐标）、触发边、需要满足的边、支路与预期原因。发布前重新读取 GDS，核对每例的层、坐标、网格和标签。此检查无法证明手册解释本身正确，亦不保证其他规则均满足。

## 模型与工具的责任

Cline CLI 的 OpenAI Codex CLI 适配器以 gpt-6-luna 和 --thinking low 发起一次请求。模型只返回六个证据号，[记录的输出](../examples/vn3/prediction.json) 再交给 Cline Worker 的 qa_generate_gds({bindings})。由测试脚本桥接两个步骤，普通聊天中的模型没有直接调用工具。工具拒绝错误映射，失败时不回退到无参数生成。无参数 /qa-gds 和 Desktop 生成按钮走本地已核对模板，可离线复现。两个路径在面板分别显示条款映射已复核和已核对模板。

一次正确分类不能证明不同模型等价，也不能外推到陌生规则。离线枚举 720 种排列检验的是校验器，未进行 720 次模型推理。已刻意破坏写出的几何和短支路处理，验证错误结果不会发布。

## 复现

完成 [Desktop 安装](../desktop/README.md) 后，在 work 目录准备单独的 vn3 工作区。不要覆盖个人的 rules.md。

```sh
mkdir -p .cline-qa-local/vn3/.cline/plugins
cp -R .cline-qa-local/demo/.cline/plugins/qa-pattern .cline-qa-local/vn3/.cline/plugins/
cp -n cline-qa-pattern/examples/vn3/rules.md .cline-qa-local/vn3/
export QA_PYTHON="$PWD/.cline-qa-local/venv/bin/python" QA_OUTPUT_DIR="$PWD/.cline-qa-local/artifacts"
export CLINE_DIR="$PWD/.cline-qa-local/state"
export CLINE_DATA_DIR="$CLINE_DIR/data"
cd cline-qa-pattern
"$QA_PYTHON" -B -m unittest discover -s tests -p test_via.py -v
bun tests/luna-vn3.mjs --replay examples/vn3/prediction.json
```

若需重新评测模型，用已登录的 Codex CLI 和专用合成测试配置执行 `bun tests/luna-vn3.mjs --live`。它会调用一次 Cline CLI，消耗模型额度。脚本校验公开输入摘要并关闭 Cline 工具自动批准。不要在含敏感规则或其他私有上下文的工作区执行模型测试。普通预览无需执行此命令。

退出旧版 Cline Dev，运行 .cline-qa-local/run-vn3.command。核对工作区后在 QA Pattern 面板载入回放输出的任务号，或直接点击生成。若使用该样例的命令映射，可输入 `/qa-gds E6 E3 E1 E4 E5 E2`。
