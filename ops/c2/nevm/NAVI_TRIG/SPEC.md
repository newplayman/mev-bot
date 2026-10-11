unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是一次性编码执行器。任务 NAVI_TRIG：写一个只读的每日触发器脚本。禁止交易/签名/钱包/私钥/资金；禁止删除任何文件（只能新建/原位写）；不读环境变量与密钥；公共端点（Sui GraphQL https://graphql.mainnet.sui.io/graphql ，DefiLlama 价）≤1 并发、≤0.5 rps，遇 HTTP 429/4xx 立即停止并以非零码退出（不重试、不绕过）；进程 RSS <300 MB；所有命令前加 nice -n 10。硬截止 75 分钟。
CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nk-navi
背景：用户/一级裁决（C-002）：NAVI 清算只做"低成本待命"。触发器：NAVI（Sui）某 UTC 日的清算现金流估值 known_marked_entity_cashflow 合计 > $5,000 时，记录并通知。笔数阈值不可用（10/08 仅 111 笔却约 $49,180；10/05 有 709 笔却约 -$9）。
可复用代码（只读参考，勿修改）：nk3/nk3.py（含逐日抓取 NAVI 清算事件 + 交易 balanceChanges + 现金流估值 + gas 的流程，已对 91 天跑通）、nk2/nk2.py、nk/nk.py。
要求：新建 nk_trigger/navi_daily_trigger.py（仅标准库，可 chmod +x）：
1. 参数：--date YYYY-MM-DD（默认前一个完整 UTC 日）、--out-dir、--threshold-usd 5000、--max-requests 400、--dry-run（不发通知）。
2. 取该日全部 NAVI 清算 tx，按 nk3 口径算：笔数、known_marked_entity_cashflow 合计 USD、正收益笔数、单笔 >$100/>$1000 笔数、max 单笔、gas 合计 USD、未定价笔数（UNKNOWN 不当 0，单独报告）、gas 倍数 p50/p90、清算实体分层（前 5 / 6–20 / 其余：笔数、收益、份额、gas 倍数中位）。
3. 输出 out-dir/YYYY-MM-DD/result.json 与 raw/（原始响应 + SHA256SUMS.txt，相对路径）。若合计 > 阈值：另写 TRIGGERED.json，含当日 top5 赢家（实体、笔数、收益）、top3 单笔 digest/金额/gas 倍数/UTC 时刻、全天 gas 倍数分布；不要自行发通知，只在 stdout 最后一行打印 `TRIGGERED date=... cashflow_usd=...` 或 `NOT_TRIGGERED date=... cashflow_usd=...`，退出码 0；达到请求/时间上限或遇 429/4xx 则打印 `GATE_STOP reason=...`，退出码 3。
4. 价格：沿用 nk3 的 DefiLlama 历史价方式；价格取不到的币标 UNKNOWN。
5. 测试：tests/ 下写离线 unittest（至少 5 个：阈值边界 >5000 与 =5000、未定价不当 0、429 触发 GATE_STOP、分层计算、去重），用 nk3 已有 raw 响应作夹具（不要全量复制，选 2–3 个）。运行 `python3 -m unittest` 通过。
6. 实跑验证（真实公共 API，各 1 次，--dry-run）：--date 2026-10-08 应输出 TRIGGERED 且 cashflow 与 nk3/tables/daily_cashflow_91d.csv 的 10/08 值（49180.49）差异 <1%；--date 2026-10-05 应输出 NOT_TRIGGERED（约 -9）。把两次实际输出与对比写入 nk_trigger/VERIFY.md。
交付：nk_trigger/（脚本、tests、VERIFY.md、示例 out）。最后 git add nk_trigger && git commit（英文 message，不 push）。缺数写 UNKNOWN，不得编造。
