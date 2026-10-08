# UniswapX OrderQuoter 链上部署运行时独立重编译认证报告 (T009)

## 1. 摘要与判据结论

> **认证声明**：本认证基于链上真实捕获的部署运行时字节码（RPC 记录）、本地已安装编译器二进制与供给官方源代码进行完全离线、确定性、可复现的比对核验。**结论为负（不匹配/版本差异/字节差异）是客观可接受且符合第一性原理预期的事实，绝不进行粉饰。**

### 总裁决拼装输出
- **裁决代码（verdict_code）**: `COMPILER_VERSION_AND_BYTECODE_MISMATCH`
- **裁决摘要（verdict_summary）**: `Attestation verdict: code=COMPILER_VERSION_AND_BYTECODE_MISMATCH. Negative findings are accepted and expected under objective version divergence. Chain deployed runtime: bytes=3709, cbor_solc=0.8.30. Local compiler: path=/Users/bendu/.local/bin/solc, version=0.8.26, patch_delta=-4. Supplied sources: missing_dependencies_count=0, missing_items=[]. Actual sources compilation matrix (8 configs): successful_compiles=8/8, compiled_lengths_range=[2870, 5179], exact_raw_matches=0/8, exact_stripped_matches=0/8. Worker numeric re-evaluation: status=VALID_NUMERIC_EVALUATION, is_degenerate=False, orders_n=67, arithmetic_consistent=True, strict_identity_endorsed=False.`
- **退化状态（is_degenerate）**: `False`（Worker 样本量 $n = 67 \ge 5$，分母非 0，判定有效）
- **跨任务解析器背书状态**: `REJECTED`（Primary 已明确拒收 Worker 的 strict parser 链上行为背书，不予背书 `quoterverifiedTrue`，仅独立核验其样本数值算术）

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

| 项目 | 数值 / 路径 | 说明 |
| :--- | :--- | :--- |
| **本地编译器路径** | `/Users/bendu/.local/bin/solc` | 实际安装编译器二进制 |
| **本地编译器版本** | `0.8.26+commit.8a97fa7a.Darwin.appleclang` | 实测运行版本 |
| **链上字节码解析编译器** | `0.8.30` | 从链上 CBOR 确定性提取 |
| **版本一致性判定** | `False` | 版本不匹配 |
| **Patch 差值计算** | $26 - 30 = -4$ | 本地较链上落后 4 个补丁版本 |
| **版本约束策略** | 严格禁止网络下载/安装 0.8.30 | 编译器版本差异为有效且客观的已知原因 |

---

## 4. 供给官方源代码与完整依赖清单

Primary 在 `T009_uniswapx_quoter_sources` 提供了完整的官方源代码与清单（`source_manifest.json`，含 solmate submodule pin `27545b09183a9852f7655535d3c56f1ca46f018d`）。

### 4.1 供给源文件 SHA256 与路径映射

| 规范导入 Key (source_key) | 实际磁盘文件名 | 字节数 | SHA256 哈希 |
| :--- | :--- | :--- | :--- |
| `src/lens/OrderQuoter.sol` | `OrderQuoter.sol` | 3223 | `54d90eccf8b5ce434a62db019bb627e77203a810f5b3e592ed34f8103eb2b50a` |
| `src/interfaces/IReactorCallback.sol` | `IReactorCallback.sol` | 611 | `9d3b4ae2939e983f17d43117840c6750c39805d565a158bc972b78f8af516532` |
| `src/interfaces/IReactor.sol` | `IReactor.sol` | 1258 | `746782529a446f8ee500d763ba93e3bb0dfac93b5cae14f72d7606c29bcc2205` |
| `src/interfaces/IValidationCallback.sol` | `IValidationCallback.sol` | 503 | `32a08ffb4a3a3b3b622dfb544f62cfd51fb02faf1cfa2b52af9de82be0739ef2` |
| `src/base/ReactorStructs.sol` | `ReactorStructs.sol` | 2005 | `21ca774c25cf8e1bcfbe2ba27a652f5e04f36debda6bb8f4f01db7f1da659e2c` |
| `solmate/src/tokens/ERC20.sol` | `ERC20.sol` | 6812 | `a3a7e839f42762ef24623581542a916e838f3c7c0bef647963d1fdad0f9d208a` |

### 4.2 依赖机械化规范化检查
通过 AST/正则表达式解析所有源代码中的 import 语句并规范化解析：
1. `src/lens/OrderQuoter.sol` 导入：
   - `../interfaces/IReactorCallback.sol` $\to$ `src/interfaces/IReactorCallback.sol` (已加载)
   - `../interfaces/IReactor.sol` $\to$ `src/interfaces/IReactor.sol` (已加载)
   - `../base/ReactorStructs.sol` $\to$ `src/base/ReactorStructs.sol` (已加载)
2. `src/base/ReactorStructs.sol` 导入：
   - `../interfaces/IReactor.sol` $\to$ `src/interfaces/IReactor.sol` (已加载)
   - `../interfaces/IValidationCallback.sol` $\to$ `src/interfaces/IValidationCallback.sol` (已加载)
   - `solmate/src/tokens/ERC20.sol` $\to$ `solmate/src/tokens/ERC20.sol` (已加载)
3. **缺失依赖数量**: `0` 个（`missing_dependencies = []`），所有依赖均真实具备，不再需要且严格禁止以 synthetic stub/fixture 替代实际编译。

---

## 5. 实际官方源代码 8 档编译矩阵与全量差值计算

使用本地已安装编译器 `/Users/bendu/.local/bin/solc` (0.8.26) 对上述全部 6 个真实源文件执行标准 JSON 8 档编译矩阵：

| 配置 ID | 优化器开关 | runs 参数 | viaIR | 产出原始字节数 | 原始长度差 (字节) | 原始差异字节数 | 剥离长度差 (字节) | 剥离差异字节数 | Exact Match |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `cfg1_noopt_ir0` | False | 200 | False | 5179 | $+1470$ | 4996 | $+1470$ | 4943 | False |
| `cfg2_opt200_ir0` | True | 200 | False | 3130 | $-579$ | 3442 | $-579$ | 3389 | False |
| `cfg3_opt1000_ir0` | True | 1000 | False | 3305 | $-404$ | 3411 | $-404$ | 3358 | False |
| `cfg4_opt10000_ir0` | True | 10000 | False | 3502 | $-207$ | 3265 | $-207$ | 3212 | False |
| `cfg5_noopt_ir1` | False | 200 | True | 4803 | $+1094$ | 4678 | $+1094$ | 4625 | False |
| `cfg6_opt200_ir1` | True | 200 | True | 2870 | $-839$ | 3610 | $-839$ | 3557 | False |
| `cfg7_opt1000_ir1` | True | 1000 | True | 2954 | $-755$ | 3594 | $-755$ | 3541 | False |
| `cfg8_opt10000_ir1` | True | 10000 | True | 3259 | $-450$ | 3508 | $-450$ | 3455 | False |

### 核心观察与数字说明：
- **编译成功率**: `8/8` 均编译成功产出字节码，无编译语法错误。
- **产出字节长度波动区间**: $[2870, 5179]$ 字节，与链上基准 3709 字节相比，长度差值区间为 $[-839, +1470]$ 字节。
- **剥离后长度波动区间**: $[2817, 5126]$ 字节，与链上基准 3656 字节相比，长度差值区间为 $[-839, +1470]$ 字节。
- **链接引用 (Link References)**: 全部配置均为 `0` 项（`has_link_references = False`），无未解析的库链接占位符。
- **不可变参数 (Immutable References)**: 全部配置均为 `0` 项（`has_immutable_references = False`），无部署期构造槽位。
- **不匹配核心原因**: 链上部署使用 `solc 0.8.30`，本地为 `solc 0.8.26`，4 个 patch 版本的编译器内部优化与 IR 代码生成器迭代造成了字节码差异。

---

## 6. Worker 裁决独立重估与退化分析

Primary 对 `order_quoter_census.json` 中的 Worker 数据进行纯数字算术独立重估：
- **总订单数 ($n$)**: `67`
- **最小样本门槛**: `5`
- **退化判定 (is_degenerate)**: `False`（$n = 67 \ge 5$，分母非 0）
- **独立重估成功率**: $67 / 67 = 1.0000$ (100.0%)
- **独立重估失败率**: $0 / 67 = 0.0000$ (0.0%)
- **算术差值计算**: $|1.0 - 1.0| = 0.0000$
- **算术状态**: `VALID_NUMERIC_EVALUATION`
- **跨任务背书说明**: 严正移除 Worker 关于 `quoterverifiedTrue` 的跨任务背书（`strict_identity_endorsed = False`）。Primary 仅对数字算术负责，不背书其 strict parser。

---

## 7. 交付产物与 SHA256 检验码

| 文件路径 | 类别 | SHA256 哈希 |
| :--- | :--- | :--- |
| `tools/chain_census/t009_uniswapx_quoter_attest.py` | 脚本代码 | 见 Git 提交状态 |
| `tests/test_t009_uniswapx_quoter_attest.py` | 单元测试 | 见 Git 提交状态 |
| `ops/tri3/T009_UNISWAPX_QUOTER_ATTEST_CN.md` | 中文文档 | 见 Git 提交状态 |
| `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxquoterattest/quoter_attestation_report.json` | JSON 产物 | `beaa5c83680a74f13b7db3c003552e32cd50b91e75b56bcffb66d71b40560c7d` |
| `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxquoterattest/matrix_recompilation.json` | JSON 产物 | `9185f4e21e6f1ab3d332a7967a47e080e8f014277416a8cfbbfeb0baba3def9a` |
| `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxquoterattest/missing_dependencies_report.json` | JSON 产物 | `8ae36dffbb7c79a6aeda01a3dc4ef4b6bfda8b01cb3425945f87798cf1ee565c` |
