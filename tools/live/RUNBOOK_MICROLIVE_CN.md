# micro-live 操作手册（Ohio 现场用）

> 写给现场执行的人，用大白话。本手册里**所有会花钱的步骤（部署、canary、受限窗口、withdraw）都由用户本人执行**；
> 主脑/子代理只执行"演练"那三步（模拟、干签、拒发），它们不花钱、不发交易。
> 代码都在 `tools/live/`；下面命令都在仓库根目录（worktree）里执行。`R20-LIVE-RUN` 是这批代码的注释前缀。

## 0. 先搞清楚几个东西

| 名字 | 是什么 | 放哪 |
|---|---|---|
| **订单文件** | shadow 写的 `shadow_orders.jsonl`（追加写）。runner 像 `tail -f` 一样只读**启动之后**新写的行 | S5 会话目录里，下面用 `$S5_DIR` 代指（以现场实际路径为准） |
| **税缓存** | `rh_tax_probe_cache.json`。**所有模式都必须传**。`tokenBase` 必须在缓存里"已知、零税、没过期（24h）"才会出计划 | 现场**每天约 20:30Z 刷新**，路径以现场提供的为准，下面用 `$TAX_CACHE`。**一定用当天刚刷新的那份**；过期订单会被 `PLAN_TAX_STALE` 拒掉 |
| **限额文件** | `config/live_limits.conservative.toml`。仓库里的是**未批准**版（`approved_by_user=false`）：演练可以直接用，**live 必须用用户逐项确认后另存的副本**（`approved_by_user=true`，并把 `stop_loss_baseline_usd` 填成实测的资金量） | 部署副本放 `~/rh/secrets/live_limits.approved.toml` 之类，下面用 `$LIMITS` |
| **owner 私钥文件** | 只在 Ohio 本机、`chmod 600`、所在目录 `chmod 700`、不是软链。**绝不进命令行/环境变量/日志/文档** | `~/rh/secrets/owner.key`，下面用 `$KEY` |
| **kill file** | 它存在就全部停（runner、提交器、Governor、部署工具、withdraw 共用同一个**fail-closed**判断：文件存在、读不了、悬空软链、或它的目录不存在，都算"已触发"）。set-paused 是紧急刹车，**故意不看它** | live 必须**绝对路径**且父目录已存在，如 `/home/deploy/rh/secrets/LIVE_STOP`，下面用 `$KILL` |
| **状态目录** | `--state-dir`：Governor 计数器、账本、提交器重放保护、runner 的 stage 都在这里（**live 必填，绝对路径**）。canary 和窗口**用同一个**；每次运行的 `--out-dir` 可以新建，只放报告 | `/home/deploy/rh/live_state`，下面用 `$STATE` |
| **池白名单** | signer 允许的池子（0x+40 位 = V2/V3 池；0x+64 位 = V4 池 id） | 见 §1.3 |

```bash
export S5_DIR=...            # S5 会话目录（现场给）
export TAX_CACHE=...         # 当天刷新的税缓存（现场给）
export LIMITS=config/live_limits.conservative.toml     # 演练用；live 换成用户批准的副本
export KEY=~/rh/secrets/owner.key
export KILL=$HOME/rh/secrets/LIVE_STOP          # live 要绝对路径（不能写 ~）
export STATE=$HOME/rh/live_state                 # live 的状态目录，canary / 窗口共用，绝对路径
mkdir -p ~/rh/live_runs
export OUT=~/rh/live_runs/$(date -u +%Y%m%dT%H%M%SZ)   # 每次运行一个新目录（runner 自动建成 0700；$OUT.pools.json 是它旁边的文件）
```

## 1. 开跑之前的检查（每次都做）

1. `git rev-parse HEAD` 对一下是不是交接里写的 tip；`python3 -m pytest -q tools/live` 要全绿。
2. 税缓存是**今天**的：`ls -l $TAX_CACHE`（时间戳要在最近 24 小时内）。
3. 池白名单（仅演练用的做法）：从订单文件里把用到的池子都列出来，**只用于 dry_sign / refuse 演练**；live 的白名单必须由人挑选、人审：
   ```bash
   python3 - <<'EOF' > $OUT.pools.json
   import json, os
   from tools.live.executor_signer import parse_leg_pool_id
   pools = set()
   for line in open(os.environ["S5_DIR"] + "/shadow_orders.jsonl"):
       o = json.loads(line); p = o.get("arb_plan") or {}
       for k in ("legA", "legB"):
           if p.get(k):
               try: pools.add(parse_leg_pool_id(p[k]))
               except Exception: pass
   print(json.dumps(sorted(pools)))
   EOF
   ```
4. ETH 价格：runner 启动时要一个 ETH/USD 来把 USD 限额换算成 WETH 数量。我们**用的是 shadow 订单里的 `eth_price_usd_used`**（订单文件里最新那条），不是链上读数；也可以用 `--eth-usd 2700` 手工指定。订单文件里还没有任何订单时必须手工给。之后每笔订单的价格偏离启动价超过 20% 会被拒（`eth_price_drift`）。
5. RPC 预算：**每次调用（含 eth_call / eth_estimateGas）都算 RU**。`--max-rpc-calls` 默认 50，是硬上限。每单要用的次数（含 `--also-latest` 那次 `eth_call`，不含等 head 的轮询）：simulate 5、dry_sign 8、refuse 10、live 11；live 另外**每单预留 20 次回执查询**，所以 live **每单预留 31 次**（`31 次 = 11 + 20`，来自代码里的 `CALLS_PER_ORDER` 和 `LIVE_RECEIPT_CALL_ALLOWANCE`）。等 head 的轮询只花预算的盈余。启动自检另外用约 10 次。窗口 20 单按 `31 × 20 = 620` 再加启动和余量，给 `--max-rpc-calls 900`。演练想多跑就显式加大，并先在 RU 台账登记。
6. 订单新鲜度：`--max-order-age-ms` 默认 **1500**（距 `detected_at_utc`）。**R2 / R6 演练都用这个默认值 1500，不要改。** 理由：合约的 `minProfit` 会兜住陈旧订单（陈旧的单会 revert，只会增加白付 gas 的概率，不会损失本金）；具体阈值等 R6 数据出来再收紧。看 `runner_summary.json` 里的 `freshness_stale` 和 `latency_ms.detect_to_sign` 来决定后续收紧到多少。
7. 持久化模式：`--durability-mode {strict,deferred_aux}`（默认 **`strict`**）。
   - **`strict`（默认）**：与基线 `30fed25` 完全等价，所有写盘（含辅助日志）均立即执行 `write + flush + os.fsync`。安全保守，适合日常演练与默认实盘。
   - **`deferred_aux`**：将恢复不读的 4 个辅助日志（`governor_audit.jsonl`、`simulate.jsonl`、`runner_orders.jsonl`、`runner_events.jsonl`）的 fsync 推迟至发送后（`ledger.bind_tx` 之后）及订单处理收尾时批量冲刷；核心状态文件（`receipt_ledger.jsonl`、`governor_state.json`、`submitter_state.json` 等）绝不推迟，发送前即时 fsync。每单发送前省下 3 次辅助 fsync（约 8.7 ms 关键路径耗时）。审查通过前不在实盘启用。
   - **语义与风险**：在 `deferred_aux` 下，"审计先于状态"的落盘顺序不再成立（发送时刻核心状态已持久，而审计日志仍在 Page Cache 中等待发送后刷盘）；任何 aux flush 错误（无论是发送后冲刷、空闲期冲刷、停机已在进行时（如 kill file / SIGTERM / 预算耗尽）、或 shutdown 收尾冲刷）均会导致 runner 的退出码无条件置为 4（`EXIT_FAULT`），且在此之后绝不再评估、预留或发送任何新单。若错误发生在订单发送后的冲刷期，已发出的在途订单照常等待回执并完成完整结算（账本记账、Governor 释放预留、本地 nonce 校验），之后以退出码 4 故障停机；若主机在发送后与批量 flush 之间突发断电，仅辅助日志可能丢失末尾行，核心对账与恢复完全不受影响。**运维注意**：运行过程中切勿轮转、移动或改名这 4 个辅助日志文件（`governor_audit.jsonl`、`simulate.jsonl`、`runner_orders.jsonl`、`runner_events.jsonl`），否则下一次批量冲刷时将因 inode 校验不一致或文件缺失计入 `flush_errors` 并触发故障停机（退出码 4，失败关闭）。
8. 提速护栏选项（`r20/latency-guardrails`，全默认关闭，逐字节基线等价）：
   - `--head-anchor-refresh {off,background}`（默认 **`off`**）与 `--head-anchor-refresh-s`（默认 **`5`**，范围 1..10）：后台在公共 RPC 定时刷新 head 锚点。热路径用 feed head + 锚点，保留 30s 合理性校验与每小时 1000 次上限；`head_provider=None` 时不启动后台线程；超龄或异常自动退回同步 RPC 并计数 `head_anchor_fallback_sync`。
   - `--dedupe-reserve-fsync {off,on}`（默认 **`off`**）：`Governor.reserve` 重复预留且金额/目标/损失完全相同时跳过重复落盘（`persist=False`），严格保留原始 `created_at_utc`，崩溃恢复状态（Governor/ledger in_flight/nonce）与 off 完全一致。
   - `--await-head-mode {poll,event}`（默认 **`poll`**）：在 `--v2-guard-replaces-gate on` 路径下用 Condition 事件驱动等 head，实现为 poll 的严格超集；engine feed 头推进回调通过非阻塞 `notify_head` 真实唤醒；唤醒/超时后执行与 poll 完全相同的 feed 检查、RPC 回落读取与过期放弃语义；最坏耗时与超时语义完全对齐 poll；非 v2 路径不受影响。
   - `--receipt-poll-interval-s`（默认 **`0.5`**，范围 0.1..1.0）：回执轮询间隔，保留 0.1s 硬下限（不超过 10 次/s）。
   - `--async-post-settlement {off,on}`（默认 **`off`**）：结算后余额刷新与 nonce 核对异步执行；下一单发送（send_raw）前必须等待完成并**重新读取最新余额**以评估 EOA 下限（与 sync 拒单一致）；worker 致命异常永久锁存并停机；BudgetedTransport 互斥保护并发 peak=1；429 限速重试不误 halt；若核对失败记录 halted 状态并释放预留，立即停机（`nonce_mismatch_halt`）。

## 2. 演练（不花钱、不发交易）——跟随 S5 的订单文件

所有演练默认都读读端点 `https://rpc.mainnet.chain.robinhood.com`（公共 RPC；**默认不走 Chainstack**，runner 里没有办法指到别的主机）。唯一的例外是下面 §2.1 的 `--fast-read-*`（默认关，**启用前必须过安全审查**）。
没有 `--executor-address` 时，runner 把 `contracts/build/` 里钉住的 runtime 字节码用 **state override** 塞到一个占位地址，sender 就是 owner，所以**没部署也能演练**。

### R2：模拟（eth_call + estimateGas）

```bash
python3 -m tools.live.live_runner --mode simulate \
  --orders-file $S5_DIR/shadow_orders.jsonl --out-dir $OUT/r2 \
  --tax-cache $TAX_CACHE --limits-file $LIMITS --stage window \
  --max-rpc-calls 300 --max-runtime-s 3600 --kill-file $KILL
```
看 `$OUT/r2/`：
- **状态块对齐（R2 诊断后）**：公共 RPC 的 `latest` 会比 shadow 的信号块 N（`quote_block_number_used`）落后 2–6 块，那时状态里还没有触发价差的那笔 swap（旧版 13/13 `INSUFFICIENT_QUOTE_FOR_REPAY` 的根因）。现在 runner 先等 RPC head ≥ N（每 75 ms 轮询 `eth_blockNumber`，最多 `--max-head-wait-ms`，默认 1500；超时计入 `skipped_head_lag` 跳过），再把 `eth_call` / `eth_estimateGas` **固定在 blockNumber=N** 执行；`--also-latest`（默认开，`--no-also-latest` 关闭）再在 `latest` 上补一次 `eth_call`，用来回答"机会现在还活着吗"。签名的计划在发送前**按签名时刻重建**：`maxBlockNumber = max(N, 最新 head) + slack_blocks`（默认 **25**），`deadline = 签名时刻 + slack_seconds`（默认 **3 s**）。订单比公共 RPC 可执行历史窗口（约 4000–6900 块）更老时 eth_call 会报 `historical state ... is not available`（归 `RPC_ERROR`），离线回放旧订单文件不适用此模式。
- **发送前闸门（refuse / dry_sign / live，simulate 不做）**：签名前先重读一次 head（必须仍 ≥ N，否则按 `skipped_head_lag`），再在 `latest` 上对最终计划做一次 `eth_call`，必须 `OK_PROFIT` 才签名/发送；否则计入 `skipped_dead_at_latest`（机会已经消失，省下必然 revert 的 gas），不签名、不占 `--max-orders` 名额、不留 Governor 预留。`eth_call` 报 RPC 错误同样按失败处理（fail-closed）。`runner_summary.json` 的 `rejections.skipped_dead_at_latest` 和 `latest_gate_classes` 给出统计。等 head 结束后计划先重建一次；发送前的闸门里，计划按 `max(N, 最新 head)` 和签名时刻**再重建一次**，闸门对的就是这份最终 calldata。发送前还要检查**窗口余量**：`maxBlock − head ≥ 15` 且 `deadline − 现在 ≥ 1.5 s`（`--min-block-margin`（默认 15）/ `--min-deadline-margin-s`，签名前最后一刻再读一次 head），不满足就计入 `skipped_window_margin` 并跳过，不签名、不占名额。发送前的 head 如果倒退到 N 以下，不再等待，直接按 `skipped_head_lag` 跳过。
- **gas 实测分布与 `gas_limit_est`**：R2 诊断（状态重放）estimateGas 为 384k–535k；用 `61d78f8` 在 Ohio 重跑 R2 的实测 **p50 520k、p90 625k、max 685k**。因此 `gas_limit_est` 默认值定为 **700,000**（代码默认值、limits 加载器的回退值、两份 toml 的 `[plan]` 都是 700000）。它是 minProfit floor 定价所用的 gas 假设：真实 estimateGas 超过它的单会被 `sim_gas_above_plan_assumption` 拒绝。发送用的 `gas_limit` 仍是 estimateGas×1.3，685k×1.3≈890k，远低于 signer 的 3,000,000 硬上限。
- **同一次 R2 重跑的结论**：在报价块 N 上模拟 11/11 `OK_PROFIT`（状态对齐修复有效）；在 `latest` 上只有 1/11 OK，其余 10 个 `REVERT_NO_EDGE`——机会在 N 之后很快就没了，这是延迟竞争问题，所以才有发送前的 `latest` 闸门。
- **已知限制：顺序处理与积压（`queue_backlog`）**：runner 一次只处理一单，而且每单可能要等 head（最多 `--max-head-wait-ms`）。订单一扎堆，后面的单在队里等，轮到时已经超过 `--max-order-age-ms`，被 `freshness_stale` 丢掉。Ohio 重跑 46 单里有 20 单这样被丢，丢弃时的年龄中位数 2.7 s。**（R20-LIVE-SPEED 之后默认 `--queue-policy newest` 已针对性缓解，见 §2.1；下面是原始指标说明。）** 当时只加指标：`runner_summary.json` 的 `queue_backlog` —— `backlog_rows`（开始处理某单时，同一批里还排在它后面的行数）、`detect_to_start_ms`（发现→开始处理，每单）、`observe_to_start_ms`（tailer 读到该行→开始处理，即 runner 自己的排队时间）、`dropped_stale` / `dropped_stale_age_ms`（因过期被丢的单数及其年龄分布）。`backlog_rows` 的 p90 大于 0、或 `dropped_stale` 占比高，说明机会损失主要来自排队而不是行情本身；放量之前需要先做并发/抢占式处理（超期的单先丢、新单优先）。
- **gas 乘数**：runner 发送（dry_sign / refuse / live）的 `gas_limit` = `estimateGas × 1.3`（`--gas-limit-multiplier`，默认 1.3，要覆盖 Nitro 的 L1 部分），受 signer 的硬上限（3,000,000）约束。§3 部署工具的 ×1.2 是它自己的乘数，只用于部署交易，与此无关。
- `simulate.jsonl`：每单一行，`class` 是 `OK_PROFIT / REVERT_MIN_PROFIT / REVERT_NO_EDGE（INSUFFICIENT_QUOTE_FOR_REPAY：这一圈连本金都没赚回）/ REVERT_MAX_BLOCK / REVERT_DEADLINE / REVERT_OTHER（带原因）/ RPC_ERROR`，还有 `gas_estimate`、延迟；`quote_block`、`head_at_sim`、`head_first`、`head_lag_blocks`、`wait_ms`，以及 `sim_at_quote_block` / `sim_at_latest` 两个结果（`class` 以 N 处的结果为准）。`realized_profit_raw` 恒为 null（eth_call 看不到事件，不猜）；`OK_PROFIT` 的意思是"链上利润下限 minProfit 过了"。
- `runner_summary.json`：本该发的单数 `would_send`、各类拒绝（plan / governor / 新鲜度 / 模拟）、模拟结果分布、gas 估计分布、延迟 p50/p90、RPC 用量、启动自检每一项。
- 验收：**没有 `REVERT_OTHER`**；各池型都有 `OK_PROFIT` 或可解释的 `REVERT_MIN_PROFIT`；**不再要求 "`REVERT_MAX_BLOCK` 为 0"**——模拟固定在 N 上执行，那里的 `arbBlockNumber` 就是 N，永远测不出 maxBlock 够不够，这条验收项没有意义。maxBlock / deadline 够不够，看 **refuse / dry_sign 演练里 `runner_summary.json` 的 `window_margin`**（签名时刻 `maxBlock − head` 与 `deadline − now` 的分布，以及 `skipped_window_margin`）；`runner_summary.json` 的 `head_lag`（N−head 分布、等待时长、`skipped_head_lag`）、`simulation_classes_at_quote_block` / `simulation_classes_at_latest`（两处各自的分类分布）、`plan_params`（slack_blocks / slack_seconds 等）一起看；把 `gas_estimate` 分布拿去核对限额文件里的 `gas_limit_est`（默认 700,000，实测分布见上）。
- 若 `gas_estimate` 大于 `gas_limit_est`，该单会被 `sim_gas_above_plan_assumption` 拒掉（minProfit 是按假设 gas 定的）。
- 为省 RU，estimateGas 只对 `eth_call` 成功的单跑（revert 的单估 gas 必然同样 revert）。

### R3：干签（签名但绝不发送）

```bash
python3 -m tools.live.live_runner --mode dry_sign \
  --orders-file $S5_DIR/shadow_orders.jsonl --out-dir $OUT/r3 \
  --tax-cache $TAX_CACHE --limits-file $LIMITS --stage window \
  --key-file $KEY --pool-whitelist $OUT.pools.json \
  --max-rpc-calls 300 --max-runtime-s 3600 --kill-file $KILL
```
- 已签交易写在 `$OUT/r3/submitter/signed_*.json`（目录 0700、文件 0600，内含 `"NOT_BROADCAST": true`）。
- 验收：离线 `Account.recover_transaction(raw_tx)` 应等于 owner 地址；`runner_summary.json` 里 `signed_dry` = 模拟 `OK_PROFIT` 且 gas 合格的单数。
- 没有 `--executor-address`（override 演练）时，签出来的交易 `to` 是占位地址，**本来就发不出有意义的交易**，只用来验证签名流程。
- 演练用的是**一次性测试私钥**（不入金）更稳；用真 owner 钥匙也不会发送，但没必要。

### R6：拒发（整套 LiveSubmitter 流程跑一遍，在 `_send_raw` 被拒）

```bash
python3 -m tools.live.live_runner --mode refuse \
  --orders-file $S5_DIR/shadow_orders.jsonl --out-dir $OUT/r6 \
  --tax-cache $TAX_CACHE --limits-file $LIMITS --stage window \
  --key-file $KEY --pool-whitelist $OUT.pools.json \
  --max-rpc-calls 300 --max-runtime-s 3600 --kill-file $KILL
```
- 验收：`refused_at_send_raw` = 走到最后一步的单数；`sent` 必须是 0；`runner_summary.json` 的 `rpc.by_method` 里**不会**出现任何发送方法；`window_margin` 分布符合预期（见 R2 的验收说明）。
- 会后可以把 `simulate.jsonl` 里的模拟成功/失败，对照 shadow 的收敛裁决（WIN/LOSE）做 R6 对比。

> 演练模式下 Governor 的 `LIVE_TRADING` 两把开关是关的，所以 runner 用 Governor 的 `would_allow_if_live`（其余所有风控检查都照常生效）。

### 2.1 速度参数（R20-LIVE-SPEED）：newest 队列 / 新鲜度前移 / fast 读端点

背景（S5 实测）：orders_seen 169 单里 114 单因 `freshness_stale` 被丢；`queue_backlog` 的 `detect_to_start_ms` p50 2241 ms、p90 6193 ms；走到 `OK_PROFIT` 的 9 单在发送前的 `latest` 闸门上全部 `REVERT_NO_EDGE`。根因：按到达顺序逐单处理 + 公共 RPC 每次调用约 1 s（每单 5–8 次）。

**`--queue-policy {newest,fifo}`（默认 `newest`）**
- `newest`：每次 `poll`（文件尾部自上次以来新出现的全部行，一次读完）里，只处理 `detected_at_utc` 最新的那一单（并列取后写入的行）；该批里其余有时间戳的单直接计入 `skipped_superseded`（journal 里 `outcome=skipped_superseded`、带 `superseded_by`），**不做任何 RPC**。时间戳缺失/乱码的行不算"可处理"：原样交给 `process_order`，仍按 `freshness_age_unknown` 丢弃，不计入 superseded，也永远不会被选为"最新"。在途单 / 正在处理的单不受影响（处理是同步的；下一批里被选中的单遇到未决在途单照旧触发 `in_flight_unresolved` 故障）。
- `fifo`：旧行为，每单按到达顺序处理（`--queue-policy fifo` 显式指定）。
- `runner_summary.json`：`rejections.skipped_superseded`、`queue_backlog.skipped_superseded` / `superseded_per_pick`（每次选单时被顶掉的行数分布）/ `queue_policy`，以及 `queue_backlog.processed_detect_to_start_ms`（**真正被处理的单**在开始处理时的年龄分布，这才是"检测→开始"的真实延迟；`detect_to_start_ms` 仍是所有单）。

**新鲜度前移**：年龄（`detected_at_utc` 起算）超过 `--max-order-age-ms` 的单在**任何 RPC 之前**就丢（本来如此，现在有测试锁死：stale 单的 RPC 用量为 0）；并且等 head 的循环里一旦年龄超限就**立即放弃**（`dropped_stale`，journal `stage=head_wait`，`queue_backlog.dropped_stale_in_head_wait`），不再傻等满 `--max-head-wait-ms`。

**head 取"见过的最大值"**：公共/负载均衡端点可能读到比上一次更低的 head。runner 记录见过的最大 head（summary `fast_read.max_head_seen`），等 head、plan 基准块、窗口余量计算一律用它。N 上的 `eth_call` / `eth_estimateGas` 若报 `header not found`，**只重试一次**（间隔一个 `--head-poll-ms`，`fast_read.header_not_found_retries` 计数；`latest` 永不重试）。

**fast 读端点（`--fast-read-secrets-file PATH` 或 `--fast-read-endpoint-env ENV_NAME`，默认全关）**
- 作用：runner 的**全部只读调用**（`eth_blockNumber` / `eth_call`（N 与 latest）/ `eth_estimateGas` / `eth_gasPrice` / `eth_getBalance` / `eth_getCode` / `eth_chainId` / `eth_getBlockByNumber` / 回执与 nonce 查询）以及 submitter 的 Reader（同一个带预算的 transport，构造时传入）都改走这一个端点；**没有任何回退到公共 RPC 的路径**。**发送端点仍然只能是 sequencer，一行未改**。
- URL（含 API key）**只能**来自：`--fast-read-secrets-file`（与 shadow 同格式的 dotenv，键 `RH_SHADOW_RPC_HTTP_URL`，由 `tools.shadow.provider.load_provider_config` 读取——它会**先看进程环境变量 `RH_SHADOW_RPC_HTTP_URL`**，再看文件；live 单向导入 shadow，shadow 不 import live），或 `--fast-read-endpoint-env` 指定名字的环境变量。**绝不进命令行、日志、summary、异常**：任何地方只显示 `https://<host>/REDACTED`；写进 `runner_*.jsonl` / summary 的文本还会再过一遍 URL/key 的清洗（`_scrub`）。把 URL 误贴到 `--fast-read-endpoint-env` 会被拒，且报错里不回显它。
- host 守卫：URL 必须是 `https`、host 以 `.core.chainstack.com` 结尾（`fast_read.CHAINSTACK_HOST_SUFFIXES`，主脑已核实真实 host；前面至少还有一个 label，不接受 `.chainstack.com` / `.p2pify.com`）、无 userinfo、端口只能 443、无 query/fragment、path 只含保守字符集（即 key）。可选 `--fast-read-host HOST` 要求 host **精确等于**它。
- 只读 + 护栏：全部调用仍走 `live_submitter.Reader` 的只读方法白名单，transport 与公共路径同一套（`trust_env=False`、不跟随重定向、失败只报异常类名）。
- 预算与计费：每次调用都计入同一个 `--max-rpc-calls`；`runner_summary.json` 的 `fast_read` 单独统计（`calls` / `http_requests` / `http_429` / `slot_waits` / `refused_rate_limited` / `skipped_fast_rate_limited`），Chainstack 按 RU 计费，请按 `calls` 登记 RU 台账。
- 限速：进程内滑动窗口 `--fast-read-max-rps`（默认 **8**：Chainstack 账号约 25 RPS 且与 S5 共用，S5 自身限速 22）。超速的调用会睡到有名额（≤1 s）。**注意：限速会给多调用的单加延迟**（refuse/live 每单 8–10 次读，超出首个突发额度的部分每次要等约 1/rps s）。收到 HTTP 429 → 指数退避（0.5 s 起，翻倍，封顶 5 s，尊重 `Retry-After`）；**从评估到扣费（charge）之前的整个阶段**（含签名、submitter 的发送前读取）遇到退避/429 → 该单整体跳过（`skipped_fast_rate_limited`，此时还没扣费；live 下会释放预占），**绝不回退到公共 RPC**；**只有 tx 已发出之后的回执等待**（以及启动自检）限速器才改为"耐心"：等退避结束并重试（最多 5 次）；耐心也失败则 `internal_error` fail-closed 停机，tx 留在账本未决里。
- **扣费前再复查余量（任何端点都生效）**：submitter 在 refuse/live 里签名之后、charge 之前还要读 head 和 nonce（可能被限速/重试拖慢）。runner 让 submitter 经一个守卫 transport 读取：读到的 head 计入"见过的最大 head"，并在 nonce 读完（charge 之前的最后一次读）后复查 `maxBlock - 最大 head ≥ --min-block-margin`（15）与 `deadline - 现在 ≥ --min-deadline-margin-s`（1.5 s），不够就跳过（`skipped_window_margin`，journal `stage=before_charge`，释放预占，不扣费）。
- **输出清洗**：`main()` 打印的 stop_reason、致命异常等所有 stderr/stdout 输出都经过 `scrub_text`（已知 URL/key + 任意 `*.chainstack.com` URL → `REDACTED`）。
- **负载均衡与闸门（已处理）**：Chainstack 各后端 head 有 ±十几块抖动，所以最终闸门的 `eth_call` 与 simulate 阶段那次参考调用**不再用 `latest`，而是钉在"见过的最大 head"（hex 块号）**。落后的后端会报 `header not found` / `unknown block`：换一次请求重试一次（负载均衡可能分到另一个后端）；仍失败则跳过该单（`skipped_gate_head_unavailable`，fail-closed）。N 上的模拟仍沿用 header-not-found 单次重试。另：state-override 演练（无 `--executor-address`）要求 Chainstack 支持 `eth_call` 的第三个参数（state override），否则所有模拟会 `RPC_ERROR`。
- **启用前必须经过安全审查（硬要求）**：fast 端点会把 API key 交给一个新的网络出口，并把每笔单的读状态（含最终闸门）移到一个不同的、负载均衡的后端。审查清单：(1) `fast_read.py` 全文（URL 来源、host/路径校验、日志/异常/summary 中的 URL 清洗、transport 护栏）；(2) `live_runner.py` 里 `_setup_fast_read` / `_head` / `process_order` 包装（耐心/不耐心切换、`_in_submit`）；(3) 确认发送路径（`live_submitter.LIVE_ALLOWED_SEQUENCER_HOSTS` 与 sequencer transport）未被触碰；(4) 在 `refuse` 模式用真实端点完整演练一轮、核对 `fast_read.*` 计数与 `rpc.used` 一致、核对没有任何 key 出现在 `$OUT` 目录（`grep -r <key片段> $OUT`）；(5) 上述负载均衡闸门风险的取舍。**审查通过并由用户批准之前，不要在 `--mode live` 上启用。**

示例（refuse 演练，URL 在 shadow 的 secrets 文件里，不在命令行）：

```bash
python3 -m tools.live.live_runner --mode refuse --session-dir $S5_DIR --out-dir $OUT --tax-cache $TAX_CACHE \
  --limits-file $LIMITS --key-file $KEY --pool-whitelist $OUT.pools.json \
  --queue-policy newest --fast-read-secrets-file ~/rh/secrets/shadow.env --fast-read-max-rps 8
```

### 2.2 `--live-fast-path`（真实发送路径提速；默认关）

> **live-fast-path 由用户于 10/2 明确批准**（用户在 10/2 明确批准：真实发送路径上可以去掉两个仅用于诊断的步骤——"在信号块 N 上做 eth_call 模拟"和"在 N 上做 eth_estimateGas"；最终闸门、风控（Governor）、四把钥匙、submitter 的全部护栏必须保留）。

背景：canary 在 RH 主网真实发出的第 1 笔回滚（`INSUFFICIENT_QUOTE_FOR_REPAY`），账与链上一致，但 detect→observe 236 ms、observe→sign 1219 ms；每单约 11 次读，在 8 RPS 限速下排队 8 次，闸门通过时链上已是 N+10，交易在 N+15 落块，到 N+14 时机会已经不在。

**只对 `--mode refuse` / `--mode live` 生效；`simulate` / `dry_sign` 里该参数被接受但完全忽略**（行为与不带参数逐字节一致，`fast_path.enabled=false`）。**不带该参数时整个 runner 与提交 f6acf31 逐字节一致**（`test_live_fast_path.py` 用 f6acf31 的黄金文件逐字节比对 RPC 调用序列、journal、sim 记录、签名文件、Governor 状态、summary）。

行为：
1. 跳过 N 上的 `eth_call` 与 `eth_estimateGas`（也跳过 `--also-latest` 的参考调用与发送前的两次额外 head 读取）。签名计划直接按 `max(N, 见过的最大 head)` 构建（`maxBlockNumber = 该值 + slack_blocks`）。
2. 然后**只做一次**最终闸门 `eth_call`，**钉在"见过的最大 head"（hex 块号，不是 `latest`、也不是 N）**。闸门仍是"发还是不发"的**唯一**决策，语义不变：必须是 `OK_PROFIT`，否则 `skipped_dead_at_latest`（不预占、不签名、不发送、submitter 都不会被调用）；块不可用（`header not found` / `unknown block`，重试一次仍失败）→ `skipped_gate_head_unavailable`，fail-closed。
3. `gas_limit` 用**固定值** `ceil(gas_limit_est × --gas-limit-multiplier)`（不估算）。**Governor（`max_gas_wei_per_trade` / `max_gas_wei_per_day` / 余额下限）、账本里的在途最坏亏损、signer 的 `max_gas_limit` 硬上限、submitter 的花费上限全部按这个固定值检查**（比普通路径更严：普通路径里 Governor 只看计划估算值 `gas_limit_est`）。超过 signer 硬上限 → `sign_refused`，释放预占，不发送。
4. `eth_gasPrice` 每 2 秒最多读一次（缓存）；`eth_blockNumber` **只在"见过的最大 head 仍低于 N"（或还没见过任何 head）时**才读/轮询（`--max-head-wait-ms` 的等待与过期丢弃规则不变）。
5. 发送前保持不变的部分：submitter 自己的 head 读取与 nonce 读取（nonce 不一致 → halt）、charge 之前的"余量复查"（`--min-block-margin` / `--min-deadline-margin-s`，见 §2.1；闸门返回后 runner 自己再对"最大 head"查一次，不额外读 head）、Governor、四把钥匙、kill file、`--max-orders`、替换保护、live 模式每单一次 `eth_getBalance`（Governor 余额下限用）。
6. 每单发送前的读调用：refuse 3–5 次、live 4–6 次（head 仅在低于 N 时读、gasPrice 2 s 内缓存；最少的情形 = 闸门 1 + submitter 的 head 与 nonce 2，live 再加 1 次余额）。`runner_summary.json` 的 `fast_path`：`orders` / `gate_ok` / `submitted`、`reads_per_order`（分布 + `reads_per_order_histogram`）、`observe_to_sign_ms`（分布）、`gas_limit_fixed`。回执轮询不计入"发送前读调用"。
7. 带 `--fast-read-*` 时限速器改为**令牌桶**（容量 6，按 `--fast-read-max-rps` 持续补充，初始满）：一单的头几次读不排队；持续速率仍是 `--fast-read-max-rps`。

**window 阶段推荐参数**（在 §5 的命令上加；canary 之后、同一个 `--state-dir`）：

```bash
  ... --stage window --max-orders 20 --queue-policy newest \
  --fast-read-secrets-file ~/rh/secrets/shadow.env \
  --live-fast-path --fast-read-max-rps 15
```

`--fast-read-max-rps 15`：Chainstack 账号约 25 RPS 与 S5 共用（S5 自限 22），15 是在突发容量 6 的前提下的建议值，请先在 refuse 模式用真实端点核对 `fast_read.http_429` 为 0 再上 live。`--max-rpc-calls`：fast path 每单预留 6（live）+ 20（回执）次读，原 §1 的估算可相应下调，但不必下调。

### 2.3 engine（进程内执行器，R20/engine-v0.1：复用 LiveRunner）

> **用户已批准（2026-10-02，主脑 0927-3）以下护栏改动，且只有这两项**（仅 engine 使用，live_runner 默认全关、行为不变）：
> ① 余额本地缓存：后台每 10s 刷新（**走公共免费 RPC `--read-rpc-url`，不走付费 fast 端点**；独立传输实例，不与执行器共用连接），每笔回执结算后同步刷新一次；**硬上限 `--balance-refresh-max-per-hour`（默认 720，任意滚动 1 小时内的读取次数，含失败的；超限就不再读，缓存自然超龄）**；缓存年龄 > 30s 或从未读成功 = 余额未知，按 Governor 现有 fail-closed 路径处理（`EOA_BALANCE_UNKNOWN`：下限检查为假并触发 stop，计数 `skipped_balance_stale`；engine 随后整进程以退出码 4 退出，见下）；EOA 下限检查保留。
> ② nonce 本地维护：每单不再 RPC 读 pending nonce；每笔回执结算后用 `eth_getTransactionCount(latest)`（走执行器的传输，即 fast 端点）与本地 nonce 核对：链上**大于**本地值（有外部交易）立即 halt；**小于**（负载均衡节点落后）或读失败 / 限速：每 300ms 重读一次，最多 3 秒，期间一旦相等就通过，窗口用完仍小于 / 仍失败则 halt。halt 写入 submitter 状态文件，重启也不会自动解除，之后不再发送任何交易。
> 最终闸门（fast-path 的一次 `eth_call`，钉在已见最大 head，必须 `OK_PROFIT`）保留。除此之外 LiveRunner 的全部护栏原样生效：Governor、四把钥匙、首跑标记 / stage / canary 先行、窗口余量与预充值前复核、eth_usd 漂移、`--max-orders`、`--max-spend-wei`（默认 1e15）、`--max-rpc-calls`、kill file。
> 另一项与护栏无关的换源：`head_provider` = shadow 管线的 feed head（真实 L2 块号）代替 head RPC；provider 无答案或低于所需区块时回落 RPC。

- **架构**：`python -m tools.live.engine` = shadow runner 的参数 + `live_runner.add_live_runner_args`（同一份参数定义，不复制；无 `--orders-file` / `--session-dir`）。shadow 管线出单后，`on_order` 在事件循环线程上只做三件事（用 shadow writer 同一个 `ShadowOrder.to_json_line` 序列化 → 附 `_engine_timing` → 放进 1 槽邮箱，新单覆盖旧单，计 `superseded`）；唯一的执行器线程取单后调用 `LiveRunner.process_order()`（同步等回执 ≤ `--receipt-timeout-s`），因此最多 1 笔在途。`--live-fast-path` 由 engine 强制开启（`engine_summary.json` 的 `fast_path.requested/enabled` 与 `engine.live_fast_path` 记录）。
- **启动顺序**：先 `runner.startup()`（含余额缓存首读），失败就打印原因并以退出码 3 退出，**不启动 shadow 会话**；成功后才 `run_session`。
- **runner 自己停机 = 整个进程退出**：`--max-orders` 用完 / Governor stop（含余额超龄）/ nonce halt / 内部错误 / kill file / `--max-runtime-s` 等任何原因使 runner 停止时，执行器退出并向本进程**主线程**发一次 SIGTERM（仅在 shadow 会话运行且其信号处理器已安装时；与操作员发 SIGTERM 同一条路径：`on_shutdown_begin` → shadow 优雅停机 → 进程退出）。退出码 = runner 的退出码：Governor 触发的停机一律 **4**（live_runner 对此场景退出 0，没有对应的非零场景，所以用 4）；nonce halt / 内部错误 / 在途异常 = 4；`--max-orders` 用完、kill file、`--max-runtime-s` = 0（与 live_runner 一致）。stderr 有 `[engine] executor stopped: ...`。不要在此期间再手动发 SIGTERM（第二个信号会让 shadow 非优雅强退）。
- **参数差异（相对 v0）**：`--engine-max-order-age-ms` → `--max-order-age-ms`；`--engine-gas-limit` 取消（fast-path 的固定 gas limit = ceil(`gas_limit_est` × `--gas-limit-multiplier`)）；`--conditional-ttl-s` 为 live_runner 的 (0, 60]；`--eth-usd` 必填（不再回退 `--eth-price-usd`）；`--out-dir` 缺省 = `--out` 所在目录；`--mode` 只接受 `refuse` / `live`（engine 强制的余额缓存 / 本地 nonce 在 simulate / dry_sign 下直接 ConfigError）。
- **feed head 可信度校验**：provider 的值只在不超过「最近一次 RPC 确认的 head + 100 块 + 10 块/秒 × 距该锚点的秒数」时采用；锚点超过 30s（或从未有过）就先用一次 head RPC 重新锚定（所以稳态约每 30s 多一次 `eth_blockNumber`，首单多一次）；超界值不进 highest-head-seen、改问 RPC，计入 `engine_options.head_provider.rejected_implausible`（该数持续增长 = feed 偏移配置有问题，先查 shadow 的 `feed_offset_check.jsonl`）。feed head 领先 RPC 节点时最终闸门钉的块可能节点还没有：先重试一次（`header_not_found_retries`），仍无则 `skipped_gate_head_unavailable`（fail closed）——refuse 阶段务必看这两个计数。
- **停机等待**：`max(35s, --receipt-timeout-s + 5s)`，之后通知 runner 停止再等 5s。
- **启动前检查**：`--registry-file` / `--liquidity-state-file` / `--secrets-file` 必须存在，否则在构造 runner 之前就以退出码 2 退出（live `--first-run` 在构造时就写首跑标记，不要让一个起不来的 shadow 会话烧掉它）。
- shadow 自带的 `--governor-*` 是**另一个独立的 Governor 实例**（只给 shadow 订单打标），不要让它的状态路径与 LiveRunner 的 `--state-dir` / `--kill-file` 指向同一处。
- **flock 独占互斥**：执行器与 live_runner 共用状态目录的 `submitter_state.json.lock` 独占文件锁。同一 state 目录绝对禁止两个实例并发运行，彻底杜绝双跑与 nonce 冲突。
- **后台余额轮询的读量**：约 6 次 / 分钟 + 每笔回执 1 次，走公共免费 RPC 的独立传输实例，**不计入 `--max-rpc-calls`**，由 `--balance-refresh-max-per-hour`（默认 720：轮询占 360，给回执刷新留 360）硬限；次数在 `engine_options.balance_cache`（`refresh_ok / refresh_failed / refresh_capped / attempts_last_hour / max_per_hour`）。`refresh_capped` 一旦增长，缓存会在 30s 后超龄、Governor fail-closed 停机。

**演练模式（`--mode refuse`，整套流程含干签，在 `_send_raw` 被拒，不发交易、不花钱）：**

```bash
python3 -m tools.live.engine \
  --out $OUT/shadow_orders.jsonl \
  --registry-file config/registry.json \
  --liquidity-state-file config/liquidity_state.json \
  --max-runtime-seconds 3600 \
  --cu-budget 1000000 \
  --eth-price-usd 2500.0 --eth-usd 2500.0 \
  --mode refuse \
  --stage window \
  --state-dir $STATE \
  --tax-cache $TAX_CACHE \
  --limits-file $LIMITS \
  --key-file $KEY \
  --pool-whitelist $OUT.pools.json \
  --kill-file $KILL \
  --fast-read-secrets-file ~/rh/secrets/shadow.env \
  --max-order-age-ms 400
```

**实盘模式（`--mode live`，仅用户本人执行；首跑 / stage / 首跑标记规则与 §4、§5 完全相同）：**

```bash
LIVE_TRADING=1 RH_LIVE_ARMED=1 python3 -m tools.live.engine \
  --out $OUT/shadow_orders.jsonl \
  --registry-file config/registry.json \
  --liquidity-state-file config/liquidity_state.json \
  --max-runtime-seconds 3600 \
  --cu-budget 1000000 \
  --eth-price-usd 2500.0 --eth-usd 2500.0 \
  --mode live \
  --stage canary --first-run \
  --max-orders 1 \
  --state-dir $STATE \
  --tax-cache $TAX_CACHE \
  --limits-file ~/rh/secrets/live_limits.approved.toml \
  --executor-address 0x... \
  --key-file $KEY \
  --pool-whitelist $OUT.pools.json \
  --kill-file $KILL \
  --fast-read-secrets-file ~/rh/secrets/shadow.env \
  --governor-live-trading-config-flag \
  --i-understand-this-sends-real-transactions \
  --conditional-ttl-s 5 \
  --max-order-age-ms 400
```

**建议参数（用户裁决 2026-10-03）**：live 使用 `--conditional-ttl-s 5`。理由：`timestampMax` 在 `submit()` 之前算出，submitter 充值步骤内部若停顿 ≥ ttl，`_send_raw` 会在充值后拒发并 halt（review witness m4，fail-closed 但需人工；该行为在共享路径上，已知并接受），ttl 取 5 s 给 fsync 抖动留出余量；最终闸门之后的剩余窗口仍由 `--min-deadline-margin-s` 复核。
- **影子落块预测校准推荐值**：推荐指定 `--submit-latency-ms 65`（默认 12.0 不变）。理由：延迟预算分析显示干净单从 planned 到真实 send 开始晚 50~62 ms（中位 ~75 ms vs 假设的 ~12 ms），默认 12.0 ms 导致影子的 WIN/LOSE 预测系统性过度乐观；设置 `--submit-latency-ms 65` 可校准影子落块预测，不影响任何实盘交易决策。
- **逐单延迟埋点开关**：`--latency-trace {off,on}`（默认 off）。需要详细排查延迟瓶颈时传 `--latency-trace on`，逐单写出 `latency_trace.jsonl`；所有包装器与写盘路径中的埋点异常均已捕获并记录计数，不影响交易路径与发单。注意：live window 开 `--latency-trace on` 需 urllib3>=2（Ohio venv 为 urllib3 2.8.0，已核实；若在 urllib3<2 环境下运行，new_connection 字段因缺失底层连接活性探测属性而不可信）。
- **GIL 调度间隔开关**：`--gil-switch-interval-s`（默认 None 不调用，有效范围 0.0001 ≤ v ≤ 0.005 秒，推荐值 `0.0005`）。预期可缩短执行器出队交接延迟（具体效果待实测）。

**指标说明（`engine_summary.json`）= runner_summary（平铺，与 §9 同一份）+ `engine` + `engine_options`：**
- `orders_seen / orders_processed / would_send / sent / settled / rejections.*`、`rejections.skipped_balance_stale`、`window_margin`、`latency_ms.observe_to_sign / detect_to_sign`、`fast_path`、`rpc`、`unresolved_orders`：LiveRunner 原有含义。
- `engine.mailbox`：`received` / `superseded`（被更新订单顶替）/ `dispatched` / `dropped_not_accepting`。
- `engine.timing_ms`：`log_arrival_to_order_built`、`order_built_to_dequeued`（邮箱等待）、`dequeued_to_send_raw`（`t_send_raw` 由 LiveSubmitter 在调用 `_send_raw` 前最后一刻打点；refuse 模式同样有）、`log_arrival_to_send_raw` 的 p50 / p90 / p99 / max / n。n = 0 或 n < 20 标 `DEGENERATE`，p99 需 n ≥ 100，出现负值标 `SUSPECT_NEGATIVE`。
- `engine.executor`：`alive` / `crash` / `session_stop_requests`。
- `engine_options`：`head_provider.used / fallbacks_to_rpc / rejected_implausible`，`balance_cache`（读次数、失败次数、被硬上限挡掉的次数、年龄、`skipped_balance_stale`），`nonce_local.checks_ok / halts / retries / local_nonce`。

**紧急停止方法：**
1. **Kill File**：`touch $KILL`。每单（`process_order`）、执行器空闲心跳（0.2s）、提交器签名前 / 发送前 / 广播前均检查，一旦发现立即停止接单。
2. **SIGTERM / SIGINT (Ctrl+C)**：由 shadow 的信号处理器调用 `on_shutdown_begin`：立刻停止接单，若执行器正在 `process_order`（含等回执）就等它自然返回（最长 35s，之后通知 runner 停止再等 5s），然后 `runner.finish()` 写 `runner_summary.json` / `engine_summary.json`。不会调用 `LiveSubmitter.install_signal_handlers`。第二次信号由 shadow 强制退出。
3. **合约暂停**：如需链上硬刹车，按 §6 执行 `set-paused`。


## 3. 部署（B3）——**先 dry-run，再由用户自己 `--send`**

只能部署 `contracts/build/` 里钉住的 creation 字节码（hash 全部从 `BUILD_INFO.json` 读，先验文件 sha256 再验字节码 sha256；改了字节码不重建就会被拒）。

**① dry-run（任何人都可以跑，不发送、不签名）：**
```bash
python3 -m tools.live.deploy_executor --key-file $KEY --out-dir $OUT/deploy
```
会打印：`from`、`nonce`、`gas_estimate`、`gas_limit`（**部署工具**自己的乘数：估计×1.2，超过 5,000,000 直接拒绝，不截断；这只管一次性的部署交易，和 runner 的套利发送乘数是两回事，见 §2 的说明）、`worst_case_fee_wei`、**`predicted_contract_address`**。核对：chainId=4663、`from` 是预期的 owner、余额够最坏费用、`creation_sha256` 与交接里的一致。

**② 真发（只有用户本人执行）：**
```bash
RH_LIVE_ARMED=1 python3 -m tools.live.deploy_executor --key-file $KEY --out-dir $OUT/deploy \
  --send --i-understand-this-sends-real-transactions --kill-file $KILL \
  --expect-creation-sha256 <dry-run 里打印的 creation_sha256，且必须等于 BUILD_INFO.json>
```
三把钥匙缺一个都发不出去；`--send` 还**必须**带 `--expect-creation-sha256`（你声明要部署的字节码 hash，和 BUILD_INFO 不一致就拒绝），并且检查 kill file（fail-closed）。真正的发送由 CLI 自己构造连序列器的传输（只允许白名单主机），没有任何传输时在**签名和写记录之前**就拒绝。同一个 `--out-dir` 同一时刻只允许一个部署/管理进程（flock）。**部署只在一个固定的 `--out-dir` 里做一次**（例如 `$HOME/rh/deploy_once`）：`deploy_record.json` 在这个目录里才能阻止重复 `--send`，换一个 out-dir 就等于绕开了这道保险——要重新部署，先人工核对链上，再把旧记录挪走，不要换目录。发完会等回执并自动核对：`status==1`、合约地址 == 预测地址、`eth_getCode` 的 sha256 == 钉住的 runtime hash、`owner()==部署者`、`paused()==false`；结果写进 `$OUT/deploy/deploy_record.json`（含地址、tx hash、块号、gasUsed、实际费用、核对结果）。`verified: true` 才能用；否则**不要用这个合约**，把 record 发给主脑。
同一个 `--out-dir` 里已有 `deploy_record.json` 时第二次 `--send` 会被拒（防止重复部署；这份记录用独占创建，检查和创建是同一个原子步骤）；只有**发送失败且结果不确定**（`send_uncertain`）才会留下它——如果是在广播函数里被拒（钥匙/kill file，确定没发出去），记录会被撤销，改写成 `deploy_not_sent.json`，可以直接重试。要强行重来，人工确认链上状态后自己把 record 挪走。

部署后把地址记下来（`deploy_record.json` 里的 `contract_address`，已是 EIP-55 大小写校验格式），后面都用 `--executor-address`。再跑一遍 R2（这次不用 override，直接打真实合约）：
```bash
export EXECUTOR=0x...   # deploy_record.json 的 contract_address
python3 -m tools.live.live_runner --mode simulate --executor-address $EXECUTOR --owner-address <owner 地址> \
  --orders-file $S5_DIR/shadow_orders.jsonl --out-dir $OUT/r2b --tax-cache $TAX_CACHE --limits-file $LIMITS --stage window --max-rpc-calls 300
```
此时启动自检会真的核对：`eth_getCode` hash、`owner()`、`paused()`。

### 3.1 ArbExecutorV2 部署（带池状态守卫）

ArbExecutorV2 引入链上状态守卫（PoolGuard），支持在执行前核对池储备和价格，并在偏离时触发 `ArbSkipped` 避免巨额回滚。部署时需带 `--executor-version v2`：

> **⚠️ 强约束：V1 和 V2 必须用不同的 deploy out-dir！**
> 部署工具通过 `--out-dir` 内的 `deploy_record.json` 保证单次部署与幂等锁定。**严禁 V1 和 V2 共用同一个 deploy out-dir**（例如 V1 用 `$HOME/rh/deploy_v1`，V2 必须用 `$HOME/rh/deploy_v2`），换目录或混用会导致版本记录覆盖与部署防重锁失效。

**① V2 dry-run（任何人可跑）：**
```bash
python3 -m tools.live.deploy_executor --key-file $KEY --out-dir $OUT/deploy_v2 --executor-version v2
```
核对：`creation_sha256` 必须为 `bd08c6e67ba33938cfa981f3c8a76e1196976ad09e117a7b4f6a6f5fb3d69246`（与 `BUILD_INFO_V2.json` 一致）。

**② V2 真发（用户本人执行）：**
```bash
RH_LIVE_ARMED=1 python3 -m tools.live.deploy_executor --key-file $KEY --out-dir $OUT/deploy_v2 \
  --send --i-understand-this-sends-real-transactions --kill-file $KILL \
  --executor-version v2 \
  --expect-creation-sha256 bd08c6e67ba33938cfa981f3c8a76e1196976ad09e117a7b4f6a6f5fb3d69246
```
验证链上字节码：runtime hash 必须为 `9675976418b9fe141587523699b925b22c4e9eece66894a507439cbf0853b396`，`deploy_record.json` 中 `verified: true` 且 `executor_version: "v2"`。

### 3.2 ArbExecutorV2 运行与管理

**① 运行 live_runner 时指定 V2：**
在 runner 的各模式（`simulate` / `dry_sign` / `refuse` / `live`）中增加 `--executor-version v2`：
```bash
python3 -m tools.live.live_runner --mode live --executor-version v2 \
  --executor-address $EXECUTOR_V2 --owner-address <owner 地址> ...
```
- **签名器强要求**：V2 下签 guarded calldata 时强制要求传入 `sim_calldata`，且必须覆盖 plan 中的所有腿池（V2 两项 reserve，V3/V4 一项 sqrtPrice）；
- **结算与跳过**：链上若触发 `ArbSkipped`，账本记为 `skipped_onchain`，损益记为 `-gas_usd`；默认 `skip_counts_as_failure = true` 会使连续失败计数器递增。
- **V2 守卫替代闸门开关（`--v2-guard-replaces-gate`，默认 off）**：
  - 打开（`on`）时，live 模式跳过发送前的闸门 `eth_call`，直接依赖生产的独立守卫在链上拦截滑点；refuse 模式下同步演练闸门与守卫测量并输出 2×2 影子对照表。
  - **守卫校验失败语义（主脑裁决）**：在 `--v2-guard-replaces-gate on` 时，若守卫校验失败（`_validate_v2_guarded_calldata` 返回 False），系统采取最保守策略：**直接拒单（`rejected_plan: v2_guard_check_failed`），不跑闸门，也不发送**（比走闸门更保守，防止宽松守卫导致非预期发出）。拒单原因按 9 个规范类别分类计数（`v2_guard_check_failed_by_reason.{selector,count,lo_ne_hi,leg_coverage,extra_guard,v4_target,plan_mismatch,decode_error,band_too_wide}`）并写入 journal 与 `runner_summary.json`。若守卫区间宽度超出允许界限，归为 `band_too_wide`。
  - **影子闸门异常（`v2_shadow_gate_error` / `GATE_ERROR`）**：在 refuse 测量模式下，若闸门调用因基础设施异常（网络超时、限流等非 RPC 业务错误标为 `GATE_ERROR`，RPC 错误标为 `RPC_ERROR`）失败，记录计入独立的 `v2_shadow_gate_error`（并在 `runner_summary.json` 中导出），不计入 2×2 影子对照表四格，防止基础设施抖动污染对照表。
  - **运营监控**：上线监控须盯 `v2_guard_check_failed` 与 `v2_guard_check_failed_by_reason`：若持续增长说明系统性误拒。

- **V2 区间守卫（Profit Band Guard，默认 exact）**：
  - **启用步骤（必须由用户本人执行）**：
    启用区间守卫必须同时指定 `--v2-guard-band profit_band` 和 `--v2-guard-replaces-gate on`（缺少后者配置校验会报错退出）：
    ```bash
    python3 -m tools.live.live_runner --mode live --executor-version v2 \
      --executor-address $EXECUTOR_V2 --owner-address <owner 地址> \
      --v2-guard-band profit_band --v2-guard-replaces-gate on \
      --v2-guard-adverse-frac 0.5 --v2-guard-favorable-bps 500.0 \
      --v2-guard-band-max-excess-bps 1000.0 ...
    ```
  - **大 excess 与异常回退**：
    当单子的 `excess_bps` 超过 `--v2-guard-band-max-excess-bps`（默认 1000，硬校验 0 < v <= 2000），或防御性上限 $a > 0.10$ 时，该单自动安全降级为精确守卫（lo == hi == observed），并在 summary 中独立计数 `v2_guard_band_fallback_large_excess`；若 `excess_bps` 无效/非正，则降级计数 `v2_guard_band_fallback_exact`。两者均按订单 ID 去重累计。

**② 管理工具指定 V2：**
`tools.live.executor_admin` 进行紧急暂停或资金提取时必须带 `--executor-version v2`，比对 V2 runtime hash：
```bash
python3 -m tools.live.executor_admin --executor-address $EXECUTOR_V2 --key-file $KEY --out-dir $OUT/admin --executor-version v2 set-paused --value true
```

## 4. canary：只发 1 笔（用户本人执行）

前提：R2/R3/R6 都验收过；§3 部署已 `verified`；限额文件是用户批准的副本（见下面的"approved 限额文件的强校验"）；owner EOA 已入金（仅 gas）；`$KILL` 路径可达（先 `touch $KILL; rm $KILL` 试一下）。

```bash
export LIVE_TRADING=1 RH_LIVE_ARMED=1
python3 -m tools.live.live_runner --mode live \
  --orders-file $S5_DIR/shadow_orders.jsonl --out-dir $OUT/canary \
  --tax-cache $TAX_CACHE --limits-file $LIMITS --stage canary \
  --executor-address $EXECUTOR --key-file $KEY --pool-whitelist <人工审过的池白名单.json> \
  --max-orders 1 --max-rpc-calls 200 --kill-file $KILL --state-dir $STATE --first-run \
  --governor-live-trading-config-flag --i-understand-this-sends-real-transactions
```
**状态目录规则（`--state-dir`，live 必填）：**
- `$KILL` 与 `$STATE` 必须是**绝对路径**（`$KILL` 的父目录要已存在，不能写 `~`）。runner 不注入时钟和环境，用真实时钟与 `os.environ`。
- `$STATE` 里放：`governor/governor_state.json`（日 gas、日亏损、连续失败、**总单数**）、`ledger/`（账本）、`submitter_state.json`（重放保护 `seen_order_ids` / 在途记录 / 绑定的 EOA+链+executor，一个文件同一时刻只允许一个进程持有）、`runner_state.json`（当前 stage 和历史）。`--out-dir` 只放报告，**每次运行都可以新建**，不会重置任何计数。
- `--first-run` **只在第一次**（`$STATE` 还不存在或为空）用，而且第一次必须是 `--stage canary`。首次成功创建状态后，runner 会在 **state-dir 之外**写一个标记文件 `~/rh/secrets/live_first_run_<signer>_<executor>.json`（`--first-run-marker-dir` 可改目录；内容：时间、state-dir、limits_sha256）。**同一 signer+executor 之后再用 `--first-run` 一律拒绝**——删掉或换掉 state-dir 也不能重开"第一次"（那等于清零所有计数）。之后**不要**再带它：状态文件缺任何一个（被删了、被换了）runner 都会拒绝启动，**不会悄悄新建**（新建等于把单数、日亏损、重放保护全部清零）。反过来，`$STATE` 非空时带 `--first-run` 也会被拒。
- stage 只能前进：**canary 的 1 单发出并结清之后才允许 `--stage window`**（启动校验：提交器 `n_sent` ≥ canary 的 `max_orders_total` 且没有在途单），不允许从 window 回到 canary。窗口的 20 单与 canary 的 1 单**合并累计**（Governor 总单数不重置）。
- 启动校验还包括：提交器 `n_sent` 不得大于 Governor 的总单数（否则 Governor 状态被还原过/改过，预算不可信）；`--receipt-timeout-s` 必须小于限额文件的 `reservation_ttl_seconds`；`--max-spend-wei`（默认 1e15）不得大于启动时 EOA 余额；本机时钟与链上最新块时间戳的偏差：**本机比链上慢超过 1.0 s 拒绝**（deadline 在链上会提前到期），本机比链上快上限放宽到 5.0 s（`--max-clock-behind-s` / `--max-clock-ahead-s`，写进 `runner_summary.plan_params`）。

**approved 限额文件的强校验**（`approved_by_user = true` 的文件才会被 live 接受，且必须同时满足）：`stop_loss_baseline_usd > 0`（填实测资金量）、`min_eoa_balance_wei > 0`、所有 USD 限额有限且 > 0、`total_stop_loss_usd ≤ stop_loss_baseline_usd`。`runner_summary.json` 记录所用限额文件的 `limits_sha256`，对账时核对它就是用户批准的那份。

四把钥匙：`--mode live`、`RH_LIVE_ARMED=1`、`--i-understand-this-sends-real-transactions`、Governor 的 `LIVE_TRADING=1` + `--governor-live-trading-config-flag`。缺一把，启动自检就失败（退出码 3），什么都不会发。
- 发完 1 笔后 runner 自己退出（`stop_reason: max_orders_reached`）。限额文件的 `[stages.canary]` 同样把 Governor 总单数限制成 1。
- 每笔发送前先记账再发（charge-then-send），发完立刻写进账本 `$STATE/ledger/`，然后等回执（最多 `--receipt-timeout-s` 秒，默认 30）。在途单的最坏亏损按**实际签名的 gas_limit** 计。
- 发送前的顺序：重读 head（须 ≥ N）→ 按签名时刻重建计划 → 在 `latest` 上对最终 calldata 做闸门 `eth_call`（`skipped_dead_at_latest`）→ 窗口余量检查（`skipped_window_margin`）→ 记账 → 发送。
- canary 的成败标准是**每一步对账一致**（见 §8），不是赚没赚钱。

## 5. 受限窗口：最多 20 笔（用户本人执行）

canary 对账通过后，**用同一个 `--state-dir`**，不带 `--first-run`，`--out-dir` 可以新建：
```bash
python3 -m tools.live.live_runner --mode live --orders-file $S5_DIR/shadow_orders.jsonl --out-dir $OUT/window \
  --tax-cache $TAX_CACHE --limits-file $LIMITS --stage window --executor-address $EXECUTOR --key-file $KEY \
  --pool-whitelist <人工审过的池白名单.json> --max-orders 20 --max-rpc-calls 900 --kill-file $KILL --state-dir $STATE \
  --governor-live-trading-config-flag --i-understand-this-sends-real-transactions
```
（`--max-rpc-calls 900`：每单预留 31 次 × 20 单 = 620，再加启动自检和余量，见 §1。）
- 同一时刻最多 1 笔在途；上一笔回执没回来就停（`in_flight_unresolved`，退出码 4）。
- 随时可以 `kill -TERM <pid>`：runner 落盘后退出，在途单在账本里是 `submitted`（未决），摘要 `unresolved_orders` 里能看到。
- **未决的在途单怎么处理（启动时自动 reconcile）**：下次启动会先对账，再让 Governor 做 TTL 过期（顺序不能反，否则回执还没查就被当成"过期未知"按最坏情况记账）。能自动恢复的会自动恢复：① 账本里有 tx hash 的单，查回执，查到就入账；② 提交器 `submitter_state.json` 里的 `in_flight`（例如广播后、绑定账本前进程挂了），把它的 tx hash 绑进账本、查回执，查到就入账并释放提交器的在途槽位和 `in_flight_unresolved_at_start` 这个 halt；③ 账本里只预留、没有 tx hash、提交器也没记过的单（挂在预留和提交之间），确定链上什么都没有，自动释放预留。
  **查不到回执的**（交易可能还在 mempool、被丢了、或节点没返回）：启动自检 `no_unresolved_in_flight` 失败（退出码 3），**程序不会猜**。人工步骤：① 用 `tx_hash`（摘要 `unresolved_orders` 或 `$STATE/submitter_state.json` 的 `in_flight.tx_hash`）在区块浏览器查这笔交易；② 查到已上链 → 等节点能返回回执后重启，runner 会自动入账；③ 确认没上链且 nonce 没被占用（`eth_getTransactionCount(owner,"pending") == "latest"`）→ 这笔单没有成本，把 `$STATE` 整个目录备份后，请主脑给出针对 `submitter_state.json` / `ledger` / `governor_state.json` 的修复步骤，**不要自己删状态文件**（缺文件会被拒绝启动，且会清零计数）；④ 任何情况都不要换新的 `--state-dir` 绕过。

### 首次运行中途失败 / 状态丢失（first run failed / state lost：人工清理步骤，标记文件永不自动删除）

`--first-run` 在创建状态的过程中失败（报错后 `$STATE` 里只有一部分文件）时，**标记文件还没写**（它在状态全部创建成功之后才写），所以：
1. 确认没有发出过任何交易：`$STATE/submitter_state.json` 里 `n_sent` 为 0 或文件不存在，链上 `eth_getTransactionCount(owner,"latest")` 没变。
2. 把残缺的 `$STATE` 整个目录**改名备份**（`mv $STATE $STATE.failed.$(date -u +%s)`，不要删），再用 `--first-run` 重来；runner 在 `$STATE` 非空时的报错会指到这里。
3. 如果标记文件已经存在（说明首次运行曾成功）但 `$STATE` 丢了：这不是"第一次"。**不要**手工删标记文件绕过。把备份的状态目录恢复回去；确实没有备份时，交给主脑评估（需要先对账链上历史：已发笔数、日亏损、nonce），由主脑指示后才能人工移走标记文件。

## 6. 紧急停止

1. **立刻停发**（秒级，不动链上）：
   ```bash
   touch $KILL
   ```
   runner、提交器、Governor 共用这个文件；下一笔发送前（签名前、发送前各查一次）都会拒绝，runner 主循环也会退出。
2. **链上刹车**（owner 签名，花一笔 gas）：
   ```bash
   python3 -m tools.live.executor_admin --executor-address $EXECUTOR --key-file $KEY --out-dir $OUT/admin set-paused --value true          # 先 dry-run
   RH_LIVE_ARMED=1 python3 -m tools.live.executor_admin --executor-address $EXECUTOR --key-file $KEY --out-dir $OUT/admin \
     --send --i-understand-this-sends-real-transactions set-paused --value true
   ```
   这个工具**故意不看 kill file**（刹车必须在 kill file 存在时也能用）。恢复：`--value false`。（withdraw 则会看 kill file。）
3. 然后 `kill -TERM` runner（如果还在跑）。

## 6.1 熔断复位（用户执行）

当连续失败达到限额（如 3 次）触发 `max_consecutive_failures` 熔断后，Governor 会拒绝后续一切订单。经人工排查确认安全后，**由用户本人在 Ohio 现场执行复位工具**。

### 前提与操作顺序

1. **先 SIGTERM 停机**：先 SIGTERM 停掉所有 runner/engine，复位期间不要启动任何 runner。
2. **代码目录与分支部署**：命令必须在部署的代码目录下执行。如何部署本分支：在部署机代码目录下执行 `git fetch origin && git checkout r20/governor-admin`（或 `git pull origin r20/governor-admin`）。
3. **复位后重启**：复位后用同一个 `$STATE`、不带 `--first-run` 重启。

### 命令模板

1. **查看 Governor 当前状态及最近 5 条审计记录（只读，不修改任何文件）**：
   ```bash
   python3 -m tools.live.governor_admin show --state-dir $STATE
   ```

2. **复位连败熔断计数**：
   ```bash
   python3 -m tools.live.governor_admin reset-breaker \
     --state-dir $STATE \
     --reason "<你的具体原因，≥8字>" \
     --i-am-the-user-and-approve-reset
   ```
   若自定义了 kill file 路径，可加 `--kill-file <path>`（默认 `~/rh/secrets/LIVE_STOP`）。

### 安全条件（任一不满足立刻拒绝）

工具在执行复位前与复位期间执行强安全校验，任一条件不满足即拒绝并打印明确原因：
1. **排他锁独占**：能以非阻塞方式拿到 `$STATE/submitter_state.json.lock` 的 flock。拿不到说明有 runner 或 engine 正在运行，拒绝。整个复位流程期间持续持有该排他锁。（注：lock 文件在缺失时会被创建，属主 0600，且带 O_NOFOLLOW 保护拒绝软链）。
2. **提交器无在途与异常**：`$STATE/submitter_state.json` 中 `in_flight` 必须为空（`is not None` 即拒），且 `halted` 必须为空。**说明：in_flight/halted 非空导致拒绝时，应先按 §8 对账，再找主脑处理**。
3. **Governor 无未决单**：`$STATE/governor/governor_state.json` 中 `pending_orders` 必须为空。
4. **有效说明**：`--reason` 必须非空且有效长度 ≥ 8 个字符。
5. **显式确认**：必须显式传入 `--i-am-the-user-and-approve-reset` 确认 flag。
6. **状态目录与文件安全**：`--state-dir` 必须是绝对路径、非软链、属主为当前用户、权限 0700，且禁止以 root 身份运行（`os.geteuid() == 0` 拒绝）。状态文件损坏或缺失时拒绝，且绝不静默新建或重置状态文件。
7. **已为 0 无需复位**：若 `consecutive_failures` 已为 0，直接返回"无需复位"（rc=0），不写状态、不写审计。
8. **kill file 提醒**：若检测到 kill file 存在（默认 `~/rh/secrets/LIVE_STOP`），输出提醒信息，但不会阻止复位（因为复位本身不发送交易）。

### 复位只清连败计数（核心原则）

- **只把 `consecutive_failures` 清零**：日亏 `daily_loss_usd`、累计亏损 `cumulative_loss_from_baseline_usd`、已执行总单数 `orders_total`、gas 统计 `daily_gas_wei_used` 等其它所有风控与统计字段**一律原样保留**。
- **先审计后写状态**：先追加审计日志（记录 intent，fsync），成功后再原子写回状态；审计失败时不动状态，并给出明确报错（rc≠0），不抛裸回溯。
- **原子写回**：采用与 Governor 完全相同的临时文件原子替换 + fsync 刷盘方式（`atomic_write_json`）更新 `governor_state.json`。
- **对比输出**：终端打印复位前后的明确数值对比。


## 7. 每日 withdraw（只能提到 owner，用户本人执行）

合约只会把钱付给 `owner`，工具再多一道保险：调用前先读余额、先 `eth_call` 预演同样的 calldata，预演失败/金额超过余额就拒绝，并把"收款人=owner"打印出来。
```bash
# 先 dry-run：看余额、收款人、gas、预演结果
python3 -m tools.live.executor_admin --executor-address $EXECUTOR --key-file $KEY --out-dir $OUT/admin withdraw --token <代币地址|ETH> --amount max
# 真发（带 --kill-file：withdraw 会按 fail-closed 检查它）
RH_LIVE_ARMED=1 python3 -m tools.live.executor_admin --executor-address $EXECUTOR --key-file $KEY --out-dir $OUT/admin \
  --send --i-understand-this-sends-real-transactions --kill-file $KILL withdraw --token <代币地址|ETH> --amount max
```
发完会再读余额，核对"提走的数 == 余额减少的数"，写进 `$OUT/admin/admin_last.json`。每种代币各提一次。

## 8. 对账步骤（每次 canary / 窗口之后，必须做）

1. `$OUT/<run>/runner_summary.json`：`sent`、`settled`（success/revert）、`unresolved_orders` 必须为空（否则先处理未决单）、`stop_reason`、`rpc.used ≤ rpc.max_calls`。
2. 账本：`$STATE/ledger/receipt_ledger.jsonl`——每个 `sent` 订单都应有 `settle` 事件；`order_id ↔ tx_hash ↔ nonce` 一一对应；没有 `UNKNOWN_TX_RECEIPT` / `LATE_RECEIPT` 告警。
3. Governor：`$STATE/governor/governor_state.json` 的 `daily_gas_wei_used` == 所有回执 `gasUsed×effectiveGasPrice` 之和；`pending_orders` 为空；`consecutive_failures` 与手算一致；`governor_audit.jsonl` 有每单的评估记录。
4. 链上余额：owner EOA 余额变化 == 回执 gas 合计（EOA 只付 gas）；`eth_getTransactionCount(owner,"latest")` == 起始 nonce + 已发笔数。
5. 合约：`eth_getCode` hash 仍等于钉住的 runtime hash；`owner()`、`paused()` 与预期一致；合约里的代币余额变化 == 回执里 `ArbExecuted.realizedProfit` 合计。
6. 在途清单为空、`$KILL` 没有残留（除非是有意停的）。
7. 全部一致才算通过；**任何一项对不上就停，把 `$OUT/<run>/` 整个目录交给主脑，不要重启。**

## 9. 退出码、已知限制

| 退出码 | 含义 |
|---|---|
| 0 | 正常结束（`max_orders_reached` / `rpc_budget_exhausted` / `max_runtime_reached` / 信号 / `kill_file_present` / `governor_stop`；看 `stop_reason`） |
| 2 | 命令行/配置错误（缺参数、限额文件未批准、地址大小写校验不过…） |
| 3 | 启动自检失败（kill file、税缓存、chainId、code hash、owner、paused、余额、提交器 halted、未决单、四把钥匙…）；摘要的 `startup_checks` 和 `stop_reason` 会写明哪一项 |
| 4 | 故障停机（提交器 halted、发送后被拒、账本失败、未决单阻塞、内部异常）——**需要人看** |

- 模拟不能给出真实毛利（`realized_profit_raw` 为 null）；真实毛利只能从 live 回执里的 `ArbExecuted` 事件拿。
- state override 只写 slot 0（owner，paused 保持 0）和 slot 1（`_locked`=`_NOT_ENTERED`=1）。已用官方 solc 0.8.26 的 `--storage-layout` 对 F6 版核对，布局存在 `contracts/build/ArbExecutorV1.storage_layout.json`，测试会检查 override 槽位与它一致，且布局文件必须对应当前钉住的 runtime/source hash——合约重编译后必须重新导出这份布局，否则测试失败。
- signer 的 tokenBase 白名单 = WETH/USDG + 启动时税缓存里"**新鲜且 deficit==0**"的代币（没有测到过税的；陈旧、非零税、状态非 OK 的都不进白名单）。它只是第二道网；真正的放行条件仍是计划构造时逐单的"税缓存已知+零税+未过期"。
- **本机时钟与链上时间**：deadline 由本机时钟算、由链上时间判。runner 在启动时读最新块时间戳（`eth_getBlockByNumber`，已加入只读白名单）并做**不对称判定**：本机比链上**慢**超过 `--max-clock-behind-s`（默认 1.0 s）拒绝（本机慢 → 算出的 deadline 在链上更早到期），本机比链上**快**超过 `--max-clock-ahead-s`（默认 5.0 s）拒绝（本机快只会让窗口变长，容忍度更大），否则拒绝启动（退出码 3）。请保证 Ohio 机器在跑 NTP / chrony；运行中时钟漂移不会再被检查，所以长时间运行前后各看一眼 `chronyc tracking`。deadline 余量只有 3 s，时钟偏差直接吃掉余量。
- 提交器（`live_submitter`）的 API 会随 `r20/live-signer` 的安全审查修复变化：runner 只通过 `tools/live/live_submit_adapter.py` 这一个适配层调用它，合并修复后只需改那个文件；见 `tools/live/LIVE_SIGN_API_CHANGES.md`（该文件由 live-signer 分支提供）。
- **发送通道修复与保活（R20-SEND-FIX）**：针对 10/3 06:17Z 实盘连接闲置 8.5 分钟导致 5s 超时误判 `transport_error` 停机（实际上交易已上链）的事故，增加两项保护：
  1. `--send-keepalive {off,on}`（默认 off）：仅作用于发送传输（排序器连接）。开启后，发送前若 Session 距上次成功收到响应超过 `--send-idle-reconnect-s`（默认 20.0s），先新建 Session 再发送；后台守护线程每 `--send-keepalive-interval-s`（默认 15.0s）向排序器发送轻量 `eth_chainId` 心跳，加锁互斥且发送优先；心跳请求设置 1.0s 超时（底层 requests connect/read 各 1.0s，最坏阻塞约 2.0s），避免阻塞发送通道；参数受约束 `--send-idle-reconnect-s >= --send-keepalive-interval-s`；心跳失败不 halt 仅计数并强制下次发送前重建连接；每小时心跳硬上限 `--send-keepalive-max-per-hour`（默认 300 次）。
  2. `--send-uncertain-receipt-check-s`（默认 0 = 关闭，建议设为 10，参数与运行时均受硬上限 120.0s 夹紧）：仅在发送分类为 `transport_error` 时生效。在判定 halt 之前，通过读传输轮询 `eth_getTransactionReceipt`（不超过该秒数，生产传输链上单次读超时根据剩余窗口动态夹紧）。查到回执且 `transactionHash`、`from` 与已签名交易一致时，视为正常发送成功（走 SENT 路径结算、记录 `send_outcome_recovered_from_receipt=true`），避免因超时网络丢包而误停机；若未查到则保持原样 fail-closed halt 保护，绝不重发交易。
  3. **指标与摘要输出**：`run_summary.json` 中的 5 项统计键（`send_keepalive_pings`、`send_keepalive_failures`、`send_reconnects_idle`、`send_uncertain_recovered`、`send_uncertain_unrecovered`）以及 `engine_summary.json` 对应键仅在开启对应功能（`--send-keepalive on` 或 `--send-uncertain-receipt-check-s > 0`）时出现，默认关闭时不写入，确保默认关闭下的输出与基线 100% 严格等价。

## 10. 实际花费结算（--spend-cap-settle-actual）三种 Halt 人工处置流程（I1/I2）

当开启 `--spend-cap-settle-actual on` 运行时，提交器在回执结算环节对资金安全执行三重护栏（全部 fail-closed 永久停机，禁止自动解除）：

### 10.1 真实花费超最坏预期（`actual > worst`，halt 原因：`malformed_receipt`）
- **现象与风险**：回执结算时链上实际消耗 `actual_fee = gasUsed * effectiveGasPrice` 大于签名时的 worst-case（`gas_limit * max_fee_per_gas`）。在标准 Arbitrum Orbit 机制下属于链端或排序器计费异常。提交器日志报警 `receipt actual cost ... exceeds worst ...; halting without negative refund`，保持 worst-case 不进行负数退款，不夹紧，保留 `in_flight`，停止后续所有发单。
- **注意**：此时 `submitter_state.json` 中的 `spent_upper_wei` 暂时低于链上真实消耗（因为仅计入了 worst）。
- **人工处置步骤**：
  1. 查验链上真实交易：通过区块浏览器或备用 RPC 节点核查该笔交易真实 `gasUsed` 与 `effectiveGasPrice`，确认是否确有链端异常超额计费。
  2. 计算超额部分：`excess_wei = actual_fee - worst_wei`。
  3. **清理状态时手工补计超额**：操作员人工编辑 `$STATE/submitter_state.json` 清除状态时，**必须把超额部分手工加回**：
     `spent_upper_wei = spent_upper_wei + excess_wei`
     确保本地累计花费上限永不低于链上真实消耗。
  4. 确认账本已记录该交易后，将 `in_flight` 置为 `null`，`halted` 置为 `null`。
  5. 查明排序器或 RPC 节点异常根因后方可重新启动。

### 10.2 回执数值畸形（非正数 gas 等，halt 原因：`malformed_receipt`）
- **现象**：在 `on` 模式下，回执中 `gasUsed <= 0` 或 `effectiveGasPrice <= 0`，或回执格式损坏、字段非合法 hex、回执 tx hash 与签名不匹配。提交器立即 halt 并拒绝结算，保留 `in_flight`。
- **人工处置步骤**：
  1. 检查 RPC 节点状态，确认是否为当前节点的 RPC 代理缓存或网关返回了畸形 JSON-RPC 结果。
  2. 使用备用 RPC 节点直接调用 `eth_getTransactionReceipt` 查询原始回执。
  3. 若原始回执在链上正常，人工核算真实费用并更新 `spent_upper_wei`，清理 `in_flight` 和 `halted`；若该笔交易在链上并未成功出块或伪造，按未决单据对账流程处理。

### 10.3 负回调 / 状态下溢（`new_spent < 0`，halt 原因：`spend_settle_negative`）
- **现象**：结算计算 `new_spent = spent_upper - diff < 0`。正常运行中 `spent_upper >= worst >= diff`，绝不可能出现负数；发生此情况表明 `$STATE/submitter_state.json` 曾被外部非受控修改，或操作员在有交易在途（in-flight）时人为重置了 `spent_upper_wei`。
- **安全保证**：提交器拒绝执行扣减，内存与磁盘均不修改数值（防止负数），将 halt 明确记录为 `spend_settle_negative`，禁止启动恢复。
- **人工处置步骤**：
  1. **严禁盲目清空 halt 重启**。
  2. 查阅操作审计日志与文件修改时间，查清状态被篡改的原因。
  3. 从链上重新抓取当日/本 session 所有已发送成功的交易收据，重新累加实际 gas 费用总额，将真实准确的累计花费写入 `spent_upper_wei`。
  4. 确认 `in_flight` 交易终态后清理 `in_flight`，将 `halted` 置为 `null` 恢复。

