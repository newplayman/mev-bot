# T016 静态字节码离线反汇编与运行时证据鉴别报告

## 1. 任务背景与执行护栏

本报告针对链上普查 T016 阶段中，在获取到真实 Sourcify 404 返回结果后的运行时字节码证据进行离线静态鉴别与严格守恒审计。
经一级审查（PRIMARY_REVIEW_FAIL）指正后，本版本在规定预算时限内完成了以下关键逻辑修正与重构：

### 执行护栏与审查纠正要点
1. **严格确定长度 CBOR 语法解析**：
   - 自主实现轻量级、无第三方依赖的 CBOR 递归下降解析器，仅支持确定长度有界 map；
   - 遇到截断、不定长 map（如 `0xbf`）、剩余未消耗字节或非法附加信息，坚决拒绝并判定为非法尾部，禁止自动剥离；
   - 纠正既有虚假 `b"\xa2ipfs1234"` 夹具（现已严格识别并拦截），通过标准规范 CBOR 尾部（如 `a164736f6c634300081a`）；
   - 明确标注：语法合规的 CBOR 尾部仅属于候选元数据，不构成编译器开源一致性事实认证（attestation）。
2. **确定性反汇编无统计 $n < 5$ 退化约束**：
   - 确定性静态字节码反汇编属于严谨代码解构，不属于经验统计抽样，移除无意义的 $n < 5$ 样本量退化限制；
   - 仅当字节码长度为 0 或可执行指令数分母为 0 时，才显式触发 `DEGENERATE`；
   - 线性操作码位置无法证明实际执行条件或可达性（即使存在 REVERT 操作码或 REVERT 为 0，均无法证明条件回滚、无条件执行或盲喷），机理推断统一客观判定为 **`UNKNOWN`**。
   - 路由分组等同于单一实体判定为 **`UNKNOWN`**（原假设既无法证实亦无法证伪，而非武断判定为 `NOT_AN_ENTITY`）。
3. **分域精确守恒律审计（Exact Conservation）**：
   - 全字节码原始出现次数与线性解析可执行指令计数的差值，不仅包含 PUSH 立即数负荷，亦包含剥离的元数据字节；
   - 独立记录全字节码域（whole scope）、执行域（exec scope）、剥离元数据域（metadata scope）及 PUSH 立即数负荷（push payload）；
   - 建立并验证全守恒等式：`raw_whole = executable + push_payload + metadata`，杜绝伪指令与元数据混淆。
4. **移除编造的默认块高度**：
   - 输入元数据若缺失 `block` 字段，严禁编造默认 `82783870`，显式标记为 `UNKNOWN` 或报错拒绝。
5. **只读输入、离线运行与零文件删除**：
   - 全程前台无网络、无 RPC、无 HTTP、无 SSH；
   - 严格禁止删除任何文件（不调用 `unlink` / `rmtree` / `rm`，临时夹具通过 `mkdtemp` 保留于外部目录）；
   - 真实离线产物输出至 `../mev-bot-artifacts/ops/t2/census/T016_bytecode_retry`。

---

## 2. 核心技术方法与反汇编机制

### 2.1 PUSH 立即数与真实指令隔离
反汇编引擎逐字节遍历执行域，严格依据操作码规范推进程序计数器（PC）：
- `PUSH0`（`0x5f`）：消耗 0 字节立即数，下一字节为独立可执行指令。
- `PUSH1` ~ `PUSH32`（`0x60` ~ `0x7f`）：消耗 $n = \text{op} - 0x5f$ 字节立即数，PC 前进 $1 + n$。若末尾剩余字节不足 $n$，标记为截断指令（`truncated_push`），并将剩余字节全部归入 PUSH 负荷。
- 仅在指令分界点处统计真实可执行指令，彻底隔离 PUSH 立即数内部的伪操作码。

### 2.2 严格确定长度 CBOR 解析
针对字节码末尾 2 字节声明的元数据长度 $L$：
- 严格验证 $L + 2 \le \text{len}(\text{bytecode})$ 且 $L + 2 \le 1024$。
- 对末尾截取的元数据切片进行深度递归解析，验证根项为确定长度 CBOR map（主类型 5，非 `0xbf`），且所有字节恰好被完全消耗。
- 若解析失败或格式不符，不执行自动剥离，将其全量保留于执行域中。

### 2.3 守恒律核算体系
对于目标字节码与关键敏感操作码（`0x57` JUMPI、`0xfd` REVERT）：
$$\text{len}(\text{raw}) = \text{len}(\text{exec}) + \text{len}(\text{metadata})$$
$$\text{len}(\text{exec}) = N_{\text{instructions}} + \text{bytes}_{\text{push\_payload}}$$
$$\text{count}_{\text{whole}}(X) = \text{count}_{\text{exec\_instruction}}(X) + \text{count}_{\text{push\_payload}}(X) + \text{count}_{\text{metadata}}(X)$$

---

## 3. 真实样本数据与量化守恒结果

输入来源于区块高度 **82783870** 下捕获的 2 个合约字节码。

### 3.1 合约 1: `0xa8f012faac1c999fa6ee47e4b00c1eea62d35ecb`

- **SHA-256**: `34c8021108f9a86d5d39b0cb5ce82624603557d4ac49e5a5b97bcfc5b7b2c4d7`
- **代码长度与分域**:
  - 全字节码总长: 21,972 字节
  - CBOR 候选尾部: 53 字节（声明长度 51 字节，成功通过确定长度 CBOR map 解析，包含 IPFS 与 solc 0.8.26 声明；候选元数据，非事实认证）
  - 执行域长度: 21,919 字节
  - 长度守恒: $21972 = 21919 + 53$（守恒=True）
- **执行域字节组成**:
  - 可执行指令数: 13,048 条（各占 1 字节）
  - PUSH 立即数负荷字节数: 8,871 字节
  - 执行域守恒: $21919 = 13048 + 8871$（守恒=True）
- **关键操作码分域与精确守恒核算**:
  - `0x57` (JUMPI):
    - 全局出现: 402 次
    - 执行域可执行指令: 393 次
    - 执行域 PUSH 立即数负荷: 8 次
    - 剥离元数据域中出现: 1 次
    - 全守恒等式: $402 = 393 + 8 + 1$（全守恒=True，原所谓差值 9 次实为 8 次 PUSH 负荷 + 1 次元数据字节）
  - `0xfd` (REVERT):
    - 全局出现: 160 次
    - 执行域可执行指令: 148 次
    - 执行域 PUSH 立即数负荷: 12 次
    - 剥离元数据域中出现: 0 次
    - 全守恒等式: $160 = 148 + 12 + 0$（全守恒=True）
- **选择器与诊断字符串**:
  - PUSH4 候选选择器: 160 个（去重后 112 个）
  - 可打印 Revert 诊断项: 7 项（包含 PC 20689, 21258, 21506 处的 `Panic` 标识）

### 3.2 合约 2: `0xc4dddf1ee0708dca794c9417f00398eb67497c78`

- **SHA-256**: `7d9e062e0e3250f180cc3dcf100e8568cbb5618a1e0c938644a79e247b857037`
- **代码长度与分域**:
  - 全字节码总长: 64,462 字节
  - CBOR 尾部检测: 末尾声明长度为 45,152 字节（超过 1024 上限阈值，首字节 `0xfc` 非 CBOR map 头），严格判定为非元数据尾部，未作剥离
  - 剥离元数据长度: 0 字节
  - 执行域长度: 64,462 字节
  - 长度守恒: $64462 = 64462 + 0$（守恒=True）
- **执行域字节组成**:
  - 可执行指令数: 25,867 条
  - PUSH 立即数负荷字节数: 38,595 字节
  - 执行域守恒: $64462 = 25867 + 38595$（守恒=True）
- **关键操作码分域与精确守恒核算**:
  - `0x57` (JUMPI):
    - 全局出现: 870 次
    - 执行域可执行指令: 764 次
    - 执行域 PUSH 立即数负荷: 106 次
    - 剥离元数据域中出现: 0 次
    - 全守恒等式: $870 = 764 + 106 + 0$（全守恒=True）
  - `0xfd` (REVERT):
    - 全局出现: 181 次
    - 执行域可执行指令: 88 次
    - 执行域 PUSH 立即数负荷: 93 次
    - 剥离元数据域中出现: 0 次
    - 全守恒等式: $181 = 88 + 93 + 0$（全守恒=True）
- **选择器与诊断字符串**:
  - PUSH4 候选选择器: 58 个（去重后 42 个）
  - 可打印 Revert 诊断项: 15 项（包含 PC 13280 `sink`, PC 14923 `transfer`, PC 22479 `overflow`, PC 22592 `div0`, PC 26522 `tick`）

---

## 4. 运行时证据判据动态拼装与裁决

本节严格按照第一性原理与判据变量拼装，所有结论随数据翻转，无硬编码结论：

| 评估维度 | 合约 1 裁决 | 合约 2 裁决 | 动态组装原因与判据支撑 |
| :--- | :--- | :--- | :--- |
| **利润校验 (Profit Check)** | **UNKNOWN** | **UNKNOWN** | 在无验证源码（Sourcify 返回 HTTP Error 404: Not Found）且缺少符号控制流图（CFG 节点数=0）与数据流传播约束（约束数=0）的情况下，无法折算或证明具体利润校验逻辑。 |
| **盲喷机理 (Blind Spray)** | **UNKNOWN** | **UNKNOWN** | 线性操作码位置无法证明实际执行条件或可达性（测得合约 1 REVERT 计数=148，合约 2 REVERT 计数=88；REVERT 出现甚至为 0 均无法证明条件回滚、无条件执行、私有交易或盲喷行为）；缺少动态 trace 与 CFG，机理推断统一判定为 UNKNOWN。 |
| **历史连续性 (Historical Continuity)** | **UNKNOWN** | **UNKNOWN** | 当前字节码仅提取自固定块高度 82783870；单点代码切片与历史全量区块时间跨度的代码一致性无法折算，原因是缺少历史分叉块状态的逐块字节码比对数据。 |
| **路由分组等同实体 (Router == Entity)** | **UNKNOWN** | **UNKNOWN** | 路由合约聚合（合约 1 操作码 13048 条，合约 2 操作码 25867 条）仅代表代码部署实例；将其归类为单一操作主体实体判定为 UNKNOWN，原因是原假设既无法证实亦无法证伪，缺少链下发起者凭据与签名密钥对归属证据。 |
| **Sourcify 404 全局开源判定** | **UNKNOWN** | **UNKNOWN** | Sourcify 返回 404 Not Found 仅代表 Sourcify 节点在指定链路（chainId 4663）未收录匹配元数据；无法折算为全网闭源，原因是 404 ≠ 全网无开源代码，存在未在 Sourcify 归档但已在 BscScan 等浏览器验证或第三方公开的可能。 |
| **退化判定 (Degeneracy)** | **VALID** (未退化) | **VALID** (未退化) | 确定性字节码反汇编无 $n < 5$ 经验抽样退化要求；两合约指令总数分别为 13,048 与 25,867，分母充裕无 0 退化，总体状态标记为 VALID。 |

---

## 5. 自动化测试套件与产物交付

单元测试套件 `test_t016_bytecode.py` 覆盖 8 项核心场景，测试全部通过（耗时 0.04s）：
1. `test_opcodes_inside_push_separation_and_conservation`: 验证 PUSH 立即数内 57/fd 剥离与执行域守恒律。
2. `test_zero_opcode_and_push0`: 验证 PUSH0 零立即数与 STOP 指令边界。
3. `test_truncated_hex_and_truncated_push`: 验证奇数长度 hex 报错与截断 PUSH 立即数的捕获。
4. `test_cbor_trailer_strict_parsing_and_malformed_rejection`: 验证标准 canonical solc 尾部通过、既有假 a2 夹具严格被拦截拦截、不定长 map 拦截、以及包含 57fd 的元数据守恒律。
5. `test_input_mutation_dynamically_changes_counts_and_verdicts`: 验证输入变异动态改变指令统计与裁决翻转、0 指令退化标记。
6. `test_push4_selectors_and_revert_strings_diagnostic`: 验证选择器常数与 PC 诊断可打印字符串提取。
7. `test_missing_metadata_handled_without_invented_default`: 验证缺少元数据时不编造 82783870 默认值并标记 UNKNOWN。
8. `test_real_two_contracts_pipeline_and_conservation`: 验证两个真实合约输入端到端运行与严格守恒等式成立。

产物已落盘至：
- `../mev-bot-artifacts/ops/t2/census/T016_bytecode_retry/t016_bytecode_analysis.json`
- `../mev-bot-artifacts/ops/t2/census/T016_bytecode_retry/summary.json`
（以及同胞目录 `../mev-bot-artifacts/ops/t2/census/T016_bytecode/`）。
