# Rust 热路径（rh-hotpath）设计规格 v0.2

> 主脑 2026-10-05。v0.2 = v0.1 + 实盘机主脑审阅意见（`mev-bot-artifacts/ops/rusthot/RUST_HOTPATH_SPEC_REVIEW_CN.md`，用户指示照办）。§9 六项决策已全部定案。
> 范围：把"看见触发 → 交易字节离开网卡"这一段从现网 Python 引擎拆出，用 Rust 实现为独立进程；Python 保留 Governor 权威、对账、报告。
> **差分基准（oracle）= 现网 final11 `a6ba740`**（= e722cb6 + presend-journal 0232ee4）；节点读路径候选 `r20/node-provider 7028406`。不再以 final10 a0fe8f5 为准。
> 部署目标 = **节点机同机**（i4i.2xlarge，use2-az2，172.31.19.150）；迁移方案 `ops/node/MIGRATE_LIVE_TO_NODE_PLAN_CN.md`。

## v0.1 → v0.2 变更
| # | 变更 | 来源 |
|---|---|---|
| 1 | oracle 改为 final11 a6ba740，含 `--v2-guard-residual-gas once`、`--min-effective-excess-bps 3`、`--v3-onchain-fee-venues`、pair-persistence 过滤、spend-cap-settle-actual、late-log-invalidation、presend-journal、hook 跳过 | 审阅 A-1 |
| 2 | 残余守卫 gas 只扣一次（`once`）为默认；`double` 仅作差分测试 | 审阅 A-2 |
| 3 | 部署：节点机同机；分核 nitro 0–5、辅助 6、热线程 7 | 审阅 A-3、B-5 |
| 4 | lease 上限 `max_spend_wei = 3 × 2e15 = 6e15` 且 ≤ Governor 当日剩余；续发需 Python 心跳在线 | 审阅 B-2 |
| 5 | 环境变量启动时读一次（不可变）；kill-file 每次发送前同步 `stat()`，inotify 仅加速 | 审阅 B-3 |
| 6 | 意图日志默认同步 `fdatasync` + 预分配文件；Ohio 实测 ≈3 ms，节点机待测 | 审阅 B-4 |
| 7 | 块时钟主用官方 sequencer feed，节点 9642 仅备用 | 审阅 C-1 |
| 8 | AMM 数学复用 `r20/rust-fastpath1` 的 `rust_fastpath/` crate（不另写一套） | 审阅 C-2 |
| 9 | P0 直接采用现有 py-spy / latency_trace 基线 | 审阅 C-3 |
| 10 | 信号集合一致率以同一录制日志流**离线回放**判定 | 审阅 C-4 |
| 11 | 存储：一切需保留内容放 EBS `/home/ubuntu/...`，`/data` 只放链数据与可丢临时文件；源码以 origin 为准 | 审阅 D |

## 0. 目标、非目标与预注册判据

**问题**：现网 feed→发出 p50 ≈ 50 ms，首次落 qb+1 但块内 idx 73。探针证明"feed 到达即发（0.2 ms）"可落 qb+1 idx 1–7；车队 0x139e7aaf 封块后 9–20 ms 入队、47% 落 qb+1 idx=1。**瓶颈是内部延迟，不是提交通道。**

**目标**：内部处理（触发帧到达本进程 → `eth_sendRawTransaction` 请求字节写出 socket）显著压缩，同时保留现网全部资金安全闸门。

**预注册验收判据**（n < 30 标 DEGENERATE，不判）：
| 指标 | 定义（同一单调时钟） | PASS 线 |
|---|---|---|
| T_int p50 / p99（不含 fsync） | 触发帧 recv → 发送请求最后一字节 `write()` 返回，减去意图日志 fsync 段 | ≤ 2 ms / ≤ 8 ms |
| fsync 段 | 意图日志 `fdatasync` 单独报告 | 只报告（节点机 EBS 实测），不并入上行 |
| T_int 回归 | 同窗口 final11 Python 引擎对应段 | Rust p50 至少快 20 ms |
| 信号集合一致率 | **同一录制日志流离线回放**，Rust vs a6ba740 产生的信号集合 | 100%（差异逐条解释并修正其一） |
| 计划等价 | 同一输入，ArbPlan/PoolGuard calldata 与签名后 raw tx | 逐字节一致率 100% |
| 安全等价 | 现网 mutation_check_* 覆盖的每条拒绝规则在 Rust 中有对应测试 | 100% 对照表 |
| 落块效果（P4，仅观测） | qb+1 比例、块内 idx 中位数、revert/skip 率 | 只报告，不作工程验收 |

**非目标（v0.2 不做）**：重写 Governor/对账/日报；改合约；多 tx 并发在途（保持 ≤1）；基于 feed 交易的本地 EVM 预执行（v0.3 候选，§10）；对第三方提供服务。

## 1. 现网热路径与基线

```
官方 feed(块时钟) + 读通道 logs ──► shadow 事件循环: PoolStateStore.update_from_log → late-log-invalidation
   → detect.judge_pair → pair-persistence 过滤 → local_quote(local2，V3 链上动态费 venue)
   → 有效费门槛(min-effective-excess 3 bps) → ShadowOrder → engine.on_order(1 槽邮箱)
   → 执行线程: LiveRunner.process_order → live_plan(minProfit/maxBlock/deadline；残余守卫 gas once)
   → range_guard(exact|profit_band) → arbplan 编码 executeArbGuarded(selector 0x38c73b70) → Governor.evaluate/reserve
   → ExecutorSigner(逐字段复验) → LiveSubmitter(kill-file×2、nonce、spend-cap-settle-actual 记账、presend-journal fsync) → _send_raw
   → 同步等回执
```
**已有基线（Ohio，实盘机主脑提供）**：
- py-spy：主线程 98% 有效 CPU——seq_feed 帧处理 33%、Chainstack WS 25%、local_quote 14%、bootstrap 泵 15%。
- latency_trace：出队→发起 22–34 ms，其中 fsync ≈ 12 ms、签名 ≈ 2 ms、Governor 预留 ≈ 6 ms；建单→出队 6–10 ms；feed→发出 p50 ≈ 50 ms；发送偶发阻塞 1.3 s。
- 单次 fsync（Ohio EBS）≈ 3 ms（final10b 埋点）。

## 2. 总体架构（节点机同机）

```
  Nitro 容器 (cpuset 0-5)：127.0.0.1:8548 WS logs  127.0.0.1:8547 HTTP  :9642 feed 中继(备用块时钟)
  官方 sequencer feed wss://feed.mainnet.chain.robinhood.com (主块时钟)
                       │
  ┌──────────────── rh-hotpath (Rust) ────────────────────────────────────────┐
  │ 热线程(钉 core 7)：[ingest]→[state]→[detect]→[quote]→[plan]→[gate]→[sign]→[journal fdatasync]→[send] │
  │ 辅助线程(core 6)：回执跟踪、bootstrap/每块对账、kill-file inotify、控制面、事件写盘              │
  └──────────────┬──────────────────────────────────────▲─────────────────────┘
                 │ events.sock (JSONL)                    │ ctl.sock (JSON)
  ┌──────────────▼──────── Python 控制面（final11 代码复用，taskset 6）──────────────────────────────┐
  │ Governor(权威)→lease；recon_v2；receipt_ledger；日报；配置下发(白名单/taxcache/门槛/persistence 表)│
  └──────────────────────────────────────────────────────────────────────────────────────────────────┘
```

### 2.1 线程与 CPU
- nitro 容器 `--cpuset-cpus=0-5`；Rust 热线程钉 **core 7**（独占）；Rust 辅助线程与 Python 控制面钉 **core 6**。**cpuset 变更属节点生产配置，按迁移方案先观测 nitro 追平后的稳态 CPU，再由用户批准执行**（节点会话负责测量与提案）。
- 热线程：阻塞 socket + 忙等/epoll，ingest→send 全程同线程同步完成，无跨线程、无 await、热路径零分配（预分配缓冲 + `mimalloc`）。
- 发送：预建 2 条 TLS keep-alive 连接到 sequencer；热线程直接写请求，响应由辅助线程读（fire-and-forget），消除现网"发送阻塞 1.3 s 致排队"。

### 2.2 触发源与块时钟
1. **主触发：本机节点 WS `logs`**（`ws://127.0.0.1:8548`；过滤 = 白名单池地址 + V4 PoolManager；topic0 = V2 Sync/Swap、V3 Swap、V4 Swap）。
2. **主块时钟：官方 sequencer feed**（与现网 seq_feed 同源）；**节点 9642 中继仅备用**（多一跳节点处理）。
3. **降级**：节点断线或落后（沿用 7028406 `--node-max-lag-blocks` 语义）→ 暂停下单；可选切 Chainstack WS 只读并重建状态，重建完成前不下单。

### 2.3 状态正确性
- 启动 bootstrap：从本机节点 `eth_call`/`extsload` 读白名单池 slot0/liquidity/reserves 与 tick 窗口。
- 运行中只靠日志增量更新；late-log-invalidation 语义与 a6ba740 一致；每块辅助线程抽样 `eth_call` 对账，偏差即标脏、暂停该池、重建。
- `removed: true`（重组）→ 标脏重建。

## 3. 与 Python 的分工与接口
| 职责 | Rust | Python |
|---|---|---|
| 行情/状态/检测/报价/计划/签名/发送 | ✅ | — |
| Governor（日 gas、日亏损、连续失败、累计亏损） | 只执行 lease 内额度 | ✅ 权威 |
| 对账 recon、receipt ledger、日报、latency 分析 | 输出事件 | ✅ |
| 配置：白名单、taxcache、门槛、persistence 表、上限 | 只读加载、热更新 | ✅ 生成与下发 |

**Lease**：Python Governor 发放 `{lease_id, max_orders=3, max_spend_wei=min(6e15, Governor 当日剩余), expires_at=+1h}`（6e15 = 3 × 现网 `--max-spend-wei 2e15`）。Rust 每单本地扣减；每笔结果（success/revert/not_included/skipped_onchain/expired_unknown）实时回报，Python 按 `record_outcome` 记账。**续发 lease 需 Python 心跳在线**；lease 到期/耗尽/心跳超时 → Rust 立即停止下单（fail-closed）。

**接口**：Unix Domain Socket（0700 目录）：
- `ctl.sock`：`load_config`、`grant_lease`、`revoke_lease`、`heartbeat`、`arm/disarm`、`stats`、`dump_state`。
- `events.sock`（同时落盘 0600）：`signal`、`plan`、`refused{reason}`、`sent{tx_hash,nonce,T_int 分段}`、`outcome`、`state_dirty`、`feed_status`；字段沿用 latency_trace / receipt_ledger / presend-journal 命名，`recon_v2.py`、`analyze_latency_trace` 直接复用。

## 4. 资金安全（逐条对照 final11，缺一不上线）
1. **四钥匙**：mode=live、`RH_LIVE_ARMED=1`、CLI `--i-understand-this-sends-real-transactions`、Governor LIVE_TRADING。环境变量**进程启动时读一次、视为不可变**（启动后外部无法修改进程环境，与"每次读"等价）；动态关停靠 kill-file 与 Governor（lease 撤销）。
2. **kill-file**：热线程在**每次发送前同步 `stat()` `LIVE_STOP`**（微秒级）；inotify 只作提前感知，不作唯一依据。
3. **受限签名器**：只签 `executeArbGuarded` 一种形状；签前对将要签的字节逐字段复验（type2、chainId 4663、value 0、to=钉死执行器地址、selector 0x38c73b70、规范 ABI、minProfit>0、amountIn≤每币上限、direction∈{1,2}、deadline/maxBlock 窗口、gas/fee 上限、币与池白名单）——逐条移植 `executor_signer.py`，常量从同一配置读。
4. **私钥**：0600 文件、0700 目录（EBS）、非符号链接、属主校验；内存 `zeroize`；不入日志/错误/事件。
5. **意图日志（presend-journal 语义）**：默认**同步**——预分配文件 + 每单发送前 `fdatasync`；节点机 EBS gp3 实测成本单独报告。异步写只在"启动时链上 nonce 对账不一致即 halt"已实现并测试后才讨论。
6. **在途 ≤ 1**、nonce 本地管理 + 回执后链上对账（不一致即停）、order_id 与 calldata 哈希防重放、spend-cap-settle-actual 语义的先记账后发送、发送绝不自动重试、意外响应 → 永久 halt。
7. **端点白名单**：发送只允许 `sequencer.mainnet.chain.robinhood.com`；读只允许本机节点（127.0.0.1）与 Chainstack（降级）。
8. **互斥**：Rust 与 Python 引擎持有同一把 submitter state flock，任何时刻只有一个引擎能以 live 模式发单。
9. 模式 `shadow` / `dry_sign` / `refuse` / `live`，与现网同名同义。

## 5. 正确性等价（与 a6ba740 逐字节一致后才能前进）
- **AMM 数学**：**复用 `r20/rust-fastpath1` 的 `rust_fastpath/` crate**（U256 tickmath/swapmath、`quote_leg_v3_v4` 及其逐位差分向量）；rh-hotpath 只补 V2 恒积、有效费门槛、残余守卫（`once` 默认、`double` 仅差分）、pair-persistence 过滤、late-log-invalidation、hook 跳过，均以 a6ba740 Python 为 oracle。crate 需先合入 origin 再被依赖（版本钉 commit）。
- **信号集合**：同一录制日志流（Ohio 历史 run + 节点 §5 实测录制）离线回放，Rust 与 a6ba740 信号集合一致率 100%。
- **calldata / raw tx**：同一 order → 与 `arbplan.py`/`live_plan.py`/`range_guard.py` 字节一致；相同 nonce/gas 参数下签名 raw tx 字节一致。
- **黄金向量**：从 `tools/live/golden/` 与 Ohio 历史 shadow_orders 生成，放仓库，CI 跑。

## 6. 部署与存储（节点机）
- **存储（硬性）**：源码、`~/.cargo`、`~/.rustup`、`CARGO_TARGET_DIR`、构建产物、实盘状态（live_state/journal/ledger）、密钥、日志——**全部在根卷 EBS `/home/ubuntu/...`**（48 GB，当前空闲约 40 GB）。`/data`（NVMe，Stop 即清空）只放 Nitro 链数据与可丢弃临时文件。`CARGO_TARGET_DIR` 定期清理。源码以推送到 origin 的版本为准。
- 交付形态：release 二进制 + systemd 单元（不自动启用 live）；产物 sha256 记入部署记录。
- 资源预算：热线程 1 核（core 7），辅助 + Python 共用 core 6，内存 < 200 MB（估计，P0 实测）。

## 7. 技术栈（最少依赖、可审计）
Rust stable；`rust_fastpath` crate（复用）；热线程阻塞 socket + `rustls`；WS `tungstenite`（同步）；JSON 只解析 logs 通知所需字段（`sonic-rs` 或手写）；`alloy-primitives`/`alloy-sol-types`（`sol!` 直接用 ArbExecutorV2 ABI）、`k256`、`alloy-consensus`（EIP-1559）；`crossbeam`、`core_affinity`、`mimalloc`、`zeroize`、`proptest`。辅助线程可用 `tokio`。不引入 ethers-rs 全家桶 / reth。

## 8. 分阶段交付与闸门
| 阶段 | 内容 | 验收闸门 | 碰钱? |
|---|---|---|---|
| P0 骨架+测量 | crate 结构、本机节点 WS logs + 官方 feed 摄入、单调时钟打点、事件流；shadow 只统计；节点机 EBS `fdatasync` 实测 | 1 h：解析零错、帧到达→解析完成 p50 < 50 µs；与现有 py-spy/latency_trace 基线对照表 | 否 |
| P1 状态+检测+报价 | PoolStore、bootstrap、每块对账、detect/persistence/quote（复用 rust_fastpath）/有效费/残余守卫 once | 离线回放信号集合一致率 100%；U256 差分全过；实时 shadow 4 h 无状态漂移 | 否 |
| P2 计划+签名 | ArbPlan/PoolGuard 编码、受限签名器、dry_sign | calldata/raw tx 逐字节一致；签名器拒绝规则对照表 100% + mutation 测试 | 否（dry_sign 产物 0600 + 过期）|
| P3 refuse 演练 | 全流程至发送点拒绝；lease/心跳/kill-file stat/四钥匙/journal fdatasync/flock 互斥 | 预注册 T_int 判据 PASS；与 final11 同窗口对比；安全对照表复审 APPROVE | 否 |
| P4 小额实盘 | live 模式，lease 小额 | **用户批准后**启动；`live-trading-gate` 流程；逐 wei 对账 | **是** |

实现分派：每阶段拆成 agy 可独立完成的任务（spec 自包含、附黄金向量与验证命令）；主脑做差分验收、安全复审、压测；agy 连续两次失败改派 Sonnet。与实盘机主脑协调：`rust_fastpath` crate 的接口变更需双方确认。

## 9. 决策定案（v0.2）
| # | 决策 | 定案 |
|---|---|---|
| 1 | 方向 | Rust 只做热路径；Python 保留 Governor/对账/报告；同一 state flock 互斥 |
| 2 | lease | max_orders=3、1 h、max_spend_wei = min(6e15, Governor 当日剩余)；续发需 Python 心跳 |
| 3 | 环境变量 | 启动读一次；kill-file 每次发送前同步 stat() |
| 4 | 意图日志 | 默认同步 fdatasync（预分配文件）；节点机实测成本；异步需先有 nonce 对账即 halt |
| 5 | 部署 | 节点机同机；nitro 0–5 / 辅助 6 / 热线程 7（cpuset 待稳态 CPU 实测后用户批准） |
| 6 | 残余守卫 gas | `once` 默认（e722cb6 已修），`double` 仅差分 |

## 10. 后续候选（v0.3+）
- feed 交易本地预执行（`revm`）：在节点出日志前得到新池状态，可再省 1–5 ms，为"同块紧跟"打基础；正确性风险高，单独立项。
- 第二发送通道（Eira/BlockRazor）A/B；多 tx 在途；按块内位置的动态小费。

## v0.3 增补（2026-10-05，待并入正文）
- **不排队、按报价块新鲜度丢弃**：热线程在途 ≤1；在途期间到达的新信号不排队；发送前若报价块 < 当前头 − `max_quote_lag_blocks` 直接丢弃（`refused{STALE_QUOTE_BLOCK}`）。依据：节点机首窗串行执行器积压，同报价块第二单排队 762 ms 后在 k=+9 发出（实盘主脑 10/5 观测）。Python 侧同类开关 `--max-dequeue-quote-lag-blocks`（r20/stale-dequeue）。
- **触发源再评估**：§5 实测节点 WS logs 晚于官方 feed p50 9.8 ms（Chainstack 9.85 ms，打平）；实盘主脑节点机 A/B：Python 处理完 feed 帧比 Chainstack logs 晚 ~7.6 ms（主线程排队）。→ Rust 热线程直接接官方 feed 并解码；"feed 交易本地预执行"（§10）的优先级上调，待 P1 全量差分 100% 后立项。
- **控制接口**：见 `ops/hotpath/CTL_INTERFACE_DRAFT_CN.md`（lease/心跳/outcome/fail-closed，待实盘主脑对照 Governor 确认）。

## v0.4 增补（2026-10-06 05:10Z）— 落盘与日志优化
全文见 `ops/hotpath/SPEC_V04_DISK_ADDENDUM_CN.md`（实盘主脑起草，节点会话审定）。要点：热线程 syscall 白名单（D1）、意图记录二进制定长 + 单次 pwrite（D2）、预写零日志文件且热线程永不扩容（D3）、事件/诊断 SPSC 环（资金类不可丢满即 halt，诊断类满即丢计数）（D4）、发出后零写盘（D5）、介质实测与预注册决策规则（D6/D7）、诊断与意图日志隔离（D8）、可选 mlockall（D9）。

节点会话审定意见：
1. **不变量保留**：发送前意图记录必须持久化（fdatasync 或 O_DSYNC），D1–D3 只改写法不改语义；Gate 的 commit_sent 仍在意图落盘成功之后。
2. **D1 补充**：rh_sender 写 socket 时持连接 Mutex（无竞争时不进内核，可接受）；写完后向 reader 线程投递 in-flight（crossbeam send 可能触发 futex 唤醒）发生在"最后一字节写出"之后，不计入白名单区间，但须在审计报告中单列。
3. **D4 范围**：gate.rs 中 order_sent（:503）、refused（:563）、halted（:294）事件目前在调用线程同步写盘，属于 T2a 改造对象；halted 必须走资金环（不可丢）。
4. **分派调整**：T2 拆为 T2a（rh_ctl/rh_submit 的环与发出后辅助线程，现在做，与 T1 合并在 r20/rust-p3c-submit）和 T2b（rh_engine/rh_hotpath 的诊断环，并入引擎 C 段，避免与等待 P1-E2 的 B 段冲突）。T3（rh_journal_bench 新模式）独立在 r20/rust-journal-bench。
5. **D3 补充**：预写零与扩容线程使用独立文件描述符；恢复工具须能读旧 JSON 记录与新二进制记录（版本字段区分），旧格式只读。
