> 二级更正：重复/缺失ID不能认证；地址高位/同pair/布尔预算已修并16tests通过。实测12字段同hash成功，2.7366s/head+15；仅同块状态认证，不是持久保留或净利。fee=0可合法，费率必须<1e6。

# T010: 基于固定区块哈希 EIP-1898 单批次多字段 V3 状态一致性测量方案与离线实现

## 1. 假设与背景

### 1.1 独立实际测量假设
在 Uniswap V3 状态感知中，顺序逐次调用近端历史状态（例如 T008d 中所测的 N, N-1, N-8, N-32 等）容易遭遇近端保留期失效（near-retention expiry）或节点头部推进导致的并发状态不一致。本项 T010 提出并实现全新假设：
> **核心假设**：利用单个固定区块哈希（pinned blockhash）配合 EIP-1898 规范的单批次（batch）状态读取，能够规避顺序请求中的近端保留期失效，并对同一区块高度下共存（contemporaneous）的流动性（$L$）、手续费费率（fee）、tick 步长（tickSpacing）、以及 token0 / token1 地址顺序完成原子一致性认证。

### 1.2 与前序任务边界
- 本任务为全新多字段一致性测量（multi-field coherence measurement），非 T006 strictfork 的重试，亦非 T008b 的钩子参数任务。
- T008d 仅测试了单一 `slot0()` 字段在不同区块偏移量下的可达性；T010 针对同一区块哈希，在单次 RPC 批处理中同时提取 2 个池的 6 项核心状态，总计 12 个 `eth_call`。
- 本阶段遵从离线隔离规范：Worker 禁止发起任何真实 RPC / SSH / 网络调用，由 Primary 在通过安全审计后统一独立采集真实运行时数据。
- 明确接受负向结论或 UNKNOWN 判定：若节点对 EIP-1898 不支持或返回剪枝错误，如实输出，绝不降级或粉饰。

---

## 2. 测量架构与严格安全护栏

### 2.1 驱动与网络限制
- **严格 RPC 端点**：仅限 `http://127.0.0.1:18600`，任何其它端口、主机或协议直接抛出 `GuardViolationError` 拒绝。
- **强制健康守卫**：每次 RPC 调度前，必须重新校验 `--health-file`：
  - 时效性要求：文件时间戳年龄必须 $\le 1.0\text{ s}$（差值 $> 0\text{ s}$ 且 $\le 1.0\text{ s}$）。
  - 禁止未来时间戳：当前时间领先超过 $0.5\text{ s}$ 直接判为非法。
  - 严禁宽泛类型：时间戳必须为有限数值，严禁 `bool`、`NaN`、`inf`。
  - 故障闭合（Fail-Closed）：`healthy != True` 或 `fail_closed == True` 均在向网络发包前阻断。
- **P4 暂停守卫**：检测到 `--pause-file` 存在时，立即退出 `sys.exit(42)`，不设自动恢复。
- **预算硬上限**：
  - 墙上时钟预算 $\le 90.0\text{ s}$。
  - 总 RPC 子调用次数预算 $\le 20$ 次（包含单次查询与批处理子调用）。
- **禁止状态覆写**：严禁 `stateOverride` / `blockOverrides` 等任何覆写参数。
- **禁止文件删除**：遵循规范，代码与测试全流程严禁 `unlink` / `rmtree` / `remove`；临时 fixture 写入外部 `tempfile.mkdtemp` 目录并予以保留。

### 2.2 EIP-1898 批处理与选择器规范
离线通过标准 keccak-256 计算规范 4 字节函数选择器（经 `cast sig` 核对）：
- `slot0()`: `0x3850c7bd`
- `liquidity()`: `0x1a686502`
- `fee()`: `0xddca3f43`
- `tickSpacing()`: `0xd0c93a7c`
- `token0()`: `0x0dfe1681`
- `token1()`: `0xd21220a7`

调用规范结构：
```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "eth_call",
  "params": [
    {
      "to": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
      "data": "0x3850c7bd"
    },
    {
      "blockHash": "0x8160803b1c4a387a5372c0053b0173826873884b7b059cad7a5da1c41ecf0859",
      "requireCanonical": true
    }
  ]
}
```
若节点返回不支持 EIP-1898 块哈希调用（如包含 `unsupported blockHash`、`requireCanonical` 等错误），程序直接判定为 `UNKNOWN_EIP1898_UNSUPPORTED`，**严禁**降级为 `latest` 或区块高度重试。

---

## 3. ABI 解析、多字段边界与自洽性判定

### 3.1 字段静态解析与符号扩展
1. **`slot0()`**：严格 7 个 32 字节字（448 个十六进制字符 / 224 字节）：
   - `sqrtPriceX96`：`uint160`，必须 $> 0$。
   - `tick`：`int24`，根据 EVM 256 位补码执行符号扩展（若最高位为 1 则减去 $2^{256}$），有效边界范围 $[-887272, 887272]$。
   - `observationIndex`, `observationCardinality`, `observationCardinalityNext`：`uint16`。
   - `feeProtocol`：`uint8`。
   - `unlocked`：`bool`（必须为 0 或 1）。
2. **`liquidity()`**：`uint128`，必须 $> 0$。
3. **`fee()`**：`uint24`，必须 $> 0$。
4. **`tickSpacing()`**：`int24`，必须 $> 0$。
5. **`token0()` 与 `token1()`**：解析末尾 20 字节地址，必须非零地址（`!= 0x00...00`），且满足 Uniswap V3 规范的字典序约束：$\text{token0} < \text{token1}$。

### 3.2 区块头防重组复核机制
在批处理请求执行后：
1. 重新读取当前最新区块高度 `final_head_num`。
2. 重新请求初始区块号 $N$ 的区块头，提取 `recheck_hash`。
3. 对比 `header_hash == recheck_hash`：只有前后哈希完全一致（差值为 0）时，才允许认证为有效样本；若哈希发生变动，显式判定为 `UNVERIFIED_HASH_MISMATCH`。

### 3.3 判据退化自检与结论动态装配
- **禁止硬编码结论**：所有结论句子均由数值变量拼接而成，能够随数据动态翻转。
- **禁用形容词替代计算**：任何评价均伴随数值与差值统计（例如：成功字段数 $= 12/12$，差值 $= 0$）。
- **退化隔离**：若总字段数 $= 0$、池数量 $< 2$ 或批处理响应为空，显式标记 `DEGENERATE`，并排除出总判定。
- **认证边界声明**：显式申明“单哈希读取仅能认证同块状态字段一致性，不代表历史持久保留保证，亦不代表交易执行或净利润预估”。

---

## 4. 离线仿真测试套件覆盖

测试套件位于 `test_t010_coherent_probe.py`，全量测试均在离线 Mock 环境下运行（零网络调用）：

| 测试用例分类 | 测试方法 | 检验目标 | 结果 |
| :--- | :--- | :--- | :--- |
| **RPC 响应 ID 校验** | `test_batch_id_deduplication_and_missing_handling` | 检测重复 ID、缺失 ID，正确标记 `ID_VALIDATION_FAILED` | 通过 |
| **子调用预算超限** | `test_subcall_budget_exceeded` | 累计超过 20 次子调用时抛出 `SubcallBudgetExceededError` | 通过 |
| **重组哈希不匹配** | `test_reorg_hash_mismatch_fails_verification` | 批处理后重查哈希改变时，判定为 `UNVERIFIED_HASH_MISMATCH` | 通过 |
| **全量自洽认证** | `test_successful_coherent_verification` | 2 池 12 字段全量匹配、哈希一致，判定为 `COHERENT_VERIFIED` | 通过 |
| **Token 顺序违规** | `test_token_order_violation_incoherent` | 模拟 token0 $\ge$ token1 时，精确识别顺序违规并标记不自洽 | 通过 |
| **EIP-1898 不支持** | `test_unsupported_eip1898_returns_unknown_no_fallback` | 节点报错时返回 `UNKNOWN_EIP1898_UNSUPPORTED`，无 latest 降级 | 通过 |
| **ABI 静态解码与边界** | `test_slot0_decoding_and_sign_extension` 等 5 项 | 验证 7-word slot0、负 tick 补码、uint128/uint24 溢出与零地址拦截 | 全部通过 |
| **安全与健康守卫** | `test_health_file_checks` 等 3 项 | 覆盖过期（$>1\text{ s}$）、布尔值、NaN、未来时间戳、P4 退出码 42 | 全部通过 |

**测试执行汇总**：
- 运行命令：`python3 -m unittest test_t010_coherent_probe.py -v`
- 测试总数：14 项
- 失败数：0 项（通过率 100.0%）
- 耗时：0.004 秒

---

## 5. 交付文件与签名规范

工作区严格限定在允许文件列表：
1. `ops/tri3/t010_coherent_probe.py`：核心探测驱动与安全护栏。
2. `test_t010_coherent_probe.py`：离线自动化测试套件。
3. `ops/tri3/T010_COHERENT_CN.md`：设计与验证文档。

无任何未授权文件增删，所有测试持久化夹具存放于外部临时目录。
