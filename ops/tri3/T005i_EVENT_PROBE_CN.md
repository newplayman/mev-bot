> 主代理验收更正：修正版14tests通过；测试删除动作已移除，fixture保留。离线只有OBSERVED_RECORDS，null响应记UNKNOWN/gap；线上候选身份未认证。实际5000块采样另见artifacts/ops/t2/census/REPORT-T005i.md，不以本文件旧示例当实测。

# T005i 事件探测器与离线解码器交付规范与测试报告 (v2 修订版)

## 1. 任务背景与安全边界

本任务为**全新独立的前向事件探测器（T005i Event Probe & Offline Decoder）**，并非已停止工作预算的 T005d 策略分类器的重试或修补。
本模块在工作树 `wt-census-t005-events`（分支 `r20/census-t005-events`）中实现，遵循严格的只读与离线安全规范：
- **纯标准库实现**：无第三方重依赖，无外部网络/RPC/HTTP 链接；
- **守护端口强制**：所有 RPC 连接强制经过 `localhost:18600`（或 `127.0.0.1:18600`）守卫端口，**硬编码拒绝直接访问节点端口 8547**（`SecurityViolationError`）；
- **P4 暂停保护**：检测到 `--pause-file` 存在时立即触发退出码 `42`，绝不尝试自动恢复或重试；
- **上游健康与时效检查（严格 Fail-Closed）**：`--health-file` 必须显式提供，且内容必须为 JSON 对象，满足 `healthy is True`、`fail_closed is not True`、`timestamp_wall` 必须为非布尔有限浮点数/整数、时效新鲜度 $\text{age} \le 1.0\,\text{s}$ 且未来偏差 $\text{age} \ge -0.5\,\text{s}$；任何过期、缺失或异常立即拒绝，有限预算耗尽后返回 `UNKNOWN` 状态，**严禁将网络/健康故障转化为 0 事件机会**；在触发拒绝时断言 upstream 0 calls；
- **只读白名单**：RPC 方法仅限于 `eth_getLogs`、`eth_getBlockByNumber`、`eth_blockNumber`，禁止任何状态修改或签名；
- **测试隔离与凭据保护**：所有测试均为纯 injected RPC stub 测试，所有临时 fixture 均保存在外部磁盘路径（`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/tmp_t005i_fixtures`），未提交进 Git。

---

## 2. ABI 规格与官方源验证

本模块所探测的事件签名与 Topic Hash 严格对应官方清单（`T005i_event_topics.json`），官方源链接如下：

| 事件名称 | 签名 | Topic Hash | 官方源地址 |
| :--- | :--- | :--- | :--- |
| **Morpho Liquidate** | `Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)` | `0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41` | [Morpho Blue EventsLib.sol](https://raw.githubusercontent.com/morpho-org/morpho-blue/main/src/libraries/EventsLib.sol) |
| **Uniswap V3 PoolCreated** | `PoolCreated(address,address,uint24,int24,address)` | `0x783cca1c0412dd0d695e784568c96da2e9c22ff989357a2e8b1d9b2b4e6b7118` | [Uniswap V3 IUniswapV3Factory.sol](https://raw.githubusercontent.com/Uniswap/v3-core/main/contracts/interfaces/IUniswapV3Factory.sol) |
| **Uniswap V4 Initialize** | `Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)` | `0xdd466e674ea557f56295e2d0218a125ea4b4f0f6f3307b95f85e6110838d6438` | [Uniswap V4 IPoolManager.sol](https://raw.githubusercontent.com/Uniswap/v4-core/main/src/interfaces/IPoolManager.sol) |

### 严格解码与边界约束：
1. **Morpho Liquidate**：
   - 4 个 topics（topic0 + bytes32 id + address caller + address borrower）；
   - 5 个 data words（repaidAssets, repaidShares, seizedAssets, badDebtAssets, badDebtShares 全部为 uint256）；
   - **FlashLoan 绝非清算**：Morpho `FlashLoan(address,address,uint256)` 的 topic（`0x60889053805eb5b0181512ec1653303c004a43ba541176b92a433230ab926e83`）被显式拦截并记录，绝不允许匹配或解码为 Liquidate。
2. **Uniswap V3 PoolCreated**：
   - 4 个 topics（topic0 + address token0 + address token1 + uint24 fee）；
   - 2 个 data words（int24 tickSpacing, address pool）；
   - fee 限制在 uint24 范围（$0 \le \text{fee} \le 16777215$），tickSpacing 限制在有符号 int24 二进制补码扩展范围（$[-8388608, 8388607]$）。
3. **Uniswap V4 Initialize**：
   - 4 个 topics（topic0 + bytes32 id + address currency0 + address currency1）；
   - 5 个 data words（uint24 fee, int24 tickSpacing, address hooks, uint160 sqrtPriceX96, int24 tick）；
   - tickSpacing 与 tick 严格验证 32 字节 sign extension 格式与 $[-8388608, 8388607]$ 范围；
   - sqrtPriceX96 限制在 uint160 范围（高 12 字节必须全 0）。
4. **协议身份未验证声明（Protocol Identity Unverified）**：
   - 签名匹配不等于发射源真实性。若未提供经核实的合约清单（`--verified-emitter-manifest`），事件显式标记为 `protocol_identity_unverified: true`，`emitter_verified: false`。
5. **机会与财务严谨性声明**：
   - 新池 `Initialize` / `PoolCreated` 事件标记为 `profitable_without_evidence: false`，不自动认定具有盈利性；
   - 没有同区块验证价格与还款/扣押/Gas实际成本凭证，一律标记 `usd_value: null`，`pnl_calculable: false`。

---

## 3. Primary Review 缺陷针对性修复详情

针对 Primary First Review 提出的 5 项审查缺陷，进行了深度修复与重构：

### 修复 1：`eth_getLogs` 返回值严苛校验与 Succeeded 范围原子追加
- **问题**：原逻辑对 `call("eth_getLogs") or []` 导致返回 `None` / `null` / `False` 时被假定为有效空结果，误报为 0 笔事件完成。并且在成功处理前即预先追加了 `succeeded_ranges`。
- **修复**：
  - 强制检验 `isinstance(chunk_logs, list)`，返回 `None`、`False`、字典或畸形对象一律抛错，记入 `gaps`，绝不作为空结果通过；
  - `succeeded_ranges.append` 移至 `process_logs_batch` 成功执行后；
  - 引入覆盖不变量断言：`covered_blocks + gap_blocks == total_requested`，且 `succeeded_ranges` 与 `gaps` 绝对无交集。

### 修复 2：离线数据集禁止虚标区间覆盖（OBSERVED_RECORDS）
- **问题**：离线日志仅含 block 100 和 block 1000 时，原代码基于 min/max 宣称覆盖了 901 块 `COMPLETE`。
- **修复**：
  - 离线日志无法保证中间区块连续无漏，状态标定为 `OBSERVED_RECORDS`（非 `COMPLETE`）；
  - `covered_blocks` 设为 `0`；
  - 将 `min_block`、`max_block`、`span_blocks`、`distinct_blocks_count` 作为 `observed_span` 单独展示；
  - 严禁声称每小时事件发生频率或全链无机会，显式标记退化判据。

### 修复 3：Healthguard 严格 Fail-Closed 与 Manifest 零静默降级
- **问题**：原代码缺少 health_file 时默认为 True；存在宽松 status OR 绕过；未严查未来时间戳；manifest 解析失败静默 fallback。
- **修复**：
  - 在在线模式下，未指定 `--health-file` 或文件缺失直接 fail-closed 拒绝；
  - 剔除 lax status OR，要求 `data.get("healthy") is True` 且 `fail_closed is not True`；
  - 检查 `timestamp_wall` 必须非 bool、有限数值、$\text{age} \le 1.0\,\text{s}$ 且 $\text{age} \ge -0.5\,\text{s}$；
  - 在健康检查失败或 P4 pause 触发时，严禁调用底层网络，单元测试中显式断言 `upstream 0 calls`；
  - 加载 `--topics-file` 和 `--verified-emitter-manifest` 若出现文件不存在、格式损坏或 schema 不符，立即抛出致命异常，绝不静默降级到内置默认列表。

### 修复 4：参数边界前置拒绝与畸形日志单独 Quarantine
- **问题**：未校验非正步长可能导致 chunk 无限循环；缺失 blockHash/txHash 时被折叠为同一 `(None, None, 0)`。
- **修复**：
  - 前置拒绝 `chunk_blocks <= 0`、`max_window_blocks <= 0`、`from_block > to_block` 及 `total_requested > max_window`，RPC 发起前直接拦截；
  - `process_logs_batch` 对缺失 hash/tx/logIndex 的畸形日志进行单独 quarantine，不进入 deduplication key 集合，防止遮蔽后续其他异常记录；在元数据中单独计数 `quarantined_count`。

---

## 4. 反虚构三大铁律执行标准

1. **结论零预设，变量拼装翻转**：
   - 代码中无任何预写死定性陈述；所有结论句（`assembled_conclusion`）均由 `status`、`requested_blocks`、`covered_blocks`、`gap_blocks`、`counts` 与 `duration_sec` 等数值变量动态生成；
   - 明确指出：**结论为负（如事件计数为 0、状态为 UNKNOWN 或缺口存在）是完全可接受且符合预期的真实结果，严禁粉饰**。
2. **禁止形容词替代计算**：
   - 覆盖率与差异必须紧跟精确数值与百分比，例如：
     `“请求区块区间总数 500 块，实际成功覆盖 250 块，覆盖差距为 250 块（缺失率 50.00%）”`；
   - 无法计算频率时明确写出：`“时间跨度未测得或测量不完整（持续时间 <= 0 或存在缺口），无法折算事件频率，该指标标为 DEGENERATE”`。
3. **退化判据自发诊断与报告**：
   - 当 `covered_blocks == 0`、存在 chunk gaps 或区块时间差 $\le 0$ 时，显式标记为 `DEGENERATE` 列表并从总裁决中剥离，严禁混淆。

---

## 5. 测试套件执行与验证

单元测试位于 `test_t005_event_probe.py`，采用 pure injected RPC stub 运行，无任何外部网络访问。测试覆盖全部 14 项边界：
1. `test_01_positive_morpho_liquidate_abi`: 标准 Liquidate 4 topics / 5 words 解码；
2. `test_02_positive_v3_pool_created_abi`: V3 PoolCreated 4 topics / 2 words 解码；
3. `test_03_positive_v4_initialize_abi`: V4 Initialize 有符号负数 int24 与 uint160 解码；
4. `test_04_malformed_bounds_rejection`: 越界地址、uint24 高位非零、int24 越界/补码错误、数据字数不符拦截；
5. `test_05_flashloan_never_liquidation`: FlashLoan 明确拒绝，决不映射为 Liquidate；
6. `test_06_deduplication_and_reorg_and_quarantine`: 排重、removed=True 过滤与 corrupt log 隔离，验证绝不折叠为 `(None, None, 0)`；
7. `test_07_security_url_validation`: 拒绝 8547 端口及非 18600 守护端口；
8. `test_08_p4_pause_exits_42_and_upstream_0_calls`: P4 暂停文件触发 exit(42)，断言 upstream 0 calls；
9. `test_09_health_freshness_failclosed_and_upstream_0_calls`: 检查健康状态、严格 fail-closed、布尔时间戳/NaN/未来时间戳拒绝，断言 upstream 0 calls；
10. `test_10_missing_rpc_range_gap_not_zero_and_invariants`: 注入 chunk 失败 -> status PARTIAL，记录 gap，验证 coverage 不变量；
11. `test_11_rpc_null_and_malformed_adversarial_results`: 对抗测试：eth_getLogs 返回 None/False/dict 时决不伪造完成，断言全部转为 gap 与 UNKNOWN 状态；
12. `test_12_offline_decoder_missing_middle_not_complete`: 离线跨度测试（block 100 与 1000）：断言 status 为 OBSERVED_RECORDS 而绝非 COMPLETE，covered_blocks 为 0；
13. `test_13_manifest_validation_no_silent_fallback`: 校验 manifest 语法损坏与空 events 显式报错，无静默降级；
14. `test_14_parameter_bounds_rejection`: 校验 chunk_blocks<=0、max_window<=0、负区间与超限拦截，断言 upstream 0 calls。

### 测试执行结果实录：
```text
$ python3 -m unittest -v test_t005_event_probe.py
test_01_positive_morpho_liquidate_abi (test_t005_event_probe.TestT005EventProbe.test_01_positive_morpho_liquidate_abi)
Tests standard Liquidate event decoding with 5 data words and 4 topics. ... ok
test_02_positive_v3_pool_created_abi (test_t005_event_probe.TestT005EventProbe.test_02_positive_v3_pool_created_abi)
Tests Uniswap V3 PoolCreated event decoding. ... ok
test_03_positive_v4_initialize_abi (test_t005_event_probe.TestT005EventProbe.test_03_positive_v4_initialize_abi)
Tests Uniswap V4 Initialize event with signed int24 tick and tickSpacing. ... ok
test_04_malformed_bounds_rejection (test_t005_event_probe.TestT005EventProbe.test_04_malformed_bounds_rejection)
Tests that out-of-bounds address, uint24, int24 and wrong word counts are rejected. ... ok
test_05_flashloan_never_liquidation (test_t005_event_probe.TestT005EventProbe.test_05_flashloan_never_liquidation)
Strict Rule: FlashLoan is NEVER classified as Liquidate. ... ok
test_06_deduplication_and_reorg_and_quarantine (test_t005_event_probe.TestT005EventProbe.test_06_deduplication_and_reorg_and_quarantine)
Tests that: ... ok
test_07_security_url_validation (test_t005_event_probe.TestT005EventProbe.test_07_security_url_validation)
Tests that RPC port 8547 is forbidden and only localhost:18600 is allowed. ... ok
test_08_p4_pause_exits_42_and_upstream_0_calls (test_t005_event_probe.TestT005EventProbe.test_08_p4_pause_exits_42_and_upstream_0_calls)
Tests that detecting P4 pause file exits immediately with code 42 ... [PAUSE] P4 pause file detected at /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/tmp_t005i_fixtures/test_p4_pause_signal.flag. Exiting immediately with code 42.
[PAUSE] P4 pause file detected at /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/tmp_t005i_fixtures/test_p4_pause_signal.flag. Exiting immediately with code 42.
ok
test_09_health_freshness_failclosed_and_upstream_0_calls (test_t005_event_probe.TestT005EventProbe.test_09_health_freshness_failclosed_and_upstream_0_calls)
Tests strict health check fail-closed logic: ... ok
test_10_missing_rpc_range_gap_not_zero_and_invariants (test_t005_event_probe.TestT005EventProbe.test_10_missing_rpc_range_gap_not_zero_and_invariants)
Tests injected RPC stub where one chunk fails. ... [ERROR] Chunk [1250, 1499] failed: Injected upstream timeout on chunk 1250-1499
ok
test_11_rpc_null_and_malformed_adversarial_results (test_t005_event_probe.TestT005EventProbe.test_11_rpc_null_and_malformed_adversarial_results)
Adversarial Test: ... [ERROR] Chunk [100, 199] failed: malformed_rpc_result: expected list from eth_getLogs, got NoneType: None
[ERROR] Chunk [200, 299] failed: malformed_rpc_result: expected list from eth_getLogs, got bool: False
[ERROR] Chunk [300, 399] failed: malformed_rpc_result: expected list from eth_getLogs, got dict: {'result': []}
ok
test_12_offline_decoder_missing_middle_not_complete (test_t005_event_probe.TestT005EventProbe.test_12_offline_decoder_missing_middle_not_complete)
Tests offline decoder with logs at block 100 and block 1000. ... ok
test_13_manifest_validation_no_silent_fallback (test_t005_event_probe.TestT005EventProbe.test_13_manifest_validation_no_silent_fallback)
Tests that invalid manifest files (missing file, bad JSON, schema missing topics) ... ok
test_14_parameter_bounds_rejection (test_t005_event_probe.TestT005EventProbe.test_14_parameter_bounds_rejection)
Tests that parameter violations (chunk_blocks <= 0, max_window <= 0, from > to, ... ok

----------------------------------------------------------------------
Ran 14 tests in 0.017s

OK
```

### 离线 Fixture 演示输出实录：
```bash
$ python3 tools/chain_census/t005_event_probe.py \
    --input-logs "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/tmp_t005i_fixtures/offline_missing_middle.jsonl" \
    --out-dir "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/tmp_t005i_fixtures/demo_offline_run"

[SUCCESS] Offline decode finished with status OBSERVED_RECORDS. Recorded 2 events.
```

生成之 `metadata.json` 经核验内容：
```json
{
  "status": "OBSERVED_RECORDS",
  "requested_range": {
    "from_block": null,
    "to_block": null,
    "total_blocks": 0
  },
  "succeeded_ranges": [],
  "gaps": [],
  "covered_blocks": 0,
  "gap_blocks": 0,
  "observed_span": {
    "min_block": 100,
    "max_block": 1000,
    "span_blocks": 901,
    "distinct_blocks_count": 2
  },
  "head_hashes": {
    "from_block": null,
    "to_block": null
  },
  "actual_window_duration_seconds": null,
  "counts_by_event": {
    "morpho_liquidate": 2,
    "v3_pool_created": 0,
    "v4_initialize": 0
  },
  "reorg_removed_count": 0,
  "duplicate_count": 0,
  "malformed_count": 0,
  "quarantined_count": 0,
  "total_raw_logs_recorded": 2,
  "total_decoded_events": 2,
  "protocol_identity_unverified": true,
  "degenerate_metrics": [
    "DEGENERATE: offline_logs_cannot_certify_block_range_coverage",
    "DEGENERATE: offline_duration_not_measured"
  ],
  "assembled_conclusion": "离线数据集解码完成，状态为 OBSERVED_RECORDS：离线数据无法证明连续区块覆盖，覆盖区块数记为 0（观测跨度 100 至 1000，共 901 跨度块，实际含事件的不同区块数 2）。共解码出 2 笔有效候选事件 （Liquidate=2, V3PoolCreated=0, V4Initialize=0）。无法折算每小时事件发生频率，严禁宣称完整窗口覆盖或以此断言全链无机会。 退化判据列表（已从总裁决中剔除）: [DEGENERATE: offline_logs_cannot_certify_block_range_coverage, DEGENERATE: offline_duration_not_measured]."
}
```

---

## 6. 局限性说明（Limitations）

1. **RPC 在线模式必须由 Primary 在验收后启动**：当前 probe worker 绝不连接生产环境网络，仅提供标准库只读逻辑与离线回放能力；
2. **事件发射者身份未经验证**：EVM 允许任意第三方合约发射相同签名的 Event Topic，未提供 `--verified-emitter-manifest` 前，无法证明事件发射者即为官方部署；
3. **无价格预言机与 PnL 评估**：在缺乏同区块精确 DEX 深度或预言机报价的情况下，本探针拒绝推测 USD 金额或清算利润；
4. **有限区块窗口**：单次在线探测默认窗口上限为 5000 块，跨越更大区间必须通过 Primary 协调分批运行；
5. **离线日志不作为区间覆盖凭证**：离线模式状态严格限制为 `OBSERVED_RECORDS`，覆盖区块数计为 0，不据此推导频次结论。
