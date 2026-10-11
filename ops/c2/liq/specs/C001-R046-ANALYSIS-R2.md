unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C001-R046-ANALYSIS-R2：对手侧全量排位分析（第二轮；首轮只跑了 35 笔样本，不合格）

首轮（提交 5d673ad1，`tools/r046_winability.py`）问题：①只用了 `results/r046-1415-e2e-union-verified2` 的 6 块 / 35 笔抽样，而不是全部 11,017 个候选；n=4 无法判断；②触发识别跨 182 块（k=182）不合理——已采数据只有"候选块 + 前一块"，k 只能判到 0 / 1 / ≥2；③测试 5 个，没覆盖 spec 要求的情形；④USD 覆盖 0%。本轮在首轮代码上修，不推倒。

GOAL
在 **全部已采区块**（`capture-1119`：11,017 个候选，17,280 个"候选块 + 前一块"，原始响应在 `raw_http.jsonl` 5.4 GB + `ledger.jsonl`）上做对手侧分析：识别原子套利（08:48Z 口径）→ 池绑定 → 触发与 k → 同池首位率 → 净利（原生 + USD）→ trimmed 日净。探针侧逻辑保留，用 FAKE fixture 跑通。

关键新方法：V4 池绑定用 trace 解 PoolKey（二级已实测有效）
- codex adapter 的绑定只有 15,438 / 27,140（56.9%），因为 1,544 个 V4 poolId 在 100 万块回看内找不到 Initialize。**不要再扫 Initialize**。改为：对每笔用到 V4 的 tx，在其 callTracer trace 中找对 PoolManager `0x8366a39cc670b4001a1121b8f6a443a643e40951` 的调用、selector `0xf3cd914c`（`swap(PoolKey,SwapParams,bytes)`），input 前 5 个 word = PoolKey(currency0, currency1, fee, tickSpacing, hooks)；`keccak256(这 160 字节) == poolId` 才接受，标 `binding_source=TRACE_POOLKEY_KECCAK`。参考实现与实测输出：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/lh1/key_from_trace.py`、`key_from_trace.out.json`（3/3 keccak 对上）。
- V3 类池：对池地址 eth_call `factory()/token0()/token1()/fee()`（不可变字段，用 `latest` 即可）。现有 `results/pool-bindings-1230-r3.json` 可直接复用。
- 没有 trace 的 tx（trace 缺失块）→ 绑定 UNKNOWN，单列计数，不得猜。

其余定义（不变，见首轮 spec `ops/c2/liq/specs/C001-R046-ANALYSIS.md`）
- 原子套利：≥2 个 Swap；无 Mint/Burn/Collect/ModifyLiquidity，无零地址 mint（WETH Deposit 除外）；起始资产净变动 >0，其他资产 ≤dust（含 trace 内部原生转账，不含 gas）；净利 = 毛利 − gasUsed×effectiveGasPrice（− L1 费如有）。codex 的闭环判据实现在 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r046-rank-1030/tools/`（分支 tip aa663c95，39 测试通过），**复制需要的模块到本工作树复用**，不要改原工作树。
- 触发与 k：对套利 tx（块 B、index q）的每个池，在块 B 内 index<q 和块 B−1 内找最近一笔改变该池状态的其他 tx。找到在 B 内 → k=0；在 B−1 → k=1；都没有 → `k>=2_or_UNKNOWN`（单列）。
- 同池首位率：套利 tx 是否为块 B 内第一笔触及其任一池的 tx。
- USD：起始资产若是 WETH / 原生 ETH，用同块（或最近的前一块）已绑定 WETH/USDG 池的 Swap 后 sqrtPriceX96 换算；USDG 直接计价；其他资产 UNKNOWN（报告覆盖率）。
- trimmed 日净 = 去掉净利最高 1% 后的合计 ÷ 覆盖天数（覆盖天数 = 已采块的时间跨度，按块时间戳算，注意候选窗口不连续时按实际覆盖块数 × 平均块间隔折算并写明口径）。
- 输出 k 分布（k=0 / k=1 / ≥2_or_UNKNOWN）的笔数与 $ 加权份额；按净利分位（<p50, p50–p90, p90–p99, ≥p99）× 触发类型分层。

运行位置与纪律
- amd-mi50：`ssh d3-111-claude`，数据 `~/mev-research/liq/r046-collection-1230/`（codex 目录，**只读**），输出 `~/mev-research/liq/r046-analysis-c2/`。`raw_http.jsonl` 5.4 GB 必须流式读，单作业 ≤4 GB，≤8 线程，`nice -n 10`。补 trace / eth_call 用 `http://127.0.0.1:8547`，先过新鲜度闸门（`eth_syncing==false` 且最新块距今 ≤10 s，否则每 60 s 重试），并发 ≤8。
- amd-mi50 上禁止不带过滤的 `ps`/`ps aux`/读 `/proc/*/cmdline`。只读，不发交易，不碰钱包/探针 key。禁止删除。数字来自原始数据，不知道写 UNKNOWN。
- do NOT use run_in_background / background shells; run everything in the foreground and finish.
- 工作树（当前目录）：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-r046-analysis`。不要 git push；`git add <具体路径>`，message 以 `liq: R046 analysis r2` 开头。

DELIVERABLES
1. 更新 `tools/r046_winability.py`（+ 新增 `tools/r046_trace_poolkey.py`），测试补到覆盖：PoolKey 提取 + keccak 正负例、原子套利闭环（含"亏 100→80 + mint 100"反例）、k=0/1/≥2 判定、同池首位、分位切分、$ 加权、trimmed、DEGENERATE。
2. `out/r046_analysis/opponent_full/`：summary.json、k_dist.csv、per_quantile.csv、arbs.csv（每笔：tx、块、index、池、绑定来源、k、触发 tx、毛利/净利原生与 USD）、binding_coverage.json（V3 / V4-trace / UNKNOWN）。大文件放 `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/r046/`，manifest 记 SHA256。
3. FAKE 探针 dry-run 输出（文件名带 FAKE）。
4. 更新 `ops/t2/liq/REPORT-R046-ANALYSIS-TOOL.md` ≤25 行：`[DONE]`/`[BLOCKED]`；绑定覆盖率（前后对比 56.9% → ?）；原子套利笔数；k=0 份额（笔数 / $）；同池首位率；trimmed 日净；按 11:50Z 判据对手侧能下的结论（"k=0 份额 <30%" 是否满足）；真实探针到达后的运行命令；UNKNOWN。

VALIDATION
- pytest 全过，输出贴报告。报告附录 3 笔抽样（k=0、k=1、≥2 各一）：tx、块、index、触发 tx、PoolKey/绑定、净利原值，可人工复核。
