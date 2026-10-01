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
| **kill file** | 它存在就全部停（runner、提交器、Governor 共用同一个路径） | `~/rh/secrets/LIVE_STOP`，下面用 `$KILL` |
| **池白名单** | signer 允许的池子（0x+40 位 = V2/V3 池；0x+64 位 = V4 池 id） | 见 §1.3 |

```bash
export S5_DIR=...            # S5 会话目录（现场给）
export TAX_CACHE=...         # 当天刷新的税缓存（现场给）
export LIMITS=config/live_limits.conservative.toml     # 演练用；live 换成用户批准的副本
export KEY=~/rh/secrets/owner.key
export KILL=~/rh/secrets/LIVE_STOP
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
5. RPC 预算：**每次调用（含 eth_call / eth_estimateGas）都算 RU**。`--max-rpc-calls` 默认 50，是硬上限；一单大约用 4～7 次，live 一单预留 27 次。演练想多跑就显式加大，并先在 RU 台账登记。
6. 订单新鲜度：`--max-order-age-ms` 默认 **1500**（距 `detected_at_utc`）。**R2 / R6 演练都用这个默认值 1500，不要改。** 理由：合约的 `minProfit` 会兜住陈旧订单（陈旧的单会 revert，只会增加白付 gas 的概率，不会损失本金）；具体阈值等 R6 数据出来再收紧。看 `runner_summary.json` 里的 `freshness_stale` 和 `latency_ms.detect_to_sign` 来决定后续收紧到多少。

## 2. 演练（不花钱、不发交易）——跟随 S5 的订单文件

所有演练都读读端点 `https://rpc.mainnet.chain.robinhood.com`（公共 RPC，**不走 Chainstack**，runner 里没有办法指到别的主机）。
没有 `--executor-address` 时，runner 把 `contracts/build/` 里钉住的 runtime 字节码用 **state override** 塞到一个占位地址，sender 就是 owner，所以**没部署也能演练**。

### R2：模拟（eth_call + estimateGas）

```bash
python3 -m tools.live.live_runner --mode simulate \
  --orders-file $S5_DIR/shadow_orders.jsonl --out-dir $OUT/r2 \
  --tax-cache $TAX_CACHE --limits-file $LIMITS --stage window \
  --max-rpc-calls 300 --max-runtime-s 3600 --kill-file $KILL
```
看 `$OUT/r2/`：
- **状态块对齐（R2 诊断后）**：公共 RPC 的 `latest` 会比 shadow 的信号块 N（`quote_block_number_used`）落后 2–6 块，那时状态里还没有触发价差的那笔 swap（旧版 13/13 `INSUFFICIENT_QUOTE_FOR_REPAY` 的根因）。现在 runner 先等 RPC head ≥ N（每 75 ms 轮询 `eth_blockNumber`，最多 `--max-head-wait-ms`，默认 1500；超时计入 `skipped_head_lag` 跳过），再把 `eth_call` / `eth_estimateGas` **固定在 blockNumber=N** 执行；`--also-latest`（默认开，`--no-also-latest` 关闭）再在 `latest` 上补一次 `eth_call`，用来回答"机会现在还活着吗"。`maxBlockNumber` 的基准是 `max(N, 公共 RPC head)`，加 `slack_blocks`（默认 5）；deadline 余量仍是 2 s。订单比公共 RPC 可执行历史窗口（约 4000–6900 块）更老时 eth_call 会报 `historical state ... is not available`（归 `RPC_ERROR`），离线回放旧订单文件不适用此模式。
- **发送前闸门（refuse / dry_sign / live，simulate 不做）**：签名前先重读一次 head（必须仍 ≥ N，否则按 `skipped_head_lag`），再在 `latest` 上对最终计划做一次 `eth_call`，必须 `OK_PROFIT` 才签名/发送；否则计入 `skipped_dead_at_latest`（机会已经消失，省下必然 revert 的 gas），不签名、不占 `--max-orders` 名额、不留 Governor 预留。`eth_call` 报 RPC 错误同样按失败处理（fail-closed）。`runner_summary.json` 的 `rejections.skipped_dead_at_latest` 和 `latest_gate_classes` 给出统计。等 head 结束后，计划用 `max(N, 最新 head)` 和当前时间**重新构建**（刷新 `maxBlockNumber` 和 deadline）。
- **gas 实测分布与 `gas_limit_est`**：R2 诊断（状态重放）estimateGas 为 384k–535k；用 `61d78f8` 在 Ohio 重跑 R2 的实测 **p50 520k、p90 625k、max 685k**。因此 `gas_limit_est` 默认值定为 **700,000**（代码默认值、limits 加载器的回退值、两份 toml 的 `[plan]` 都是 700000）。它是 minProfit floor 定价所用的 gas 假设：真实 estimateGas 超过它的单会被 `sim_gas_above_plan_assumption` 拒绝。发送用的 `gas_limit` 仍是 estimateGas×1.3，685k×1.3≈890k，远低于 signer 的 3,000,000 硬上限。
- **同一次 R2 重跑的结论**：在报价块 N 上模拟 11/11 `OK_PROFIT`（状态对齐修复有效）；在 `latest` 上只有 1/11 OK，其余 10 个 `REVERT_NO_EDGE`——机会在 N 之后很快就没了，这是延迟竞争问题，所以才有发送前的 `latest` 闸门。
- **已知限制：顺序处理与积压（`queue_backlog`）**：runner 一次只处理一单，而且每单可能要等 head（最多 `--max-head-wait-ms`）。订单一扎堆，后面的单在队里等，轮到时已经超过 `--max-order-age-ms`，被 `freshness_stale` 丢掉。Ohio 重跑 46 单里有 20 单这样被丢，丢弃时的年龄中位数 2.7 s。**本次不改架构**，只加指标：`runner_summary.json` 的 `queue_backlog` —— `backlog_rows`（开始处理某单时，同一批里还排在它后面的行数）、`detect_to_start_ms`（发现→开始处理，每单）、`observe_to_start_ms`（tailer 读到该行→开始处理，即 runner 自己的排队时间）、`dropped_stale` / `dropped_stale_age_ms`（因过期被丢的单数及其年龄分布）。`backlog_rows` 的 p90 大于 0、或 `dropped_stale` 占比高，说明机会损失主要来自排队而不是行情本身；放量之前需要先做并发/抢占式处理（超期的单先丢、新单优先）。
- **gas 乘数**：runner 发送（dry_sign / refuse / live）的 `gas_limit` = `estimateGas × 1.3`（`--gas-limit-multiplier`，默认 1.3，要覆盖 Nitro 的 L1 部分），受 signer 的硬上限（3,000,000）约束。§3 部署工具的 ×1.2 是它自己的乘数，只用于部署交易，与此无关。
- `simulate.jsonl`：每单一行，`class` 是 `OK_PROFIT / REVERT_MIN_PROFIT / REVERT_NO_EDGE（INSUFFICIENT_QUOTE_FOR_REPAY：这一圈连本金都没赚回）/ REVERT_MAX_BLOCK / REVERT_DEADLINE / REVERT_OTHER（带原因）/ RPC_ERROR`，还有 `gas_estimate`、延迟；`quote_block`、`head_at_sim`、`head_first`、`head_lag_blocks`、`wait_ms`，以及 `sim_at_quote_block` / `sim_at_latest` 两个结果（`class` 以 N 处的结果为准）。`realized_profit_raw` 恒为 null（eth_call 看不到事件，不猜）；`OK_PROFIT` 的意思是"链上利润下限 minProfit 过了"。
- `runner_summary.json`：本该发的单数 `would_send`、各类拒绝（plan / governor / 新鲜度 / 模拟）、模拟结果分布、gas 估计分布、延迟 p50/p90、RPC 用量、启动自检每一项。
- 验收：**没有 `REVERT_OTHER`**；`REVERT_MAX_BLOCK` 为 0；各池型都有 `OK_PROFIT` 或可解释的 `REVERT_MIN_PROFIT`；`runner_summary.json` 的 `head_lag`（N−head 分布、等待时长、`skipped_head_lag`）、`simulation_classes_at_quote_block` / `simulation_classes_at_latest`（两处各自的分类分布）、`plan_params`（slack_blocks / slack_seconds 等）一起看；把 `gas_estimate` 分布拿去核对限额文件里的 `gas_limit_est`（默认 700,000，实测分布见上）。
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
- 验收：`refused_at_send_raw` = 走到最后一步的单数；`sent` 必须是 0；`runner_summary.json` 的 `rpc.by_method` 里**不会**出现任何发送方法。
- 会后可以把 `simulate.jsonl` 里的模拟成功/失败，对照 shadow 的收敛裁决（WIN/LOSE）做 R6 对比。

> 演练模式下 Governor 的 `LIVE_TRADING` 两把开关是关的，所以 runner 用 Governor 的 `would_allow_if_live`（其余所有风控检查都照常生效）。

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
  --send --i-understand-this-sends-real-transactions
```
三把钥匙缺一个都发不出去。发完会等回执并自动核对：`status==1`、合约地址 == 预测地址、`eth_getCode` 的 sha256 == 钉住的 runtime hash、`owner()==部署者`、`paused()==false`；结果写进 `$OUT/deploy/deploy_record.json`（含地址、tx hash、块号、gasUsed、实际费用、核对结果）。`verified: true` 才能用；否则**不要用这个合约**，把 record 发给主脑。
同一个 `--out-dir` 里已有 `deploy_record.json` 时第二次 `--send` 会被拒（防止重复部署）；要重来，人工确认链上状态后自己把 record 挪走。

部署后把地址记下来（`deploy_record.json` 里的 `contract_address`，已是 EIP-55 大小写校验格式），后面都用 `--executor-address`。再跑一遍 R2（这次不用 override，直接打真实合约）：
```bash
export EXECUTOR=0x...   # deploy_record.json 的 contract_address
python3 -m tools.live.live_runner --mode simulate --executor-address $EXECUTOR --owner-address <owner 地址> \
  --orders-file $S5_DIR/shadow_orders.jsonl --out-dir $OUT/r2b --tax-cache $TAX_CACHE --limits-file $LIMITS --stage window --max-rpc-calls 300
```
此时启动自检会真的核对：`eth_getCode` hash、`owner()`、`paused()`。

## 4. canary：只发 1 笔（用户本人执行）

前提：R2/R3/R6 都验收过；§3 部署已 `verified`；限额文件是用户批准的副本；owner EOA 已入金（仅 gas）；`$KILL` 路径可达（先 `touch $KILL; rm $KILL` 试一下）。

```bash
export LIVE_TRADING=1 RH_LIVE_ARMED=1
python3 -m tools.live.live_runner --mode live \
  --orders-file $S5_DIR/shadow_orders.jsonl --out-dir $OUT/canary \
  --tax-cache $TAX_CACHE --limits-file $LIMITS --stage canary \
  --executor-address $EXECUTOR --key-file $KEY --pool-whitelist <人工审过的池白名单.json> \
  --max-orders 1 --max-rpc-calls 200 --kill-file $KILL --state-file $STATE \
  --governor-live-trading-config-flag --i-understand-this-sends-real-transactions
```
live 模式的路径要求：`$KILL` 与 `$STATE` 必须是**绝对路径**（`$KILL` 的父目录要已存在，不能写 `~`）；`--state-file` 是 LiveSubmitter 的状态文件（重放保护 `seen_order_ids` / 在途记录 / 绑定的 EOA+链+executor 都在里面），**live 必填**，整个 canary→窗口期间沿用同一个文件；同一文件同一时刻只允许一个进程持有（状态锁，第二个进程会被拒绝，runner 退出时释放）。live 里 runner 不注入时钟和环境，用真实时钟与 `os.environ`。
四把钥匙：`--mode live`、`RH_LIVE_ARMED=1`、`--i-understand-this-sends-real-transactions`、Governor 的 `LIVE_TRADING=1` + `--governor-live-trading-config-flag`。缺一把，启动自检就失败（退出码 3），什么都不会发。
- 发完 1 笔后 runner 自己退出（`stop_reason: max_orders_reached`）。限额文件的 `[stages.canary]` 同样把 Governor 总单数限制成 1。
- 每笔发送前先记账再发（charge-then-send），发完立刻写进账本 `$OUT/canary/ledger/`，然后等回执（最多 `--receipt-timeout-s` 秒，默认 30）。
- canary 的成败标准是**每一步对账一致**（见 §8），不是赚没赚钱。

## 5. 受限窗口：最多 20 笔（用户本人执行）

canary 对账通过后，换一个**新的** `--out-dir`（Governor 状态在 out-dir 里；沿用 canary 目录会因为总单数已用完被拒）：
```bash
python3 -m tools.live.live_runner --mode live ... --stage window --max-orders 20 --out-dir $OUT/window ...   # 其余同 §4
```
- 同一时刻最多 1 笔在途；上一笔回执没回来就停（`in_flight_unresolved`，退出码 4）。
- 随时可以 `kill -TERM <pid>`：runner 落盘后退出，在途单在账本里是 `submitted`（未决），摘要 `unresolved_orders` 里能看到；下次启动会先去查它的回执并入账，查不到就按 Governor 的 TTL 规则按最坏情况计入。**有未决的 live 单时提交器是 halted 状态，要人看过、处理过 `submitter/state.json` 才能再启动 live。**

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
   这个工具**故意不看 kill file**（刹车必须在 kill file 存在时也能用）。恢复：`--value false`。
3. 然后 `kill -TERM` runner（如果还在跑）。

## 7. 每日 withdraw（只能提到 owner，用户本人执行）

合约只会把钱付给 `owner`，工具再多一道保险：调用前先读余额、先 `eth_call` 预演同样的 calldata，预演失败/金额超过余额就拒绝，并把"收款人=owner"打印出来。
```bash
# 先 dry-run：看余额、收款人、gas、预演结果
python3 -m tools.live.executor_admin --executor-address $EXECUTOR --key-file $KEY --out-dir $OUT/admin withdraw --token <代币地址|ETH> --amount max
# 真发
RH_LIVE_ARMED=1 python3 -m tools.live.executor_admin --executor-address $EXECUTOR --key-file $KEY --out-dir $OUT/admin \
  --send --i-understand-this-sends-real-transactions withdraw --token <代币地址|ETH> --amount max
```
发完会再读余额，核对"提走的数 == 余额减少的数"，写进 `$OUT/admin/admin_last.json`。每种代币各提一次。

## 8. 对账步骤（每次 canary / 窗口之后，必须做）

1. `$OUT/<run>/runner_summary.json`：`sent`、`settled`（success/revert）、`unresolved_orders` 必须为空（否则先处理未决单）、`stop_reason`、`rpc.used ≤ rpc.max_calls`。
2. 账本：`$OUT/<run>/ledger/receipt_ledger.jsonl`——每个 `sent` 订单都应有 `settle` 事件；`order_id ↔ tx_hash ↔ nonce` 一一对应；没有 `UNKNOWN_TX_RECEIPT` / `LATE_RECEIPT` 告警。
3. Governor：`$OUT/<run>/governor/governor_state.json` 的 `daily_gas_wei_used` == 所有回执 `gasUsed×effectiveGasPrice` 之和；`pending_orders` 为空；`consecutive_failures` 与手算一致；`governor_audit.jsonl` 有每单的评估记录。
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
- signer 的 tokenBase 白名单 = WETH/USDG + 税缓存里出现过的代币（只是第二道网；真正的放行条件是计划构造时的"税缓存已知+零税+未过期"）。
- 提交器（`live_submitter`）的 API 会随 `r20/live-signer` 的安全审查修复变化：runner 只通过 `tools/live/live_submit_adapter.py` 这一个适配层调用它，合并修复后只需改那个文件；见 `tools/live/LIVE_SIGN_API_CHANGES.md`（该文件由 live-signer 分支提供）。
