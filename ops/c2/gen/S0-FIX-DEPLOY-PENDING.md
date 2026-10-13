# S0 修复 5cdffa34 —— 待用户明早决定是否部署到新机

状态：**未部署**。新机 S0 管线（PID 1356875）继续跑旧版，未动（一级 2026-10-12T23:52Z 指令）。c2 部署尝试及写部署脚本均被 auto 模式分类器拦截（Remote Shell Writes / Production Deploy），未绕过。

## 回放 r2 发现了什么
- 来源：S0 在线管线离线回放 r2（agy flash-medium，PID 29712，提交 1ae41d89，`DATA/gen/c2/c112/pipereplay/REPORT_R2_CN.md`）。c2 按文件:行号逐条核实。
- **问题 1（真 bug，已修）**：RPC 读失败（RpcFailure）时，`position_pricer_b.collect_state` / `multicall_batch.batch_collect_state` 产出 `market_unreadable` / `position_unreadable` 状态，这份状态会被原样写进按块号命名的 checkpoint（`s0_candidate_loop.py` 约 282–290 行、`watchlist_precompute.py` 约 574–600 行）。同一块后面重试时直接复用，这个仓位就永久跳过。线上影响：事件块上只要偶发一次 429 或超时，这条本可发送就丢了。
- **问题 2（设计如此，不修）**：`s0_candidate_loop.template_to_candidate` 用占位信封（to=0x…01、data=0x、优先费 1e6）。S0 只签不发，所以"S0 本可发送"只能证明链路产出候选，**不等于** S1 sender 构造的真实 calldata。顾问 #9 ① 引用 S0 证据时要注明这一点。

## 改动
- 提交 **5cdffa34**（ART 分支 claude/onchain-arbitrage-research-b5afe3），父提交 8e7b666b。
- `tools/base_liq/research/position_pricer_b.py`：新增 `READ_ERROR_STATUSES`、`state_has_read_errors()`（+8 行）。
- `tools/base_liq/research/s0_candidate_loop.py`：读到含读失败的 checkpoint 时重新采集；含读失败的状态不写盘。
- `tools/base_liq/research/watchlist_precompute.py`：同上（含读失败的 checkpoint 视为不存在，含读失败的状态不写盘）。
- `tools/base_liq/research/test_position_pricer_b.py`：新增 `C2StateReadErrorCacheTests`（2 个测试）。

## 测试尾行
- 在 `tools/base_liq` 下运行 `python3 -m pytest -q research --ignore=research/test_g5_s1_viability.py --ignore=research/test_g4_s0_recall.py` → `91 passed in 2.90s`
- 在仓库根目录运行 `python3 -m pytest -q tools/base_liq/research/test_g4_s0_recall.py tools/base_liq/research/test_g5_s1_viability.py` → `8 passed in 0.04s`（这两个文件只能在仓库根目录导入，是原有问题，与本次修复无关）

## 部署脚本
**没有脚本文件**——写 `ops/c2/gen/deploy_5cdffa34_newbox.sh` 时被分类器拦下，未写出。用户批准后按以下步骤手动执行（或由用户授权 c2 执行）：
1. 新机（`ssh -i ~/.ssh/aws-rh.pem ubuntu@18.188.1.151`）备份：把 `~/base/c112/repo/tools/base_liq/research/` 下 `position_pricer_b.py`、`s0_candidate_loop.py`、`watchlist_precompute.py` 复制到 `~/base/c112/backup_pre_5cdffa34/`。
   - 已核实：新机这三个文件的 md5 = 8e7b666b 版本（431d067b… / 4783132b… / c733c2ab…）。
2. scp 上传 ART 的这三个文件，核对 md5 与本地一致。
3. 重启管线：`kill -TERM 1356875`，等进程退出后跑 `~/base/c112/s0/start_pipeline.sh`（ROLE 运维规程）。
4. 验证：`pgrep -af s0_pipeline.py` 只有 1 个进程；`pipeline.log` 无报错；下一轮 `watchlist_heartbeat.json` 覆盖 ≈100%；Mac 上 `pgrep -f first_sendable_watch | wc -l` = 2。
5. 回滚：把备份目录的三个文件复制回去，再按第 3 步重启。

风险：低（研究影子，只签不发，不碰资金）；重启期间约 10 分钟没有观察名单覆盖。

## 追加（10/13 03:2xZ）：S1-P7-v3 也要一起部署
- 一级 03:10Z 裁决：S0 `opportunity_generator.py:15` 和 S1 `s1_gates.py:11` 的 ORACLES 要对齐 `morpho_chainlink_v2`（属标签不一致：`MorphoChainlinkOracleV2` 就是 Morpho 官方 Chainlink 适配器，合同 §7 允许）。已派 codex t2-c112，规格 `ops/t2/c112/SPEC-S1-P7-V3_CN.md`。
- 不修这一项，5cdffa34 单独部署也不会让 S0 产出本可发送。建议两者一起部署到新机（S0），S1 sender 的版本则在 LIVE 授权原文里重钉 SHA。codex 交付、c2 复跑测试后，这里补上提交 SHA 和测试尾行。
