# Rust 热路径（rh-hotpath）设计规格 v0.1 —— 待用户确认

> 主脑 2026-10-05。范围：把"看见触发 → 交易字节离开网卡"这一段从现网 Python 引擎（final10 = a0fe8f5）中拆出，用 Rust 实现为独立进程；Python 保留计划外的一切（风控权威、对账、报告）。**本文件只定架构与验收，不含实现；确认前不开工。**
> 依据：现网代码 a0fe8f5（`tools/live/engine.py`、`live_runner.py`、`live_plan.py`、`arbplan.py`、`range_guard.py`、`executor_signer.py`、`live_submitter.py`、`governor.py`；`tools/shadow/pipeline.py`、`ws_feed.py`、`amm_state.py`、`local_state.py`、`detect.py`；`contracts/ArbExecutorV2.sol`）、`HANDOFF_20261005_CN.md` §10、节点部署记录 `ops/node/NITRO_NODE_DEPLOY_RECORD_20261005_CN.md`。

## 0. 目标、非目标与预注册判据

**问题**：现网 feed→发出 p50 ≈ 50 ms（10/5 GIL 调优后），首次落 qb+1 但块内 idx 73。探针证明"feed 到达即发（0.2 ms）"可落 qb+1 idx 1–7；车队 0x139e7aaf 封块后 9–20 ms 入队、47% 落 qb+1 idx=1。**瓶颈是内部延迟，不是提交通道。**

**目标**：内部处理（触发帧到达本进程 → `eth_sendRawTransaction` 请求字节写出 socket）显著压缩，同时保留现网全部资金安全闸门。

**预注册验收判据**（P3 refuse 演练与 P4 小额实盘各自独立判定；n < 30 标 DEGENERATE，不判）：
| 指标 | 定义（同一单调时钟） | PASS 线 |
|---|---|---|
| T_int p50 / p99 | 触发帧 recv → 发送请求最后一字节 `write()` 返回 | ≤ 2 ms / ≤ 8 ms |
| T_int 回归 | 同窗口 Python 引擎对应段 | Rust p50 至少快 20 ms |
| 计划等价 | 同一输入日志流，Rust 与 Python（a0fe8f5）产生的 ArbPlan calldata | 逐字节一致率 100%（差异逐条解释并修正其一） |
| 安全等价 | 现网 mutation_check_* 覆盖的每条拒绝规则在 Rust 中有对应测试 | 100% 对照表 |
| 落块效果（P4，仅观测） | qb+1 比例、块内 idx 中位数、revert/skip 率 | 只报告，不作为工程验收（受市场影响）|

**非目标（v0.1 不做）**：重写 Governor/对账/日报；改合约；多 tx 并发在途（保持 ≤1，见 §6）；基于 feed 交易的本地 EVM 预执行（revm，列为 v0.2 候选，见 §10）；对第三方提供服务。

## 1. 现网热路径（a0fe8f5）与延迟来源

```
Chainstack WS logs ──► shadow 事件循环: PoolStateStore.update_from_log → detect.judge_pair → local_quote(local2)
   → sizing/有效费门槛(effective-fee hurdle) → ShadowOrder → engine.on_order(1 槽邮箱)
   → 执行线程: LiveRunner.process_order → live_plan.build_live_plan(minProfit/maxBlock/deadline)
   → range_guard(exact|profit_band) → arbplan ABI 编码 executeArbGuarded → Governor.evaluate/reserve
   → ExecutorSigner.sign_execute_arb(逐字段复验) → LiveSubmitter.submit(kill-file×2, nonce, 记账, 意图日志) → _send_raw
   → 同步等回执(≤30 s，期间新单被覆盖)
```
已知数字：feed→Chainstack logs 12–30 ms（节点上线后估 1–5 ms，§5 实测中）；建单→出队 6–10 ms（GIL 0.5 ms 后）；feed→发出 p50 ≈ 50 ms；发送偶发阻塞 1.3 s 致后续排队（串行执行器）。**各段细分 p50 未逐一测，Rust P0 先补齐基线**（用现网 `latency_trace` 数据 + 本进程打点）。

Python 慢的结构性原因（不是"Python 慢"一句话）：GIL 与事件循环/执行线程切换；每条日志全量 dict 解析；大整数 AMM 运算在解释器里；JSON-RPC 用 requests 同步阻塞；回执同步等待占住唯一执行线程。

## 2. 总体架构

```
            ┌──────────────── 节点 172.31.19.150 (use2-az2) ────────────────┐
            │ 8548 WS logs/newHeads   8547 HTTP (bootstrap/receipt)  9642 feed │
            └──────────┬───────────────────┬──────────────────────┬────────────┘
                       ▼                   ▼                      ▼
  ┌──────────────────────── rh-hotpath (Rust, 单进程) ─────────────────────────┐
  │ [ingest] WS 帧 → 零拷贝解析(只取 address/topics/data/block/txIndex/logIndex)  │
  │ [state]  PoolStore: V2 reserves / V3·V4 slot0+liquidity+tick 窗口            │
  │ [detect] 同币对池对价差 → 本地报价(V2 恒积 / V3·V4 跨 tick) → 有效费门槛+残余守卫 │
  │ [plan]   ArbPlan + PoolGuard(exact|profit_band) → executeArbGuarded calldata     │
  │ [gate]   硬闸: 四钥匙/kill-file/lease/上限/在途≤1/重放 → [sign] k256 EIP-1559     │
  │ [send]   预热 keep-alive 连接 → sequencer.mainnet.chain.robinhood.com            │
  │ [journal] 发送前意图记录(环形缓冲→写盘线程)   [track] 回执/结果异步跟踪            │
  └──────────────┬──────────────────────────────────────────────▲──────────────┘
                 │ 事件流 JSONL (UDS)                             │ 控制面 (UDS, JSON)
                 ▼                                                │
  ┌──────────────────── Python 控制面（现网代码复用） ─────────────────────────┐
  │ Governor(权威) 发放 lease；对账 recon_v2；日报；配置下发(白名单/taxcache/门槛)  │
  └─────────────────────────────────────────────────────────────────────────────┘
```

### 2.1 线程模型（低延迟关键）
- **热线程 1 条**，钉在独占核（`core_affinity`），自旋/`epoll` 忙等 WS socket；ingest→state→detect→plan→gate→sign→send **全部同线程同步完成**，不跨线程、不 await 调度点、不分配（预分配缓冲 + `mimalloc`）。
- **辅助线程**：回执跟踪、journal 写盘、控制面、bootstrap/刷新（tick 窗口、taxcache）——都不在热路径上，经无锁队列（`crossbeam` SPSC）交换。
- 发送用**预先建好的 TLS keep-alive 连接**（同时保 2 条，热线程直接写，响应由辅助线程读）——发送即返回（fire-and-forget），解决现网"发送阻塞 1.3 s"问题；结果由回执跟踪线程从节点拿。

### 2.2 触发源
1. **主触发：节点 WS `logs`**（过滤=白名单池地址 + V4 PoolManager；topic0 = V2 Sync/Swap、V3 Swap、V4 Swap）。节点出日志后 1–5 ms 内到达（§5 待测）。
2. **块时钟：节点 9642 feed 中继**（seq=块号），用于 maxBlockNumber/新鲜度判断，替代 newHeads RPC。
3. **备用**：节点断线 → 自动切 Chainstack WS（只读，RU 计量），切换期间**暂停下单**直到状态重建完成（与现网 GapTracker 同语义）。

### 2.3 状态正确性
- 启动 bootstrap：从节点 `eth_call`/`extsload` 读白名单池 slot0/liquidity/reserves 与 tick 窗口（节点本地 ~1 ms/次，不再受 Chainstack RU 约束）。
- 运行中只靠日志增量更新；**每块校验**：抽样池在 newHead 后由辅助线程 `eth_call` 对账，偏差即把该池标脏、暂停其下单并重建。
- 处理 `removed: true`（重组）→ 回滚到前一快照或标脏重建。

## 3. 与 Python 的分工与接口

| 职责 | Rust | Python |
|---|---|---|
| 行情/状态/检测/报价/计划/签名/发送 | ✅ | — |
| Governor（日 gas、日亏损、连续失败、累计亏损） | 只执行 lease 内额度 | ✅ 权威 |
| 对账 recon、receipt ledger、日报、latency 分析 | 输出事件 | ✅ |
| 配置：白名单、taxcache、门槛、上限 | 只读加载、热更新 | ✅ 生成与下发 |

**Lease（避免每单往返 Python）**：Python Governor 预批一张额度单 `{lease_id, max_orders, max_gas_wei, max_spend_wei, expires_at}`，Rust 每单在 lease 内本地扣减；每笔结果（success/revert/not_included/skipped_onchain/expired_unknown）实时回报，Python 按现网 `record_outcome` 记账并决定是否续发 lease。lease 到期/耗尽/Python 断连 → Rust **立即停止下单**（fail-closed）。lease 默认小额（建议 max_orders=3、1 h 有效，需用户批）。

**接口**：Unix Domain Socket，两条：
- 控制面 `ctl.sock`（JSON 请求-应答）：`load_config`、`grant_lease`、`revoke_lease`、`arm/disarm`、`stats`、`dump_state`。
- 事件流 `events.sock`（JSONL 推送，同时落盘 0600）：`signal`、`plan`、`refused{reason}`、`sent{tx_hash,nonce,T_int 分段}`、`outcome`、`state_dirty`、`feed_status`。字段命名沿用现网 `latency_trace`/`receipt_ledger`，使 `recon_v2.py`、`analyze_latency_trace` 可直接复用。

## 4. 资金安全（逐条对照现网，缺一不上线）
1. **四钥匙**（同 live_submitter）：mode=live、`RH_LIVE_ARMED=1`、CLI `--i-understand-this-sends-real-transactions`、Governor LIVE_TRADING；每单发送前在热线程内复查（读已缓存的原子标志，环境变量由辅助线程 100 ms 刷新——**偏离现网"每次调用读 os.environ"，需用户批**）。
2. **kill-file**：辅助线程 inotify 监听 `LIVE_STOP`，置原子标志；热线程发送前检查。
3. **受限签名器**：只签 `executeArbGuarded` 一种形状；签前对**将要签的字节**逐字段复验（type2、chainId 4663、value 0、to=钉死的执行器地址、selector、规范 ABI、minProfit>0、amountIn≤每币上限、direction∈{1,2}、deadline/maxBlock 窗口、gas/fee 上限、币与池白名单）——逐条移植 `executor_signer.py`，常量值从同一配置文件读取。
4. **私钥**：只从 0600 文件、0700 目录、非符号链接、属主校验后读入；内存用 `zeroize`；不出现在日志/错误/事件中。
5. **在途 ≤ 1**、nonce 本地管理 + 回执后与链上对账（不一致即停）、order_id 与 calldata 哈希防重放、先记账后发送、发送绝不自动重试、任何意外响应 → 永久 halt（写状态文件）。
6. **发送端点白名单**：只允许 `sequencer.mainnet.chain.robinhood.com`（可选第二通道需用户另批）；读端点只允许节点私网 IP 与 Chainstack。
7. 模式：`shadow`（不签）/`dry_sign`/`refuse`（全流程，发送点拒绝）/`live`，与现网同名同义。

## 5. 正确性等价（Rust 必须与 Python 现网逐字节一致后才能前进）
- **AMM 数学**：V2 恒积（含 feeBps）、V3/V4 sqrtPrice 跨 tick（含动态费 venue、V4 protocolFee）、有效费门槛、残余守卫——以 Python 实现为 oracle，差分测试：录制的真实日志流回放 + 随机化输入（`proptest`），U256 结果必须完全相等。
- **calldata**：同一 order → `arbplan.py`/`live_plan.py`/`range_guard.py` 与 Rust 的 calldata 字节一致；签名后的 raw tx 字节一致（相同 nonce/gas 参数）。
- **黄金向量**：从现网 `tools/live/golden/live_runner_f6acf31.json` 与 Ohio 历史 run 的 shadow_orders 生成；放在仓库，CI 跑。
- **已知现网缺陷不照抄**：剩余利润守卫对 gas 重复扣除（live_plan.py:515，复审已指出）——Rust 实现"开关 + 默认与现网一致"，修正由用户另行决定。

## 6. 部署与运行
- **阶段 A**：跑在实盘机（use2-az3），连节点私网（实测 RTT ~1 ms）。占 1 个独占核 + 1–2 个辅助核，内存 < 200 MB（估计）。
- **阶段 B（另行评估，需用户批）**：迁到节点同机或 az2 同 AZ，省 ~1 ms 跨 AZ。节点机追平后 CPU 余量待测。
- 交付形态：静态链接单一二进制 + systemd 单元（不自动启用 live）；构建在本地/CI，产物 sha256 记入部署记录。
- 与 Python 引擎**不能同时以 live 模式持有同一钱包**：Rust live 启动时需持有现网 state_file 的 flock（同一把锁），互斥由文件锁保证。

## 7. 技术栈（最少依赖、可审计）
Rust stable；`tokio`（仅辅助线程）、热线程用阻塞 socket + `rustls`；WS：`tungstenite`（同步版，热线程直读）；JSON：`sonic-rs` 或手写定长字段提取（只解析 logs 通知所需字段）；以太坊：`alloy-primitives`/`alloy-sol-types`（ABI，`sol!` 宏直接用 ArbExecutorV2 ABI）、`k256`（签名）、`alloy-consensus`（EIP-1559 编码）；`crossbeam`、`core_affinity`、`mimalloc`、`zeroize`、`proptest`。不引入框架级依赖（无 ethers-rs 全家桶、无 reth）。

## 8. 分阶段交付与闸门（每阶段主脑验收；资金相关阶段需用户批）
| 阶段 | 内容 | 验收闸门 | 碰钱? |
|---|---|---|---|
| P0 骨架+测量 | crate 结构、节点 WS logs/feed 摄入、单调时钟打点、事件流、shadow 模式只统计 | 对节点跑 1 h：解析零错、帧到达→解析完成 p50 < 50 µs；与 `node_lat_compare` 事件对齐 | 否 |
| P1 状态+检测+报价 | PoolStore、bootstrap、每块对账、detect/local_quote/有效费/残余守卫 | 回放 + 实时 shadow 4 h：信号集合与 Python 一致率 100%（差异逐条解释），U256 差分测试全过 | 否 |
| P2 计划+签名 | ArbPlan/PoolGuard 编码、受限签名器、dry_sign | calldata/raw tx 与 Python 逐字节一致；签名器拒绝规则对照表 100% + mutation 测试 | 否（dry_sign 文件为 bearer tx，0600 + 过期）|
| P3 refuse 演练 | 全流程至发送点拒绝；lease/kill-file/四钥匙/journal | 预注册 T_int 判据 PASS；与 Python 引擎同窗口对比；安全对照表复审 APPROVE | 否 |
| P4 小额实盘 | live 模式，lease 小额，与 Python 引擎互斥运行 | **用户批准后**才启动；`live-trading-gate` 流程；逐 wei 对账 | **是** |

实现分派：每阶段拆成 agy 可独立完成的任务（spec 自包含、附黄金向量与验证命令）；主脑做差分验收、安全复审与压测；agy 连续两次失败改派 Sonnet。

## 9. 需要用户确认的决策
1. **整体方向**：Rust 只做热路径、Python 保留风控/对账（本文件方案）——确认 / 修改。
2. **Governor lease** 默认额度（建议 max_orders=3、1 h、max_gas_wei 与现网单日上限一致）。
3. **四钥匙环境变量**由辅助线程 100 ms 刷新（替代每次读 os.environ）——可接受？
4. **意图日志**：发送前同步 fsync（安全，+0.1–1 ms 待测）还是环形缓冲异步写（更快，进程崩溃可能丢最后一条意图）？建议默认同步 fsync，P3 实测成本后再议。
5. **部署位置**：先在实盘机（阶段 A），节点同机（阶段 B）另评估——确认。
6. **live_plan.py:515 gas 重复扣除**：Rust 保持与现网一致（默认）还是直接修正？

## 10. 后续候选（v0.2+，不在本次范围）
- **feed 交易本地预执行**：解码 9642 feed 的 l2Msg 交易，用 `revm` 在本地状态上执行，**在节点出日志之前**得到新池状态（可再省 1–5 ms，并为"同块紧跟"打基础）；工作量大、正确性风险高（ArbOS 预编译、gas 规则），需单独立项。
- 第二发送通道（Eira/BlockRazor）A/B；多 tx 在途；按块内位置的动态小费。
