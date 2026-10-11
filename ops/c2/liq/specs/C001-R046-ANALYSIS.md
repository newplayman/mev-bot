unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C001-R046-ANALYSIS：R-046 快线可赢性分析脚本（对手排位 × 探针排位，只读离线）

GOAL
写好并用现有对手侧数据调通 `tools/r046_winability.py`，按一级 11:50Z 判据输出：k=0 份额、按利润分位的逐对胜率、$ 加权可达份额、同池首位率；探针数据（尚未产生）用合成 fixture 跑通，真数据一到即可一条命令出初判。交付 `ops/t2/liq/REPORT-R046-ANALYSIS-TOOL.md`（≤25 行）。

背景与判据（一级 10:30Z / 11:50Z / 14:25Z）
- RH 排序是先到先得（Timeboost 已核实未启用），块内 tx index = 到达先后。每条 feed 消息≈1 个 L2 块。
- 对手原子套利定义（08:48Z）：≥2 个已识别 Swap；无任何 Mint/Burn/Collect/ModifyLiquidity，无从零地址 mint（WETH Deposit 除外）；起始资产净变动 >0，其他资产 ≤dust（含 trace 内部原生转账，不含 gas）；净利 = 毛利 − gas（gasUsed×effectiveGasPrice + L1 费如有）。数据里若已有该分类字段直接用，并核对。
- 对手的"触发"：套利 tx 所触及池子在它之前最近一次被其他 tx 改变状态（Swap/Mint/Burn 等）的那笔 tx；触发块 N，套利落在 N+k。触发在已采区块范围外 → k 记 `>=2_or_UNKNOWN`，单列。
- 我方探针（由 codex 发送，数据稍后到）：收到 feed 消息 N 立即（A 组 0 ms）或 +8 ms（B 组）发零值自转账，通道 official / blockrazor；结果是落地块 N+j 与 tx index p。
- 逐对胜负（对每笔对手套利 o 与每条探针分布 s=(通道,组)）：o.k=0 → 我方必输；o.k≥2 → 我方赢（我方在 N+1 落地时）；o.k=1 → P(win)=P(j_s=1 且 p_s < q_o) ，用该 (通道,组) 探针的经验分布计算；探针 j≥2 视为输。
- 输出：①k=0 份额（笔数与 $ 加权两个口径）；②按净利分位（如 <p50, p50–p90, p90–p99, ≥p99）× 触发类型 的逐对胜率，再乘以该分位美元额 → $ 口径可达份额；③同池首位率（对手套利在其所在块中，是否为触及该池的第一笔）；④对手 trimmed 日净（去掉 top1%）× 可达份额 = 可达日净。新判定：可达日净 ≥ $50/天 **且** k=0 份额 <30% → 速度可竞争；同池首位率 60% 为辅助指标。

数据
- 对手侧（amd-mi50，`ssh d3-111-claude`）：`~/mev-research/liq/r046-collection-1230/`。最新产物在 `results/` 下，优先用 `results/r046-1415-e2e-union-verified2/`，其次 `results/r046-1415-e2e-union/`；池绑定 `results/pool-bindings-1230-r3.json`；已有脚本 `r046_analyze.py`、`r046_blockrank.py`（先读懂它们的输出字段再复用，不要重写已验收的解码）。**这些目录由 codex 维护，只读，不得写入或修改**；你的输出写到 `~/mev-research/liq/r046-analysis-c2/`。
- 先做一次字段盘点：列出可用的 tx 级字段（block、tx index、pools、profit 原生/USD、gas、分类、trace 是否完整），缺 USD 计价的保留原生单位并在报告注明覆盖率。
- 探针侧：定义输入 schema（JSONL，每笔：`channel`, `group`(A0|B8), `trigger_block`, `landed_block`, `tx_index`, `tx_hash`, `send_mono_ns`, `status`），写合成 fixture `tests/fixtures/r046_probe_fake.jsonl`（≥20 行，标明 FAKE），用它跑通。脚本参数 `--probes <path>` 留给真实 journal。

运行位置与纪律
- 在 amd-mi50 跑：`nice -n 10`，单作业 ≤4 GB，≤8 线程；读大 JSON 用流式（数据目录 6.7 GB）。若需 RPC（补 trace 等）用 `http://127.0.0.1:8547`，先过新鲜度闸门（`eth_syncing==false` 且最新块距今 ≤10 s，否则每 60 s 重试）。amd-mi50 上禁止不带过滤的 `ps`/`ps aux`/读 `/proc/*/cmdline`。
- 只读，不发交易，不碰钱包/私钥/探针 key。禁止删除。数字来自原始数据，不知道写 UNKNOWN，不当 0。
- do NOT use run_in_background / background shells; run everything in the foreground and finish.
- 工作树（当前目录）：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-r046-analysis`。不要 git push；`git add <具体路径>`，message 以 `liq: R046 analysis` 开头。

DELIVERABLES
1. `tools/r046_winability.py`（CLI：`--opponents <dir> --probes <jsonl> --out <dir>`）+ `tests/test_r046_winability.py`（覆盖：触发识别、k 计算、逐对胜负三种情形、分位切分、$ 加权、trimmed 日净、DEGENERATE n<5）。
2. 用真实对手数据 + FAKE 探针跑一遍的输出 `out/r046_analysis/dryrun/`（summary.json、per_quantile.csv、k_dist.csv），所有 FAKE 结果文件名带 `FAKE`。
3. 对手侧真实结果（不依赖探针的部分：k=0/k=1/k≥2 分布、同池首位率、trimmed 日净、分位美元额）单独输出 `out/r046_analysis/opponent_only/`。
4. `ops/t2/liq/REPORT-R046-ANALYSIS-TOOL.md` ≤25 行：`[DONE]`/`[BLOCKED]`；字段盘点结论与覆盖率；对手侧真实数字（k=0 份额、同池首位率、trimmed 日净）；真实探针到达后的一条运行命令；UNKNOWN。

VALIDATION
- `python3 -m pytest -q tests/test_r046_winability.py` 全过，输出贴报告。
- 报告附 3 笔对手套利抽样：tx hash、块号、index、识别出的触发 tx 与 k，可人工复核。
