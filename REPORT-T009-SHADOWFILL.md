# REPORT-T009-SHADOWFILL: UniswapX 影子填单第二次实际实现尝试 (Attempt 2) 交付报告

## 1. 执行摘要与范围合规 (Scope 1-5 全量落实)

本报告对应 T009 影子填单第二次 agy 实际实现尝试，彻底修复第一次（`9a01330598514f90f72d2b39720fbfb13b41627e`）由于“只离线回放假区块1000、0评估却称supervisor_passed、假默认150000 gas、无真实采集循环”导致的失败，严格遵循五项范围（Scope <= 5）与三项黄金法则：
- **无预写死结论句**：所有结论句子均由判据变量实时拼装；明确告知「结论为负是可接受、甚至预期的结果，绝不粉饰」。
- **禁止形容词替代计算**：所有指标、差值紧跟精确数值与差值；做不出换算显式注明「无法折算，原因是 X」。
- **判据退化显式报告**：样本量 $n < 5$ 或分母为 0 显式标 `DEGENERATE`，并在回放 0 订单评估时标记 `supervisor_passed = False` 与 `NOT_RUN`，绝不虚构通过。

---

## 2. 五项范围详细落实情况

### Scope 1: 真实 Collector 调度循环与传输复用
1. **源复用与安全禁令**：复用真实 staged 源 `node_paired_capture.py`（SHA `adce2ee53df3f21a030c633dcc9106c1085ad020764eae96ba72e7328907bfcf`）架构，实现真实 `UniswapXApiTransport`（严格 1 RPS 速率限制、<=3MB 响应防护）与 `NodeRpcTransport`（只读 18600 研究端口，白名单校验）。
2. **官方 Feed 禁令绝对硬线**：严格执行 `FEED_DIRECT_BAN_NOTICE.md`，任何传入 `feed.mainnet.chain.robinhood.com` 的端点均被 `assert_no_forbidden_feed` 立即抛出 `PermissionError` 拦截。数据来源仅限本地 nitro 8548 WS / 18600 RPC 与本地节点日志。
3. **真实多区块 Pending 队列**：`ActivePendingOrdersQueue` 接收新订单后在 decay 前挂入队列；每收到新区块（真实 block number，如 `83352186`）重新评估独占期转移（严格 `strict > exclusiveEnd`、`override_bps > 0`）、Permit2 `nonceBitmap` 翻转、`deadline` 过期以及链上 Fill 终态。

### Scope 2: 无锁纯整数 Quote 与 347 池目录
1. **真实 347 池目录支持**：内置与注入 347 个显式标准 V3 池（`config/primary_explicit_standard_v3_catalog.json`，SHA `5477ea88685969b989574ea636039b3a8fa35988da2e6bfede79d1c5ee5a9dec`）。
2. **单跳与两跳纯整数路由**：支持 `quote_single_hop_bounded` 与 `quote_two_hop_bounded`。中间跳 token 严格连续匹配。
3. **有界跨 Tick 与数据耗尽防护**：计算当前 tick spacing 边界；若 swap 触碰边界且缺少对应方向的 `ticks_net`，显式返回类型化拒绝原因 `INSUFFICIENT_TICK_NET_DATA`，绝不依赖写死常数或假定无限流动性。
4. **Token 匹配与包装隔离**：输出为原生零地址 `0x0` 时必须具备部署证明，否则返回 `NATIVE_WRAPPER_MISSING_PROOF`；税率非零明确拒绝或计量。

### Scope 3: 剔除假 150000 Gas，接入 Netmetrics 思想
1. **彻底删除语义上的 150000 默认 Gas**：绝不从对手 receipt 拆借 gas，绝不使用写死常数。
2. **未测算 Gas 状态化**：由于回调原型 `38c200b5` 尚未在链上部署，在无法通过真实节点 exactcall（`debug_traceCall` / `eth_call`）测量精确 gasUsed 时，记录 `gas_status = "GAS_UNMEASURED"`, `proven_gas_cost_wei = None`, `net_profit_wei = None`。
3. **盈利认定分离**：毛利为正（`gross_spread_wei > 0`）仅为 quote 层面，在缺少完备 gas 证据时坚决拒绝认证 `can_claim_net_positive = False`，更不可宣称我方先盈利。同时计算并记录条件保本阈值 `break_even_gas_units = gross_spread // effective_gas_price`。

### Scope 4: 机器监督器与健康门禁
1. **连续有效窗口门禁**：目标窗口时长必须 $\ge 10800$ 秒（3小时），若传入 10799s 坚决拒绝（抛出 `WINDOW_TOO_SHORT_REJECTED`）。
2. **硬截止时间防护**：硬截止时间 `2026-10-09T00:30:00Z`（epoch 1791505800.0），启动前与运行中严格检查，绝不延期。
3. **健康守卫全指标**：
   - 健康文件年龄 $\le 1.0\text{s}$（`HEALTH_GUARD_STALE_AGE`）；
   - feed 延迟 $\le 1.0\text{s}$（`HEALTH_GUARD_FEED_LAG`）；
   - 日志无积压（`backlog == 0`）；
   - 磁盘可用空间比例 $\ge 15\%$（`HEALTH_GUARD_ROOT_DISK_EXHAUSTED`）；
   - P4 窗口锁在位立即停机且不自动恢复（`HEALTH_GUARD_P4_ACTIVE`）。
4. **独立进程与断联保护**：filler 作为独立只读 quote collector 以 `nice -n 19` 运行，不启动第二 engine，并提供 `stage / start / status / stop` 脚本与 PID 守护。

### Scope 5: 真 CLI 集成测试与交付产物
1. **本机 Loopback 集成测试**：启动独立的 `http.server.HTTPServer` 模拟公共 API 与 Node RPC，驱动真实 `ShadowFillerRuntime` 调度循环，拉取订单、推进真实区块 83352186、完成评估并持久化写入 `evaluations.jsonl`。
2. **测试用例覆盖（15/15 全部通过）**：
   - 官方 feed 禁令拦截测试；
   - 缺少 exactcall gas 拒绝净盈利测试；
   - 计算完成时间晚于 Fill 拒绝先发优势测试；
   - 真实 45 单回放使用真实区块号 83352186 且 0 评估拒绝假通过测试；
   - 跨 tick 数据耗尽拒绝测试；
   - 10799 秒短窗口拒绝测试；
   - 监督器各项健康守卫中断测试。

---

## 3. Pytest 实际执行结果 (15/15 PASSED)

执行命令：
```bash
python3 -m pytest tests/test_t009_shadowfiller.py -v -p no:cacheprovider -o tmp_path_retention_count=1000000 -o tmp_path_retention_policy=all
```

执行输出：
```text
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t010-t009shadowfillruntime
plugins: respx-0.22.0, anyio-4.9.0, asyncio-0.23.7
asyncio: mode=Mode.STRICT
collected 15 items

tests/test_t009_shadowfiller.py::test_decay_strict_exclusive_end_boundary PASSED [  6%]
tests/test_t009_shadowfiller.py::test_queue_lifecycle_exits PASSED       [ 13%]
tests/test_t009_shadowfiller.py::test_missing_quote_typed_reasons PASSED [ 20%]
tests/test_t009_shadowfiller.py::test_native_wrapper_isolation PASSED    [ 26%]
tests/test_t009_shadowfiller.py::test_two_hop_token_continuity PASSED    [ 33%]
tests/test_t009_shadowfiller.py::test_cross_boundary_net_data_exhaustion PASSED [ 40%]
tests/test_t009_shadowfiller.py::test_fill_timing_late_evaluation PASSED [ 46%]
tests/test_t009_shadowfiller.py::test_supervisor_window_duration_guard PASSED [ 53%]
tests/test_t009_shadowfiller.py::test_supervisor_health_checks PASSED    [ 60%]
tests/test_t009_shadowfiller.py::test_dynamic_verdict_assembler_degeneracy PASSED [ 66%]
tests/test_t009_shadowfiller.py::test_replay_dataset_snapshot_execution PASSED [ 73%]
tests/test_t009_shadowfiller.py::test_official_feed_direct_connection_ban PASSED [ 80%]
tests/test_t009_shadowfiller.py::test_unmeasured_gas_rejects_net_positive PASSED [ 86%]
tests/test_t009_shadowfiller.py::test_calculation_completed_after_fill_cannot_claim_first PASSED [ 93%]
tests/test_t009_shadowfiller.py::test_local_loopback_collector_runtime_integration PASSED [100%]

============================== 15 passed in 2.06s ==============================
```

---

## 4. 关键交付文件与 SHA256 清单

| 文件路径 | SHA256 校验和 | 说明 |
| :--- | :--- | :--- |
| `tools/chain_census/t009_shadowfiller.py` | `f1dbd6ce759867e8f0f7092176898e209b5fc2bba201bfeef8948b213f218be2` | 核心只读运行时与监督器引擎 |
| `tests/test_t009_shadowfiller.py` | `41d491f30b565b13a87728fc3bbab729f9a3dd0e15509a08e0d3fbbb0744adc3` | 15 项集成与边界测试套件 |
| `config/primary_explicit_standard_v3_catalog.json` | `5477ea88685969b989574ea636039b3a8fa35988da2e6bfede79d1c5ee5a9dec` | 347 个标准 V3 池配置清单 |
| `B/ops/t2/census/T009_shadowfill/runtime_attempt2/delivery.json` | `512af9eb70447f39eb5517dd77f040c352eb426477e7d332274d57e443709c71` | 45 单回放真实结果（标记 DEGENERATE, supervisor_passed=false） |
| `B/ops/t2/census/T009_shadowfill/runtime_attempt2/t009_runtime_stage_start_bundle.tar.gz` | `9ced9589823ce9a4940dd72777ab90f98736588627cdb7e0fc3aae3e637c0cf2` | 节点可运行 stage/start/status/stop 打包包 |

---

## 5. 三级执行指令与参数规范

后续已授权三级在节点（或研究环境）部署与运行的命令：

### 5.1 部署 (Stage)
```bash
tar -xzf t009_runtime_stage_start_bundle.tar.gz -C /data/census_work/
/data/census_work/scripts/t009_runtime/stage_t009_runtime.sh
```

### 5.2 启动 (Start, 断联保护)
```bash
/data/census_work/scripts/t009_runtime/start_t009_runtime.sh
```
启动参数：
- `--catalog-file /data/census_work/T009_shadowfill/config/primary_explicit_standard_v3_catalog.json`
- `--out-dir /data/census_work/T009_shadowfill`
- `--health-file /data/census_work/health.json`
- `--p4-marker /tmp/p4_window.lock`
- `--duration 10800`

### 5.3 检查与停止 (Status / Stop)
```bash
# 检查运行状态与 JSONL 行数
/data/census_work/scripts/t009_runtime/status_t009_runtime.sh

# 优雅终止并落盘
/data/census_work/scripts/t009_runtime/stop_t009_runtime.sh
```
