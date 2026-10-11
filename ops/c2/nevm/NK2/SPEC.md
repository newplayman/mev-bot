unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是一次性只读研究执行器。任务 N-K2：NAVI 崩盘日"哪几天真的赚钱"。只读：Sui 公共 GraphQL（https://graphql.mainnet.sui.io/graphql）、DefiLlama 公共历史价。禁止交易/签名/钱包/私钥/资金/桥；禁止删除任何文件（只能原位写新文件）；不读环境变量与密钥；公共端点合计 ≤1 rps，单响应 ≤8 MiB，总请求 ≤2500，进程 RSS <300 MB，所有命令前加 nice -n 10。硬截止 90 分钟，做完保存退出。
CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nk-navi
背景：N-K（nk/ 目录，REPORT_CN.md 与 nk/tables/*.csv）显示 NAVI 近 90 天有 3 个清算笔数暴增日：2026-08-11(589 笔)、2026-08-18(613 笔)、2026-10-05(709 笔)，另有 2026-10-08(111 笔)。已知 10/05 的 709 笔 known_marked_entity_cashflow 仅约 -$9（几乎全是微尘），而 10/08 的 111 笔约 +$49,180（现金流估值，不是已实现利润）。需要弄清 08/11 与 08/18 是否像 10/05（微尘）还是像 10/08（大额）。
已有工具可借鉴（只读参考，勿修改）：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-ng3-navi-realized/tools/onchain_research/ng3_navi_realized.py（NAVI 清算事件 + balanceChanges 汇总逻辑，口径：每笔 tx 的 sender + 非协议正向收款方的逐币净变动，按 DefiLlama 历史价折 USD，gas 另计），以及 nk/nk.py 的 GraphQL 封装。输入样例输出：/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ng3/20261011T1205Z/（transactions.csv、daily_utc.csv）。
任务（对 2026-08-11 与 2026-08-18 两个 UTC 日各做；再对 2026-08-10、08-12、08-17、08-19 只做笔数确认，不做经济性）：
1. 取该 UTC 日全部 NAVI 清算事件与 tx（按 digest 去重，分页覆盖完整，覆盖不全写 PARTIAL），用与 NG3 相同口径输出：笔数、known_marked_entity_cashflow 合计（美元）、正收益笔数、单笔 >$100 与 >$1000 的笔数、中位单笔、gas 合计（SUI 与 USD）、gas 倍数（gasPrice/参考 gas price）的 p50/p90、未定价代币笔数（UNKNOWN，不得当 0）。
2. 清算实体分层（前 5 / 6–20 / 其余）：笔数、收益、份额、gas 倍数中位。
3. 判定这两天各属于 DUST_STORM（超过 80% 的笔数收益 <$1 且总现金流 <$500）还是 PROFIT_STORM（现金流 >$5000），其他写 MIXED，并说明依据。
4. 在 nk/tables/ 之外，把 N-K 报告里把 10/08 的"已实现收益"实际是"现金流估值"这一点写进你的报告里并标注口径（价格误差中位约 5.9 小时，崩盘日价格波动大时误差可能大，UNKNOWN 不得当 0）。
交付（CWD 下）：nk2/RESULT.json、nk2/REPORT_CN.md（≤30 行中文，每个关键数后括号写证据文件）、nk2/tables/*.csv、nk2/raw/（新抓取原始响应 + SHA256SUMS.txt，相对路径）、nk2/nk2.py（标准库，可复跑）。最后 git add nk2 && git commit（英文 message，不 push）。结论句由变量拼装，缺数写 UNKNOWN。
