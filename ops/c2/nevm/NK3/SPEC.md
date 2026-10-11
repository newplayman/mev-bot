unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是一次性只读研究执行器。任务 N-K3：NAVI 近 90 天"每个 UTC 日的现金流估值"，求盈利日频率。只读：Sui 公共 GraphQL（https://graphql.mainnet.sui.io/graphql）、DefiLlama 历史价。禁止交易/签名/钱包/私钥/资金/桥；禁止删除任何文件（只能原位写新文件）；不读环境变量与密钥；公共端点合计 ≤1 rps，单响应 ≤8 MiB，总请求 ≤2500，进程 RSS <300 MB，所有命令前加 nice -n 10。硬截止 120 分钟，做完保存退出；可分批但必须保存断点，覆盖不全写 PARTIAL 并给出已覆盖日期。
CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nk-navi
背景：已知 NAVI 清算笔数多的日子不一定赚钱（10/05 709 笔≈-$9；08/11 589 笔≈$89；08/18 613 笔≈$759），而 10/08 仅 111 笔却约 +$49,180（均为 known_marked_entity_cashflow，现金流估值，非已实现利润）。nk/tables/daily_liquidation_census_90d.csv 给出 2026-07-13 至 2026-10-11 每日笔数（共 7140 笔）。NG3 已覆盖 2026-09-11 至 2026-10-11（2236 笔，数据在 /Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ng3/20261011T1205Z/transactions.csv、daily_utc.csv，直接复用）；N-K2 已覆盖 08-11、08-18（nk2/tables/*.csv，直接复用）。
任务：对 2026-07-13 至 2026-09-10 的其余所有 UTC 日（08-11、08-18 除外），取当日全部 NAVI 清算 tx，用 NG3 同口径（工具参考：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-ng3-navi-realized/tools/onchain_research/ng3_navi_realized.py；nk2/nk2.py 是已调通的简化版，优先复用）计算每个 UTC 日：笔数、known_marked_entity_cashflow 合计、正收益笔数、单笔>$100 与>$1000 的笔数、最大单笔、gas 合计 USD、未定价代币笔数（UNKNOWN，不当 0）。
然后合并全部 91 天（NG3 窗口的 09/11–10/11 取 daily_utc.csv，注意 09/11 与 10/11 是边缘部分日，标注），输出：
1. nk3/tables/daily_cashflow_91d.csv（91 行，列：date,count,known_cashflow_usd,positive_tx,gt100,gt1000,max_single_usd,gas_usd,unpriced_tx,source,partial）。
2. 盈利日频率：定义 PROFIT_DAY = 当日 known_cashflow_usd >= 5000；MID_DAY = 1000..5000；列出所有 PROFIT_DAY/MID_DAY 的日期、笔数、合计、前 3 大单笔 tx digest 与金额；并给出 91 天内 PROFIT_DAY 数、MID_DAY 数、含全部日子的 91 天日均与去掉最大日后的日均。
3. 对每个 PROFIT_DAY 重算 N-K 的分层（前 5 / 6–20 / 其余：笔数、收益、份额、gas 倍数中位），并列出 6–20 名中单笔 >$300 的 tx（digest、金额、gas 倍数、小时）。
4. 价格有效性：该日使用的 DefiLlama 价格时间戳与成交时间的差（分位数）；对 PROFIT_DAY 的 top3 单笔，再用成交前后各 5 分钟内的另一来源价（如 Pyth Benchmarks 公共历史价或 DEX 价）交叉核对一次，写出差异；不能核对写 UNKNOWN。
交付（CWD 下）：nk3/RESULT.json、nk3/REPORT_CN.md（≤30 行中文，每个关键数后括号写证据文件）、nk3/tables/*.csv、nk3/raw/（新抓取原始响应 + SHA256SUMS.txt，相对路径）、nk3/nk3.py（标准库，可复跑，支持断点续跑）。最后 git add nk3 && git commit（英文 message，不 push）。结论句由变量拼装，缺数写 UNKNOWN。
