unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是一次性只读分析执行器。任务 NDP：为 N-D（HyperEVM↔HyperCore 被动价差采集）重选交易对。禁止交易/签名/钱包/私钥；禁止删除文件；不读环境变量；禁止 git；命令前加 nice -n 10；硬截止 60 分钟；公共端点总请求 ≤1500，RPC ≤1 rps，HL info ≤5 rps。
CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nc-verify （产物写在 ndp/ 下）
问题：现行采集器（配置 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/nevm/ND/ACCEPTED_T085/CONFIG.json，代码同目录 SOURCE_nd_hl_passive.py）已采 25h，但 3 个 Core 市场（@209/@212/@233）有效报价比例为 0%：@209 的 V3 池 0x73c8…/0x2eb0… active_liquidity=0（status NO_ACTIVE_LIQUIDITY）、第三个池 quoter revert；@212 无 V3 池；@233 Core 无买卖盘。Core @209 盘口也很宽（best bid 3688 / ask 4860）。证据：/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nd/20261011T055925Z/passive_20261011T064521Z/samples.jsonl 末行。即现采集在测一个不存在流动性的配对，7 天窗口作废。
任务：
1. 用 HL info API（spotMeta + l2Book，公开）列 Core 现货市场，选出 买卖价差 ≤30 bps 且 ±1% 深度合计 ≥ \$5k（名义 quote 单位，标明未验证 USD）的前 10 个市场；
2. 对每个，在 HyperEVM（https://rpc.hyperliquid.xyz/evm）上用 CONFIG.json 里的 factory（Uniswap V3 + HyperSwap V3 + 其他 additional_v3_venues）和费率档查对应 token 的 V3 池，读 liquidity() 与 slot0；只保留 liquidity>0 且能用 QuoterV2 对 200/300 quote-unit 报出价的池（需实际 eth_call 成功）。HYPE/WHYPE 等包装币映射写明；
3. 对每个"Core 市场 + EVM 池"配对，用同一时刻 Core mid 与池 quote 算毛价差 bps（一次性快照，各 3 次间隔 10 s），列表；毛价差绝对值 >200 bps 的视为映射可疑，需说明（单位/小数位/代币错配）；
4. 输出 ndp/PAIRS.json（可直接替换 CONFIG.json 的 preferred_core_market / pool 列表所需字段：core_market、token 地址、池地址、费率、venue）、ndp/REPORT_CN.md（≤25 行：入选 3 个配对及理由、被剔除原因、毛价差快照、证据文件名）。数字必须来自原始响应并保存原始响应到 ndp/raw/；缺数写 UNKNOWN。
