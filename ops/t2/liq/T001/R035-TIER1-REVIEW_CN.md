# R-035 一级审查（2026-10-10 04:39Z）— ACCEPT dc304739d0bab69c81c8a3e130f42d514bd72841

## 结论：接受，可按用户授权（INBOX R-035-AUTH）运行 max_triggers=20
- 一级复跑：tests/test_r028_trigger_runner.py + tests/test_r028_funds_path.py → **51 passed in 1.15s**（树 clean，HEAD=dc304739）。test_r028_phase2.py 收集失败（缺 tools.onchain_research.r028_rpc_capture），基线 17aa2e84 即存在，非本轮回归。
- 热路径（r028_trigger_runner.py L528-575 + _send_routes L332-362）：触发后到 send 之间无 RPC/签名；INTENT/PENDING/TRIGGER/SEND_START/ACK 走 AsyncAppendOnlyJournal(HOT) → caller 线程零 fsync；ARMED/SIGNED 在等待触发前同步 fsync；两路由 executor 并发发送。✔
- feed：独立 reader 线程按 recv 打 monotonic 戳，queue 256 溢出 fail-closed；close 时 reader 未退出则保留 flock。✔
- 陈旧闸门：ARRIVED_BEFORE_ARMED / age>50ms / seq 未知 / seqdiff≥2 → TRIGGER_STALE 不发。✔
- ARMED 进入 carry-in 与 summary 未决集，NOT_SENT_DISCARDED 释放。✔
- G018 top1 证据 schema 校验（SHA、rank、calldata SHA+offset、同池 Swap join、≥5、trusted 集精确相等）。✔

## 运行参数调整（一级裁决）
- top1 池 0x2523…f9c4 在 R029 的 1800 s 窗口内仅 6 笔 literal 命中（≈0.2/min），900 s 预计只有约 3 次触发。
  → **run_timeout_seconds=5400，外层 timeout 5460**；20 次触发或 90 min 先到即停。花费预计 <$0.05，远低于 $1/日。
- 运行期间独占唯一 feed 连接（liq-feed.lock），不得有其他 feed 采集。

## 已知局限（写进报告，不阻断）
1. literal 匹配只覆盖 top1 约 0.5% 的 swap（6/1113），属采样偏差。
2. 6 个样本中有 3 个本身就是 bot_tx：触发如果是对手的 bot 交易，"第一个竞争者"就失去意义。报告里每次触发要标明它是 trigger_tx、bot_tx 还是未知。
3. 一帧含多条 message 时，latest_seen_seq 取整帧最大值，可能把正常触发误判为 SEQ_LAG_GE_2。stale 按原因计数即可。

## 运行与验收要求
- 先合入 dc304739（或在审过 SHA 上运行），从 R033 已审配置填齐 UNSET 字段（eoa=探针、key 只按路径、gas/nonce 链上实取），execution_enabled 只在运行副本里开；预飞 PASS 后再跑。
- UNKNOWN 即停；跑完对账（nonce、花费、journal 未决=0）。
- 报告 ≤25 行：我方 Δ块/块内位置分布；同触发第一个竞争者的 Δ块/位置（标注触发类型）；各段 p50/p90（arrival→decode→match→queue→send_start→ack）；stale 分原因计数；hotpath_fsync_count 是否全 0；花费、nonce 前后值。
