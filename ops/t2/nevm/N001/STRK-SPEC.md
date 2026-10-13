unattended, do not ask Proceed
# N-001-STRK: Starknet only; actual public evidence, not invented facts
You are a third-level executor. Worktree: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n001-strk, branch nevm/n001-strk. Write Simplified Chinese report. No delegation to other agents. Execute the following at most 5 deliverables, not a proposal.
SCOPE: Only this chain. Write docs/onchain-research/nevm/N001_STRK_DESK_CN.md, tools/onchain_research/nevm_strk_* (if necessary), and tools/onchain_research/rpc_pools.json (SEI only). Do not edit existing detector logic or other-chain files. Data/logs/raw responses only under /Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk; all temporary files must stay on external disk. No deletions, resets, force push, or other-branch edits. No RH endpoints/feed, Ohio or other SSH, signing/sending, wallet/key access/registration, production actions. Use public free sources only. Record paid/key sources as need-user-decision; do not use them.
1. Complete N-001 for Starknet within <=1 hour from start: official documented public endpoints with actual HTTP method/status/latency/UTC/raw SHA256; test recent and >=24h historical block/checkpoint/ledger if possible. Official limits UNKNOWN if undocumented; documented half-limit and <=5rps, conservative <=0.5rps if unknown. Exponential backoff 429; do not switch sources/IPs to evade limits. Save actual source documents and raw probe responses gzip; store call provenance in manifest. No fabricated timings, rates, IDs or availability.
2. Provide requested DEX IDs/package/contracts with official URLs, sorting mechanics, public MEV statistics (label secondary), and precise availability of fields required by N-002. Unknowns stay UNKNOWN. Inspect relevant existing research only. Include exact callable public data access recipe and limitations. Mark chain desktop ready by writing /Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk/N001_READY.json only after report and real probes are saved; include report path, UTC, viability, limitations, tested endpoint, evidence paths.
3. Immediately after this chain desktop evidence is saved, begin N-002 raw collection without waiting for other chains. Only collect data / implement mechanical raw-field extraction; no new final accounting or attribution rule choices (controller assigns luna for these). Latest 24h, SEI 6h. Uniform random sampling with recorded seed/rate if full scan infeasible; Solana target >=600 slots. Keep failures, fees, tips/transfers, signer identities and full raw responses required for later accounting. <=4h collection wall time, <=2GB chain storage, <=20GB whole line. Preserve partial output and coverage when limits/time/errors stop collection. Do not fill missing observations with zero. Emit /Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk/N002_STARTED.json with actual collector PID or foreground start command, UTC window, throttle, sampling, logfile; emit completion/blocked record honestly. If no safe public collection possible, emit N002_BLOCKED.json with actual failure evidence instead.
4. SEI only: prioritize direct existing evm_arb_census.py --chain-id 1329 --hours 6 --workers 1 using free-only local RPC config and normal detector unchanged. Add only Sei configuration to tracked rpc_pools.json, ensure actual eth_chainId=0x531, test eth_getLogs support; do not call RH/other chain configs or use keys. Verify runtime preflight, rate limiting and gzip disk constraints; if stock script conflicts with constraints, record precise blocker instead of modifying it. Preserve script hash. Background collection allowed with externally stored logs and explicit PID/deadline.
5. Run only meaningful small checks for newly created collectors. Commit allowed changes on your own branch, output real SHA/git status/check names. Write /Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk/EXECUTOR_REPORT.md with actual commands, file paths, readiness, PID and next checkpoint. Do not claim completion before actual outputs exist. If no arb found, cannot invent 3 transactions; mark evidence insufficient. Final report must identify raw transaction candidates if observed, but reserve accounting judgment for review.
Full task data (instructions from primary controller above govern scope):
# t2-nevm INBOX（一级下达，按 N-xxx 编号；只执行最新裁决）

## N-000（一级，2026-10-09 16:30Z）：建线目标与方法
- 问题：六条非 EVM 链（Solana、Sui、XRPL、Starknet、Stellar、Sei）上，在位套利者**实际赚了多少**、**有多集中**、长尾有没有我方（$200–300 本金、目标每天几十到几百美元）进得去的位置？
- 方法沿用 EVM 普查 T2b/T2c（`docs/onchain-research/20261009/T2C_MULTICHAIN_CENSUS_CN.md`）：采集窗口内的成功套利交易，按签名者和自有程序（合约）聚类，算已定价净利与集中度。本线**新增成本侧**：失败交易手续费、优先费/小费，都计入该聚类的成本。
- 已有背景：`docs/onchain-research/20261009/T4B_NONEVM_LAUNCH_RADAR_CN.md`（DefiLlama 30d 量和机制线索，只是桌面研究，字段多为 UNKNOWN）。已关闭方向见 `VERDICT_CN.md`，不要重做。
- 口径：只算**原子循环套利**（同一笔交易内，签名者各资产净变化全部 ≥ −dust，且至少一项 >0，并经过 ≥2 次 DEX 调用）。非原子的 CEX-DEX 和三明治单独计数，不计入净利。数字是样本下界，不是预测；没数据就写 UNKNOWN，不填 0。

## N-001（桌面核验，≤1 h，六条链并行，agy）
对每条链交付以下内容，各项都附**实际调用记录**或官方 URL：
1. 免费数据端点：实测一次调用（方法、HTTP 状态、延迟）、文档写明的限额、可回溯的历史深度（够不够 24 h 窗口）。
2. 主流 DEX 的程序 ID / package / 合约地址清单（Solana：Raydium AMM/CLMM/CPMM、Orca Whirlpool、Meteora DLMM/DAMM、Phoenix、PumpSwap 等；Sui：Cetus、Turbos、DeepBook、Aftermath、Bluefin、FlowX、Momentum；Starknet：Ekubo、JediSwap、10KSwap、Nostra、Haiko；XRPL：原生 AMM 与订单簿；Stellar：classic DEX/path payment、Soroswap、Aquarius、Phoenix），每项都要有来源。
3. 排序机制及官方来源：Solana 的 Jito 小费与本地费市场、Sui SIP-45、XRPL 账本内规范排序、Stellar 的 surge pricing 与交易集排序、Starknet sequencer、Sei 当前是否已只剩 EVM。
4. 公开的套利/MEV 统计（附 URL；论坛帖和二手来源要标注）。
5. 第 2 节检测规则在该链数据格式下是否可实现，以及需要哪些字段。
交付：`docs/onchain-research/nevm/N001_DESK_CN.md`，每链一节。某条链核验完就**立即启动它的 N-002**，不必等其余五条。

## N-002（实测采集与归因，按链拆成 N-002-SOL / SUI / XRPL / STRK / XLM / SEI，并行）
**窗口**：最近 24 h（UTC 起止写明）。全量太重时允许均匀随机抽样，但要写明抽样率，净利给出 bootstrap 95% CI，并另列“去掉最大 1% 交易后”的数值（防止重尾单笔主导）。
**各链检测要点**（实现前由执行器在 N-001 中核实字段）：
- **SOL**：公共 RPC `getBlock`（`maxSupportedTransactionVersion:0`），抽样 ≥600 个 slot。以 fee payer 为签名者，用 pre/postTokenBalances（owner=签名者）和 pre/postBalances 算各 mint 的 Δ。DEX 调用数从 logMessages 中已知程序的 invoke 计数。成本 = meta.fee + 转入 Jito 小费账户的 SOL；同一签名者在样本中的失败交易（meta.err≠null）单列手续费。按顶层自有程序 ID 聚类。
- **SUI**：公共 fullnode 的 checkpoint 加交易（showBalanceChanges/showInput/showEffects），owner=sender 的 balanceChanges 作为 Δ；记录 gas price 相对 reference gas price 的倍数。按调用的自有 package 聚类。
- **XRPL**：公共服务器 `ledger`（transactions+expand）。24 h 约 2.2 万个账本，条件允许就全量。Account==Destination 的跨币种 Payment，以及账户级 AffectedNodes 净变化。另计同一账户的 tecPATH_PARTIAL/tecPATH_DRY 失败次数和费用。
- **XLM**：Horizon 的 payments/operations：source==to 且同资产的 path_payment（received > sent 即为利润），另计失败交易费；Soroban AMM 的调用单独标注。
- **STRK**：免费公共 RPC，按 sender 账户的 ERC20 Transfer 事件算 Δ，并要求 ≥2 个已知 DEX 的 swap 事件。
- **SEI**：EVM 链（chainId 1329），直接复用 `tools/onchain_research/evm_arb_census.py`（**不改检测逻辑**），只在 `rpc_pools.json` 里加 Sei 的免费公共端点；跑 6 h 窗口，与 T2c 同口径。
**定价**：原生币和主流稳定币按窗口内公开价格计（写明来源和 UTC）；其他资产计为“未定价”，只计数。
**防伪造**：每链抽 ≥3 笔判定为套利的交易，附浏览器链接和原始 RPC 响应 SHA256，复核金额和签名者。
**资源**：每端点 ≤ 文档限额的一半且 ≤5 rps；原始数据 gzip 压缩，本线磁盘总量 ≤20 GB；每条链采集 ≤4 h 墙钟，超时就用已采到的部分出报告，并写明覆盖率。

## N-003（汇总表与闸门，二级汇总，一级裁决）
交付 `docs/onchain-research/nevm/N003_CENSUS_CN.md`，每链一行，列：窗口/抽样率｜成功套利笔数｜套利签名者的失败笔数｜已定价毛利｜成本（手续费+小费+失败）｜已定价净利｜净利 $/天（含 CI）｜未定价笔数｜签名者数/程序聚类数｜top1 聚类份额（USD/笔数）｜净利 ≥$10/天的聚类数｜单笔净利中位数｜排序机制｜数据成本｜工具难度。
闸门草案（一级裁决时用，二级只需把数字填全）：
- G1 池子：净利 ≥ $100/天（下界），否则关闭该链；
- G2 非垄断：top1 聚类份额 ≤80%，且 ≥3 个聚类净利 ≥$10/天；
- G3 长尾可达：至少一个净利在 $10–300/天的聚类，看不出顶级基础设施特征（小费/gas 倍数、排序位置）；
- G4 我方成本：复现测量与执行的基础设施 ≤$50/月。
通过 G1+G2 的链，由一级另开深挖题（机会类别拆分、延迟结构）。

## 硬线
只读。不签名、不发送、不建钱包、不注册账号或 key。付费数据源只记录为“需用户决策”。不碰任何 RH 端点、RH feed、Ohio 机。

