# T005i 事件探测器与离线解码器交付规范与测试报告

## 1. 任务背景与安全边界

本任务为**全新独立的前向事件探测器（T005i Event Probe & Offline Decoder）**，并非已停止工作预算的 T005d 策略分类器的重试或修补。
本模块在工作树 `wt-census-t005-events`（分支 `r20/census-t005-events`）中实现，遵循严格的只读与离线安全规范：
- **纯标准库实现**：无第三方重依赖，无外部网络/RPC/HTTP 链接；
- **守护端口强制**：所有 RPC 连接强制经过 `localhost:18600`（或 `127.0.0.1:18600`）守卫端口，**硬编码拒绝直接访问节点端口 8547**（`SecurityViolationError`）；
- **P4 暂停保护**：检测到 `--pause-file` 存在时立即触发退出码 `42`，绝不尝试自动恢复或重试；
- **上游健康与时效检查**：`--health-file` 必须报告健康且时效新鲜度 $\le 1.0\,\text{s}$，过期或异常立即退避拒绝，有限预算耗尽后返回 `UNKNOWN` 状态，**严禁将网络/健康故障转化为 0 事件机会**；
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

## 3. 反虚构三大铁律执行标准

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

## 4. 测试套件执行与验证

单元测试位于 `test_t005_event_probe.py`，采用 pure injected RPC stub 运行，无任何外部网络访问。测试覆盖全部 12 项边界：
1. `test_01_positive_morpho_liquidate_abi`: 标准 Liquidate 4 topics / 5 words 解码；
2. `test_02_positive_v3_pool_created_abi`: V3 PoolCreated 4 topics / 2 words 解码；
3. `test_03_positive_v4_initialize_abi`: V4 Initialize 有符号负数 int24 与 uint160 解码；
4. `test_04_malformed_bounds_rejection`: 越界地址、uint24 高位非零、int24 越界/补码错误、数据字数不符拦截；
5. `test_05_flashloan_never_liquidation`: FlashLoan 明确拒绝，决不映射为 Liquidate；
6. `test_06_deduplication_and_reorg_handling`: (blockhash, txhash, logindex) 排重与 removed=true 过滤；
7. `test_07_security_url_validation`: 拒绝 8547 端口及非 18600 守护端口；
8. `test_08_p4_pause_exits_42`: P4 暂停文件触发 exit(42)；
9. `test_09_health_freshness_enforcement`: 检查健康状态及 $\le 1.0\,\text{s}$ 时效，stale/unhealthy 拒绝请求；
10. `test_10_missing_rpc_range_gap_not_zero`: 注入 chunk 失败 -> status PARTIAL，记录 gap，严禁谎称完成或推导 0 机会；
11. `test_11_offline_decoder_e2e`: 离线 JSONL 输入解码与元数据原子落盘端到端测试；
12. `test_12_manifest_sources_match`: 验证与官方 manifest 中的 topics 和源码 URL 完全一致。

### 测试执行结果实录：
```text
$ python3 -m unittest -v test_t005_event_probe.py
test_01_positive_morpho_liquidate_abi ... ok
test_02_positive_v3_pool_created_abi ... ok
test_03_positive_v4_initialize_abi ... ok
test_04_malformed_bounds_rejection ... ok
test_05_flashloan_never_liquidation ... ok
test_06_deduplication_and_reorg_handling ... ok
test_07_security_url_validation ... ok
test_08_p4_pause_exits_42 ... [PAUSE] P4 pause file detected at ... Exiting immediately with code 42.
ok
test_09_health_freshness_enforcement ... ok
test_10_missing_rpc_range_gap_not_zero ... [ERROR] Chunk [1250, 1499] failed: Injected upstream timeout on chunk 1250-1499
ok
test_11_offline_decoder_e2e ... ok
test_12_manifest_sources_match ... ok

----------------------------------------------------------------------
Ran 12 tests in 0.003s

OK
```

---

## 5. 局限性说明（Limitations）

1. **RPC 在线模式必须由 Primary 在验收后启动**：当前 probe worker 绝不连接生产环境网络，仅提供标准库只读逻辑与离线回放能力；
2. **事件发射者身份未经验证**：EVM 允许任意第三方合约发射相同签名的 Event Topic，未提供 `--verified-emitter-manifest` 前，无法证明事件发射者即为官方部署；
3. **无价格预言机与 PnL 评估**：在缺乏同区块精确 DEX 深度或预言机报价的情况下，本探针拒绝推测 USD 金额或清算利润；
4. **有限区块窗口**：单次在线探测默认窗口上限为 5000 块，跨越更大区间必须通过 Primary 协调分批运行。
