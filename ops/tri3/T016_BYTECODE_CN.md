# T016 静态字节码离线反汇编与运行时证据鉴别报告

## 1. 任务背景与执行护栏

本报告针对链上全普普查 T016 阶段中，在获取到真实 Sourcify 404 返回结果后的运行时字节码证据进行离线静态鉴别。

### 执行护栏遵循情况
- **前台运行与时限**：严格在单进程前台执行，并在预算时限内完成。
- **只读输入与无网络操作**：完全无 RPC、无 HTTP、无 SSH、无网络外联，仅读取本地已有证据输入文件：
  - `../mev-bot-artifacts/ops/t2/census/T006e_primary/metadata_probe.json`（固定块高度 82783870 下的 2 个合约字节码）
  - `../mev-bot-artifacts/ops/t2/census/T006e_primary/source_fetch_results.json`（Sourcify 404 返回结果）
- **零文件删除**：无任何 `unlink` / `rmtree` / `rm` 操作；测试夹具保留于外部临时目录。
- **无硬编码结论**：所有结论均由判据变量动态拼接，支持随数据翻转；明确接受负向结论与 `UNKNOWN` 裁决。
- **拒绝以形容词代替计算**：所有差异与统计均给出精确数值与数值差值。
- **显式标注退化**：样本量 $N=2 < 5$ 显式标记为 `DEGENERATE`，排除出总裁决。

---

## 2. 核心技术方法与反汇编机制

### 2.1 PUSH 立即数与真实指令隔离
在 EVM 字节码中，`PUSH1` ~ `PUSH32`（操作码 `0x60` ~ `0x7f`）携带有 1 至 32 字节的操作数立即数。若使用原始字节流查找（如二进制统计），立即数中巧合出现的字节（如 `0x57` 代表 JUMPI、`0xfd` 代表 REVERT）会被错误统计为可执行指令。
反汇编引擎严格维护程序计数器（PC）：
- `PUSH0`（`0x5f`）：消耗 0 字节立即数，下一字节为独立指令。
- `PUSH1` ~ `PUSH32`（`0x60` ~ `0x7f`）：消耗 $n = \text{op} - 0x5f$ 字节立即数，PC 前进 $1 + n$。若剩余字节数不足 $n$，标记为截断指令（`truncated_push`）。
- 仅在指令分界点处统计真实可执行指令。

### 2.2 编译器 CBOR 元数据尾部分离
根据 Solidity 编译器规范，字节码末尾通常附带 CBOR 编码的元数据，最后 2 字节为大端格式的元数据长度 $L$。
本鉴别器实施严格长度校验（不做未经证实的元数据内容强验证）：
- 尾部长度 $L + 2 \le \text{len}(\text{bytecode})$ 且 $L + 2 \le 1024$。
- 首字节须处于标准 CBOR map 编码区间 $[0xa0, 0xbf]$。
- 若校验通过，将尾部截离，仅对纯执行代码段进行操作码统计。

### 2.3 诊断提取
- **PUSH4 选择器**：提取所有操作码为 `0x63` 的 4 字节立即数，作为函数调度分发候选。
- **可打印 Revert 字符串**：提取 PUSH 立即数中的 ASCII 可打印字符串（去除尾部空字节），记录精确 PC，仅作诊断分析。

---

## 3. 真实样本数据与量化计算结果

分析输入锁定于区块高度 **82783870**，样本数量 **$N=2$**。

### 3.1 合约 1: `0xa8f012faac1c999fa6ee47e4b00c1eea62d35ecb`

- **SHA-256**: `34c8021108f9a86d5d39b0cb5ce82624603557d4ac49e5a5b97bcfc5b7b2c4d7`
- **总字节数**: 21,972 字节
- **CBOR 元数据尾部**:
  - 检测状态: 成功分离
  - 声明长度: 51 字节，总尾部 53 字节（首字节 `0xa2` 为有效 CBOR map）
  - 执行代码长度: 21,919 字节（差值 53 字节）
- **操作码与伪指令差值计算**:
  - `JUMPI`: 原始字节 0x57 出现 402 次，真实可执行指令 393 次，PUSH 立即数内伪指令差值 **9 次**
  - `REVERT`: 原始字节 0xfd 出现 160 次，真实可执行指令 148 次，PUSH 立即数内伪指令差值 **12 次**
  - `PUSH0` 指令数: 651 次
  - 可执行指令总数: 13,048 次
- **选择器与 Revert 字符串**:
  - PUSH4 选择器: 总计 160 个，去重后 112 个
  - 可打印 Revert/Panic 诊断项: 7 项（包含 PC 20689, 21258, 21506 处提取的 `Panic` 标识）

### 3.2 合约 2: `0xc4dddf1ee0708dca794c9417f00398eb67497c78`

- **SHA-256**: `7d9e062e0e3250f180cc3dcf100e8568cbb5618a1e0c938644a79e247b857037`
- **总字节数**: 64,462 字节
- **CBOR 元数据尾部**:
  - 检测状态: 末尾声明长度为 45,152 字节，超过阈值 1024 且首字节为 `0xfc`（非 CBOR map 头），严格判定为非标准尾部（为运行时追加数据段），未作尾部剥离。
- **操作码与伪指令差值计算**:
  - `JUMPI`: 原始字节 0x57 出现 870 次，真实可执行指令 764 次，PUSH 立即数内伪指令差值 **106 次**
  - `REVERT`: 原始字节 0xfd 出现 181 次，真实可执行指令 88 次，PUSH 立即数内伪指令差值 **93 次**
  - `PUSH0` 指令数: 1,842 次
  - 可执行指令总数: 25,867 次
- **选择器与 Revert 字符串**:
  - PUSH4 选择器: 总计 58 个，去重后 42 个
  - 可打印 Revert 诊断项: 15 项，包含多项明确的业务异常常量：
    - PC 13280: `sink`
    - PC 14923: `transfer`
    - PC 22479: `overflow`
    - PC 22592: `div0`
    - PC 26522: `tick`

---

## 4. 运行时证据判据动态拼装与裁决

本节严格按照第一性原理与动态判据变量拼装，不预设任何结论：

### 4.1 静态运行时能否证明利润校验（Profit Check）？
- **判据变量**: `has_verified_source = False` (Sourcify 404), `cfg_nodes = 0`, `dataflow_constraints = 0`
- **裁决**: **`UNKNOWN`**
- **组装原因**: 在无验证源码（Sourcify 状态: HTTP Error 404: Not Found）且缺少符号控制流图（节点数=0）与数据流传播约束（约束数=0）的情况下，无法折算或证明具体利润校验逻辑。

### 4.2 包含 REVERT 操作码能否证明盲喷（Blind Spray）？
- **判据变量**:
  - 合约 1: `revert_count = 148`
  - 合约 2: `revert_count = 88`
- **裁决**: **`CANNOT_PROVE_BLIND_SPRAY`**
- **组装原因**: 两合约分别包含 148 次与 88 次真实 REVERT 操作码，证明代码内具备明确的条件回滚路径；任何包含 REVERT 的合约均无法被证明为盲喷，但操作码存在本身亦不能证明具体触发意图（可能为安全守门、滑点保护或权限检查），判定为无法证明盲喷。

### 4.3 当前块切片能否证明历史连续性（Historical Continuity）？
- **判据变量**: `pinned_block = 82783870`, `sample_n = 2`, `historical_diff_data = False`
- **裁决**: **`UNKNOWN`**
- **组装原因**: 当前静态字节码仅提取自固定块高度 82783870；单点块高度代码切片与历史全量区块时间跨度的代码一致性无法折算，原因是缺少历史分叉块状态的逐块字节码比对数据。

### 4.4 路由分组能否等同于实体（Router Grouping == Entity）？
- **判据变量**: `router_instructions_contract_1 = 13048`, `router_instructions_contract_2 = 25867`, `offchain_identity_proven = False`
- **裁决**: **`NOT_AN_ENTITY`**
- **组装原因**: 路由合约或目标地址聚合仅代表代码部署实例；将多笔交易按 Router 归类无法折算为单一操作主体实体，原因是缺少链下发起者凭据与签名密钥对归属证据。

### 4.5 Sourcify 404 能否等同于全网无开源代码？
- **判据变量**: `sourcify_404_count = 2`, `global_browser_checked = False`
- **裁决**: **`UNKNOWN`（404 ≠ 全网闭源）**
- **组装原因**: Sourcify 返回 404 Not Found 仅代表 Sourcify 节点在指定链路（chainId 4663）未收录匹配元数据；无法折算为全网闭源，原因是存在未在 Sourcify 归档但已在 BscScan 等区块链浏览器验证或第三方公开的可能。

### 4.6 判据退化判定（Degeneracy Assessment）
- **判据变量**: $N=2$
- **状态**: **`DEGENERATE`**
- **判定理由**: 当前样本量 $N=2$ 属于极小样本档位（$N < 5$），依据严谨统计规范，显式标记为 `DEGENERATE` 并排除出总裁决，避免小样本偏差误导总体结论。

---

## 5. 自动化测试验证

测试套件 `test_t016_bytecode.py` 覆盖 7 项关键场景，实测全部通过（用时 0.03s）：
1. `test_opcodes_inside_push_separation`: 验证 PUSH 立即数内的 `0x57`/`0xfd` 伪指令准确剥离及差值计算。
2. `test_zero_opcode_and_push0`: 验证 `PUSH0` 0 立即数特性及 `STOP` 指令边界。
3. `test_truncated_hex_and_truncated_push`: 验证奇数长度 hex 报错与截断 PUSH 指令的捕获。
4. `test_cbor_trailer_separation_and_dead_metadata`: 验证有效 CBOR 尾部分离及超长/非法/死元数据过滤。
5. `test_input_mutation_dynamically_changes_counts_and_verdicts`: 验证变异输入导致指令计数与裁决动态翻转。
6. `test_push4_selectors_and_revert_strings_diagnostic`: 验证选择器常数与 PC 诊断可打印字符串提取。
7. `test_real_pipeline_execution`: 验证真实产物端到端生成及 `DEGENERATE` 标志。

产物已落盘至：
- `../mev-bot-artifacts/ops/t2/census/T016_bytecode/summary.json`
- `../mev-bot-artifacts/ops/t2/census/T016_bytecode/t016_bytecode_analysis.json`
