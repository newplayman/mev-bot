# REPORT-C004-TIMED-DEPLOY（c2-liq，新机定时 runner 部署 + 离线空跑 + 守候，2026-10-11T18:20Z）

结论：**部署与离线空跑 PASS；live 会被预飞挡住（需一级处理，未改发送代码）**。
- 部署：新机 `~/ohio_research/probe-timed-13aa21f9-20261011T1840Z/src`（tier1/probe-params 13aa21f9 子集，runner SHA256 99f9b55042f9e6a3…）。py3.14：test_r028_probe_params / timed_stream / trigger_runner → **67 passed**（与一级验收一致）。a027434a 的先行部署保留在 `probe-timed-a027434a-20261011T1830Z`（66 passed），不再使用。
- 离线 UNARMED 空跑（`ops/c2/liq/feedguard/timed_dryrun.py`，测试假 adapter / 假时钟，无网络、无密钥、无签名）：两行未来预测（block_target=null）、rotate、leads [0,50,100,200]、route_arms=[eira_az3] → dry-A lead 0、dry-B lead 50；routes_attempted 仅 eira_az3；30 s 节奏闸门 CADENCE_WAIT/RESUME 生效；journal 全链 SIGNED→…→SETTLED（假）。输出 `timed-dryrun.out`。
- 守候：本地 `ops/c2/liq/bin/predwatch.sh`（PID 4496，只读，2 s 轮询 Mac 同步副本 `onchain-research-data/gen/c108/predicted_times.jsonl`）；出现 NEW 行即 `[DONE]` 通知（含 pred_id / ts_target / 剩余秒 / lead_s / hf）；文件变短报 `[BLOCKED]`。当前文件尚不存在（C109 尚无跨越预测）。
- **阻塞（报一级，未改代码）**：runner 13aa21f9 `preflight()`（r028_trigger_runner.py:608）硬编码 `expected={"eira_az3":"PASS","blockrazor_us":"SKIPPED_SEND_ONLY","rh_official":"PASS"}`，且 r011 `run_preflight` 会对 config 里每条路由调 eth_chainId。→ live 定时探针要么在配置里保留 rh_official（违反 BLOCKED_1010 禁令：会请求 rpc.mainnet.chain.robinhood.com），要么删掉它（预飞必然 FAIL）。canonical 改 key3 / 家庭节点不影响这一点。需一级在 runner 加"route 白名单 / 单路由模式下只核 eira_az3"的改动。
- 未做：live 配置生成、预飞、任何签名或广播。
