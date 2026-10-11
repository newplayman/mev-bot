unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C001-LB-LOOKBACK：股票代币周日夜偏离 → 周一开盘方向，历史回看（只读，只记录不交易）

GOAL
对 RH 主网以来的全部周末（约 14 个），计算"周日夜 RH 链上股票代币价相对 HL xyz 股票永续价的偏离 D"能否预测"永续从周日夜到周一美股开盘的收益 R"，给出方向一致率、扣费后可得幅度。交付 `ops/t2/liq/REPORT-LB-LOOKBACK.md`（≤25 行）+ 逐行数据 CSV。

CONTEXT
- 工作树（当前目录）：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-lb-lookback`。
- 现成实时观测包（只读参考，不要改）：`/Volumes/My Passport/Local-Migrations/codex-t2/lb/LB-night-home20-20261011-093135Z/pack/`：`assets.json`（RH 官方股票代币地址与 `currentMultiplier`）、`routes.json`（已验证的 V3 类池、token0/1、fee、6-word/7-word slot0 区分）、`tools/lb_weekend_observer.py`、`tools/lb_state_rpc.py`（slot0 解码与价格换算的已验收实现——**复用其价格换算逻辑**：per-share = per-token ÷ multiplier；池报价单位 USDG 原样保留，tick 符号扩展已修）。
- 标的：MU / SPCX / SNDK / NVDA / INTC / SKHY（与今晚实时观测相同；如 routes.json 里还有其他同时在 HL xyz 上市的标的，可加，最多 10 只）。
- 假说与判据（一级）：通过 = 净 edge > 2× 往返成本（HL taker 费 + 滑点），且 ≥4/6 个周末同向；止损 = ≥4 个周末无净 edge，或信号被小流通量 / meme 池污染。

DATA
1. RH 链上历史价——**用 Swap 事件，不用历史 eth_call**（家庭节点 archive 状态只覆盖块 ≥约 80,000,000，更早的 eth_call 会失败）。在 amd-mi50 上：`ssh d3-111-claude`，RPC `http://127.0.0.1:8547`，`eth_getLogs` 取 routes.json 中各池的 Swap 事件（V3 Swap 含 sqrtPriceX96 与 tick；单次 ≤10,000 块）。价格 = 时刻 T 之前该池最后一次 Swap 后的 sqrtPriceX96 换算价；同时记"距最后一次 swap 的秒数"（stale_s）。块号↔时间戳用二分查找 `eth_getBlockByNumber`。主网起始块/起始时间自行确定（块 1 时间戳）。
2. HL xyz 永续：`POST https://api.hyperliquid.xyz/info`，`{"type":"candleSnapshot","req":{"coin":"xyz:<SYM>","interval":"1h","startTime":ms,"endTime":ms}}`（coin 名格式以 `{"type":"metaAndAssetCtxs","dex":"xyz"}` 返回的 name 为准）。**只从 Mac 调用**（不得从任何 VPS 调用），≤1 req/s，总请求 ≤500。若某标的在某周末尚未上市 → UNKNOWN。若 1h K 线不够，可另取 15m（只覆盖近 ~52 天）。
3. 时刻定义（UTC，美东夏令时 EDT=UTC−4；11/2 之后为 EST=UTC−5，按日期自动处理）：周五收盘 F = 周五 20:00Z（EDT）；周日夜观测点 T_s ∈ {周日 22:00Z, 23:50Z, 周一 00:00Z(=周日20:00ET), 01:00Z, 02:00Z}；周一开盘 T_o = 周一 13:30Z（EDT）。主分析用 T_s = 周一 01:00Z（铸造窗口重开后 1 h），其余做敏感性。

METRICS（逐 周末 × 标的 × T_s 一行）
- `D = token_px(T_s) / perp_close(T_s) − 1`；`R = perp_open(T_o) / perp_close(T_s) − 1`；`hit = sign(D) == sign(R)`（|D| < 5 bps 记为 NO_SIGNAL，不计入分母）。
- 策略毛收益 `G = sign(D) × R`；净收益 `N_c = G − c`，c ∈ {10, 20, 30} bps 往返成本（HL taker 费真实值 UNKNOWN，故给三档）。
- 附带：token 相对周五收盘的变动、perp 在 F→T_s 的变动、stale_s、该池 T_s 前 24 h swap 笔数与成交额（判断是否小流通量污染）。
- 汇总：每标的、每 T_s 的 n / 一致率 / G 中位与均值 / N_c 均值 / 同向周末数（≥4/6 判据）；全体汇总。n<5 标 DEGENERATE。

CONSTRAINTS
- 只读，不下单、不签名、不碰钱包/私钥。HL info API 不得从 HL 实盘 VPS 调用。
- amd-mi50：`nice -n 10`，单作业 ≤4 GB、≤8 线程；跑前与每 10 min 检查新鲜度闸门（`eth_syncing==false` 且最新块距今 ≤10 s，否则暂停 60 s 重试）；禁止不带过滤的 `ps`/`ps aux`/读 `/proc/*/cmdline`。远端工作目录 `~/mev-research/liq/lb-lookback-c2/`，只 rsync 需要的脚本和 pack 文件。
- Mac 上单进程 <300 MB。禁止删除文件。数字必须来自原始数据，不知道写 UNKNOWN，不当 0。原始响应（getLogs、candleSnapshot）全部落盘并记 SHA256。
- do NOT use run_in_background / background shells; run everything in the foreground and finish.
- 不要 git push。提交到本工作树：`git add <具体路径>`，message 以 `liq: LB lookback` 开头。原始大文件（>20 MB）不进 git，放 `/Volumes/My Passport/Local-Migrations/codex-t2/lb/lookback-c2/` 并在 manifest 里列路径和 SHA。

DELIVERABLES
1. `tools/lb_lookback.py`（+ `tests/test_lb_lookback.py`：至少覆盖 sqrtPrice→价格换算含 multiplier、6/7-word 无关（用 Swap 事件）、DST 时刻换算、NO_SIGNAL 阈值、G/N_c 计算）。
2. `out/lb_lookback/rows.csv`（逐行）、`out/lb_lookback/summary.json`、`out/lb_lookback/manifest.json`（原始文件路径 + SHA256）。
3. `ops/t2/liq/REPORT-LB-LOOKBACK.md` ≤25 行：第一行 `[DONE]`/`[BLOCKED]`；覆盖周末数与标的；主分析一致率、G、N_10/20/30；是否满足"≥4/6 同向 + 净 edge >2× 成本"；污染风险；UNKNOWN 清单。

VALIDATION
- `python3 -m pytest -q tests/test_lb_lookback.py` 全过（输出贴进报告证据段）。
- 报告附 3 行抽样：周末、标的、块号、原始 sqrtPriceX96、换算价、对应 HL K 线原始值，可人工复算。
