# L2-01/02 离线准备执行报告 (t2-liq 执行器)

- **执行器**: agy (Gemini 3.8 Flash Medium)
- **子任务目标**: L2-01 (T9 REAL 白名单、税/陈旧排除、已部署合约池型兼容核对) / L2-02 (独立目录只读报价、心跳、归因、限流退避准备)
- **分支**: `liq/l2-shadow`
- **Commit SHA**: `f5581170d8d219f432730b3d726eb1d0bd73701d`
- **Git Status**: clean（无未提交修改，不改其他分支，不 push）
- **报告生成时间**: 2026-10-09 UTC

---

## 1. 合约地址、池型与 Ohio 守卫核对结论

依据本地研究数据（`T9_RH_MULTILEG_LATENCY_AND_SLOWOPP_CN.md`、`T6_RH_NO_NODE_FEASIBILITY_CN.md`、`config/contracts.toml`、`mev-bot-artifacts/HANDOFF_20261009_CN.md` 以及 Ohio 备份归档 `ohio_archive_20261005.tgz`），**未访问任何 `~/rh`，未 SSH 远端，未连节点 18.191.158.48**：

1. **官方与核心协议地址**：
   - WETH: `0x0bd7d308f8e1639fab988df18a8011f41eacad73`
   - USDG: `0x5fc5360d0400a0fd4f2af552add042d716f1d168`
   - USDC: `0x2c03d64e101735a703bc7d7f7fa083ee91e5d326`
   - Uniswap V3 Factory: `0x1f7d7550b1b028f7571e69a784071f0205fd2efa`
   - Uniswap V4 PoolManager: `0x8366a39cc670b4001a1121b8f6a443a643e40951`
   - Uniswap V4 StateView: `0xf3334192d15450cdd385c8b70e03f9a6bd9e673b`
   - Morpho Blue: `0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010`
2. **已部署套利合约真实状态**：
   - 证据 1（`rh/live_deploy/executor_v1/deploy_record.json`）：地址 `0xd5285f7f548794eb09e1834a94b7a344fd72bfe9`（区块 77621424，源码 `ExecSimArb.sol`），回调只支持 Uniswap V3、Pancake V3、Ramses V3、Algebra，**不支持 V4，不支持 V2**。
   - 证据 2（`rh/deploy_v2/deploy_record.json`）：地址 `0x742a5a4734c8fd002c7d0a4a6c868873cb34718d`（区块 78699228，`executor_version="v2"`），无源码闭环证明支持 V4，**不推定支持 V4**。
   - 证据 3（`contracts/ArbExecutorV1.sol`）：具备 V2/V3/V4 及 Morpho 闪电贷支持，但此前仅作为 state-override 测试，链上真实部署地址为 **UNKNOWN**。
   - **结论**：现役已部署合约**不支持 V4**。L2 慢套利存在大量 V3↔V4 机会，影子阶段必须使用只读 `UniversalOpportunityQuoter.sol`（state override），若未来上线实盘必须先由用户重新部署支持 V4 的合约。
3. **Ohio 守卫事实**：
   - Ohio 上 `~/rh` 存在 `MIGRATED_TO_NODE` 守卫与 `LIVE_STOP`。新程序采用独立目录 `/home/ubuntu/ohio_research/slow_arb/`，**不触碰且不删除守卫**。

---

## 2. REAL 白名单构建与排除对账

从 T9 本地 `b_classified.json` 与 `b_raw*.jsonl` 自动化提取构建，产出 `bot/slow_arb/whitelist.json`（SHA256: `41128a6e...`）：
- **分析总簇数**: 70 簇
- **排除 TAX_ARTIFACT**: 16 簇（全部为 NET 代币 V2 池，转账探针证明买卖均含 500 bps 扣税，名义价差均为虚假伪影）
- **排除 STALE_OR_BAD_STATE**: 17 簇（包含 Rank 1 WETH $73 等，在 open+1 净利立即转负，实际持续 < 3 块或被未归因交易抹平）
- **纳入 REAL 白名单**: 37 簇
  - **证据充足 (CONFIRMED_REAL_PROBE / CONFIRMED_BASE)**: 32 簇（通过余额槽 state-override 探针确认 0 亏损转账，或标准 Base 代币）
  - **证据不足 (OK_CACHE_ONLY)**: 5 簇（明确标记为 `INSUFFICIENT_EVIDENCE`：Rank 4 Liluni, Rank 10 musebook, Rank 13 wtFGI, Rank 20 AI, Rank 25 AI；探针槽位未找到，仅引擎缓存声称无税）
- **标的分布**: 绝大多数为股票/ETF 代币（SPY, AAPL, NVDA, TSLA, GME, MSTR, QQQ, SPCX, Index）以及部分 Meme/Base 配对。

---

## 3. 独立模块设计与硬安全护栏 (bot/slow_arb/)

在独立目录 `bot/slow_arb/` 下完成了零发送、只读影子模块：
1. `quoter.py`:
   - 注入 `UniversalOpportunityQuoter` 运行时字节码（15,124 B，SHA256: `2828da95...`）至 `0x0000000000000000000000000000000000009001`。
   - 编码 `quoteRoundtripUniversal` 并在本地解码 `(size, dir, leg1Out, leg2Out, grossProfit, modelA, modelB)`。
   - 严格扣除保守 gas 成本（≥ $0.02），绝不编造虚假净利，保留全部原始字段。
2. `rate_limiter.py`:
   - 强制硬约束：`max_rps <= 2.0`（默认设置为 1.0 rps，为 L1 留出充足预算）。
   - 内置指数退避（1s → 2s → 4s → 8s → 16s），遇 429 自动退避并落盘事件。
3. `attribution.py`:
   - 跟踪连续正报价块数（`consecutive_positive_blocks`）。
   - 机会消失时自动归因：`TAKEN_BY_OTHER`（检测到竞争者 swap 事件）、`EXPIRED_NATURALLY`（无交易自然平价）、`UNKNOWN`（状态不确定）。
4. `shadow_poller.py` & `runner.py`:
   - **零发送硬线**：完全无私钥、无签名器、无交易广播接口。
   - 维持 `heartbeat.json` 与 `shadow_observations.jsonl`。
   - 支持 `FakeRpcTransport`（带明确 `[OFFLINE_TEST / FAKE_TRANSPORT]` 标签，不伪造网络请求）。

---

## 4. Ohio 部署方案与资源保留上限

独立方案文件位于 `bot/slow_arb/ohio_deploy_plan.md`：
- **独立目录**: `/home/ubuntu/ohio_research/slow_arb/`，完全避开 `~/rh`。
- **系统零改动**: 不注册 systemd service，不改 crontab，不改网络/防火墙。
- **磁盘容量上限**: 硬性限定研究目录总占用 **≤ 500 MB**（日志包含正报价采样及轮转，单文件超 50MB 自动截断，heartbeat < 1KB 覆盖写）。
- **总 RPC 预算测算**: 配额 ≤ 1.0 rps，48 小时预估请求上限 172,800 次，与 L1 预测器共享且 L1 优先。

---

## 5. 变更文件与离线测试真实输出

### 5.1 变更文件清单
```text
bot/__init__.py
bot/slow_arb/__init__.py
bot/slow_arb/UniversalOpportunityQuoter.bin-runtime
bot/slow_arb/attribution.py
bot/slow_arb/build_whitelist.py
bot/slow_arb/ohio_deploy_plan.md
bot/slow_arb/quoter.py
bot/slow_arb/rate_limiter.py
bot/slow_arb/runner.py
bot/slow_arb/shadow_poller.py
bot/slow_arb/whitelist.json
tests/test_slow_arb_offline.py
```

### 5.2 实际测试与真实原始输出
1. **测试套件**: `tests/test_slow_arb_offline.py`
   - `test_whitelist_construction_and_exclusions` [PASSED]
   - `test_rate_limiter_safety_and_429_backoff` [PASSED]
   - `test_quoter_calldata_and_evaluation` [PASSED]
   - `test_attribution_state_machine` [PASSED]
   - `test_shadow_poller_e2e_fake_transport` [PASSED]
   - **原始输出文件**: `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/evidence/pytest_slow_arb.stdout.txt`
   - **Exit Code**: `0` (5 passed in 0.11s)
2. **CLI 离线运行验收**:
   - 命令: `python3 bot/slow_arb/runner.py --offline --max-loops 3 --output-dir /Volumes/My Passport/Local-Migrations/codex-t2/tmp/slow_arb_runs`
   - **原始输出文件**: `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/evidence/runner_offline.stdout.txt`
   - **Exit Code**: `0`
   - **心跳文件生成**: `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/slow_arb_runs/heartbeat.json`
   - **标签证明**: 输出显式携带 `[OFFLINE_TEST / FAKE_TRANSPORT]`

---

## 6. 待运行命令（零发送彩排，待父代理裁决）

| 序号 | 步骤 | 待执行命令 | 预估每请求计数 | 权限/操作者 |
|---|---|---|---|---|
| 1 | 文件同步 | `scp -i ~/.ssh/aws-rh.pem -r bot/slow_arb/* ubuntu@3.18.104.246:/home/ubuntu/ohio_research/slow_arb/` | 0 | 待父授权/执行 |
| 2 | 远端 1 轮冒烟 | `python3 /home/ubuntu/ohio_research/slow_arb/runner.py --rpc-url https://rpc.mainnet.chain.robinhood.com --max-rps 1.0 --max-loops 1` | 2 requests | 待父授权/执行 |
| 3 | 48h 影子启动 | `nohup python3 /home/ubuntu/ohio_research/slow_arb/runner.py --rpc-url https://rpc.mainnet.chain.robinhood.com --max-rps 1.0 --max-loops 0 > run.log 2>&1 &` | ≤ 1.0 rps (48h ≤ 172.8k) | 待父与用户决定 |

---

## 7. 风险与下一步建议

1. **V4 池兼容风险**:
   - 现役已部署套利合约不支持 V4；影子模式仅观测理论价差。若未来决策实盘，必须前置部署支持 V4 的套利合约。
2. **OK_CACHE_ONLY 标的风险**:
   - 5 簇标的探针未扫出余额槽，实际交易可能遭遇未记录的扣税或黑名单拦截。建议若上线优先仅跑 32 个 `CONFIRMED_REAL_PROBE` / `CONFIRMED_BASE` 标的。
3. **RPC 优先级保护**:
   - L2 影子测试优先级严格低于 L1。若 L1 预测器网络或 RPC 预算紧张，L2 应立即暂停。
4. **下一步**:
   - 本报告交由父代理（t2-liq）验收；等待父代理与一级主脑裁决是否向 Ohio 部署只读采样。
