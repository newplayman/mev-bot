# UniswapX OrderQuoter 链上部署运行时独立重编译认证报告 (T009)

## 1. 摘要与判据结论

> **认证声明**：本认证基于链上真实捕获的部署运行时字节码（RPC 记录）、本地已安装编译器二进制与供给官方源代码进行完全离线、确定性、可复现的比对核验。**结论为负（不匹配/依赖缺失/版本差异）是客观可接受且符合第一性原理预期的事实，绝不进行粉饰。**

### 总裁决拼装输出
- **裁决代码（verdict_code）**: `MISMATCH_COMPILER_AND_DEPENDENCIES`
- **裁决摘要（verdict_summary）**: `Attestation status: MISMATCH_COMPILER_AND_DEPENDENCIES; compiler version delta=-4 (0.8.26 vs 0.8.30); missing dependencies count=2; exact match count=0/8.`
- **退化状态（is_degenerate）**: `False`（Worker 样本量 $n = 67 \ge 5$，非退化）

---

## 2. 捕获真实链上运行时数据上下文 (Captured Runtime Context)

从 `primary_chain_deployment_probe.json` 中 RPC 方法 `eth_getCode` 提取的真实部署记录如下：

| 参数项 | 观测数值 / 散列值 | 说明 |
| :--- | :--- | :--- |
| **目标合约地址 (Target Quoter)** | `0x00000000a3db63df9078cbf3df88b4cadd5a7f58` | 与 Worker 监控目标完全对应 |
| **关联 Reactor 地址** | `0x000000007a1c8e570011eedf86a2a35593013cba` | OrderQuoter 绑定的 Reactor |
| **链标识 (Chain ID)** | `4663` | 十六进制 `0x1237` |
| **固定区块哈希 (Block Hash)** | `0xe5786c13ea432eb3be55e39fc8d7b8a935a95bbb1870f3a729fe8a012926f269` | Canonical 状态钉选 |
| **运行时原始字节数 (Raw Bytes)** | `3709` 字节 (十六进制字符长度 7418) | 链上捕获真实字节码 |
| **原始字节码 SHA256** | `b9ae999d8bf3e1f38f3d70f3ce02dad73525d49c1583ca418d20f92bdf9dc167` | 完整字节码哈希 |
| **Solidity CBOR 元数据长度** | `51` 字节 (末尾 2 字节头标为 `0x0033`) | 末尾字节切片偏移 `[-53:-2]` |
| **CBOR 提取编译器版本** | `0.8.30` | 字节键 `\x64solc\x43` 对应 `0x00 0x08 0x1e` |
| **CBOR 提取 IPFS 哈希** | `122074b5a8e9b4b30bda0bf5ad7d445717cd42be66a67f72ec662639eb993cee9f32` | 元数据散列 |
| **剥离元数据后代码字节数** | `3656` 字节 ($3709 - 51 - 2 = 3656$) | 纯执行代码段 |
| **剥离元数据后 SHA256** | `290338acc5f07fc4d39f15023732ec78abd0e501200ae55dc15e8853be666590` | 纯执行逻辑哈希 |
| **Sourcify 源码注册状态** | `HTTP_404_NOT_FOUND` | 无官方注册已验证记录 |

---

## 3. 本地编译器环境探测与版本差值计算

| 项目 | 数值 / 路径 |
| :--- | :--- |
| **本地编译器路径** | `/Users/bendu/.local/bin/solc` |
| **本地编译器版本** | `0.8.26+commit.8a97fa7a.Darwin.appleclang` |
| **链上字节码解析编译器** | `0.8.30` |
| **版本一致性判定** | `False` (不匹配) |
| **Patch 差值计算** | $26 - 30 = -4$（本地较链上落后 4 个补丁版本） |

---

## 4. 供给源代码清单与机械化依赖分析

### 4.1 供给源文件 SHA256 锚点

| 虚拟路径 | 实际磁盘路径 | 字节数 | SHA256 哈希 |
| :--- | :--- | :--- | :--- |
| `lens/OrderQuoter.sol` | `census/T009_uniswapx_quoter_sources/OrderQuoter.sol` | 3223 | `54d90eccf8b5ce434a62db019bb627e77203a810f5b3e592ed34f8103eb2b50a` |
| `interfaces/IReactorCallback.sol` | `census/T009_uniswapx_quoter_sources/IReactorCallback.sol` | 611 | `9d3b4ae2939e983f17d43117840c6750c39805d565a158bc972b78f8af516532` |
| `interfaces/IReactor.sol` | `census/T009_uniswapx_quoter_sources/IReactor.sol` | 1258 | `746782529a446f8ee500d763ba93e3bb0dfac93b5cae14f72d7606c29bcc2205` |
| `base/ReactorStructs.sol` | `T009_uniswapx_sources/ReactorStructs.sol` | 2005 | `4a67e4dd3369a2cfbc789b9d31190539f9fa9d1ebaa8b9cb98939c065f49ef6a` |

### 4.2 依赖发现与缺失清单
通过机械化解析 AST 导入关系：
1. `OrderQuoter.sol` 引用 `../interfaces/IReactorCallback.sol`、`../interfaces/IReactor.sol`、`../base/ReactorStructs.sol`（均在供给清单中）。
2. `ReactorStructs.sol` 引用：
   - `../interfaces/IValidationCallback.sol`：**缺失**（供给源目录中未包含）。
   - `solmate/src/tokens/ERC20.sol`：**缺失**（供给源目录中未包含）。
3. 缺失依赖数量：`2` 个。缺失状态下直接通过本地 `solc --standard-json` 编译时，触发 `ParserError: Source "interfaces/IValidationCallback.sol" not found` 与 `ParserError: Source "solmate/src/tokens/ERC20.sol" not found`。

---

## 5. 8 种配置编译器矩阵与全量差值计算

### 5.1 严格供给模式 (Supplied-Only Matrix, 8 种配置)
所有 8 种配置因缺少上述 2 个依赖文件，编译成功数 `0/8`，编译器报告 `2` 个致命语法错误（ParserError），生成二进制字节数均为 `0`。

### 5.2 注入最小桩依赖矩阵 (Injected Fixture Matrix, 8 种配置)
注入最小接口桩定义后，8 种配置均成功产出字节码，与链上运行时字节码的数值对比如下（基准链上原始字节数 3709，剥离后 3656）：

| 配置 ID | 优化器开关 | runs 参数 | viaIR | 产出字节数 | 原始长度差 (字节) | 原始差异字节数 | 剥离长度差 (字节) | 剥离差异字节数 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `cfg1_noopt_ir0` | False | 200 | False | 5179 | $+1470$ | 4996 | $+1470$ | 4943 |
| `cfg2_opt200_ir0` | True | 200 | False | 3130 | $-579$ | 3442 | $-579$ | 3389 |
| `cfg3_opt1000_ir0` | True | 1000 | False | 3305 | $-404$ | 3411 | $-404$ | 3358 |
| `cfg4_opt10000_ir0` | True | 10000 | False | 3502 | $-207$ | 3265 | $-207$ | 3212 |
| `cfg5_noopt_ir1` | False | 200 | True | 4803 | $+1094$ | 4678 | $+1094$ | 4625 |
| `cfg6_opt200_ir1` | True | 200 | True | 2870 | $-839$ | 3610 | $-839$ | 3557 |
| `cfg7_opt1000_ir1` | True | 1000 | True | 2954 | $-755$ | 3594 | $-755$ | 3541 |
| `cfg8_opt10000_ir1` | True | 10000 | True | 3259 | $-450$ | 3508 | $-450$ | 3455 |

- **链接引用 (Link References)**：OrderQuoter 不包含外部库动态链接占位符（`has_link_references = False`）。
- **不可变参数 (Immutable References)**：OrderQuoter 不包含部署期不可变参数槽位（`has_immutable_references = False`）。
- **差异原因核算**：本地安装编译器为 `0.8.26`，而链上 CBOR 元数据证实链上使用 `0.8.30`，存在 4 个小版本演进的 EVM 字节码生成差异，因此在所有 8 种配置下均无 exact match。

---

## 6. Worker 裁决独立重估与退化分析

Primary 对 `order_quoter_census.json` 中的 Worker 裁决指标进行独立核验：
- **总订单数 ($n$)**: `67`
- **最小样本门槛**: `5`
- **退化判定 (is_degenerate)**: `False`（因为 $n = 67 \ge 5$，且分母 $67 \ne 0$）
- **独立重估成功率**: $67 / 67 = 1.0000$ (100.0%)
- **独立重估失败率**: $0 / 67 = 0.0000$ (0.0%)
- **与 Worker 报告差值**: $|1.0 - 1.0| = 0.0000$
- **Worker 裁决验证状态**: `VALID_NUMERIC_EVALUATION` (数值验证通过)

---

## 7. 交付文件清单与 SHA256 检验码

| 文件路径 | 状态 | SHA256 哈希 |
| :--- | :--- | :--- |
| `tools/chain_census/t009_uniswapx_quoter_attest.py` | 代码 | 见 Git 状态 |
| `tests/test_t009_uniswapx_quoter_attest.py` | 测试 | 见 Git 状态 |
| `ops/tri3/T009_UNISWAPX_QUOTER_ATTEST_CN.md` | 文档 | 见 Git 状态 |
| `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxquoterattest/quoter_attestation_report.json` | 产物 | `f01863caecbd681f90100fb5c1befd0547a776bee9548eb2232c3040016e91e7` |
| `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxquoterattest/matrix_recompilation.json` | 产物 | `6292a27298497737308d727cec60d965e84f8d9b63511fbc29fd8a48ef8ed7f3` |
| `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxquoterattest/missing_dependencies_report.json` | 产物 | `d6b627f94eb6dbffed12f1a01bbb5e4b07c2e21c5e452ec1a2b6777a551ef776` |
