# G-A Morpho 清算目录与回放规范

阶段0采集器：`tools/onchain_research/gen_ga_morpho_wave.py`。默认官方免费 GraphQL、单进程共享 1 请求/秒 limiter、每请求 15 秒超时、最多 2500 HTTP；HTTP 429 立即停并 checkpoint。续跑：`python3 tools/onchain_research/gen_ga_morpho_wave.py --out <外置目录> --resume --budget 2500`；刷新新增字段使用 `--resume --refresh`，schema 使用 `--resume --refresh-schema`。目录、请求账本与窗口边界以启动 checkpoint 为准。

启动时冻结 UTC 的 90 天窗；只匹配本任务 14 个网络，链 ID/官方名称来自 `chains` 实测（含 RH/World/Arbitrum/OP/Tempo 官方名称映射），未列出记 UNKNOWN。逐链按 Timestamp 升序分页，offset、末页 txHash/logIndex 与终页 `countTotal` 写入 checkpoint；事件按 chainId+txhash+logIndex 去重。API 若不给出稳定页边界或发生缺口，不得声称覆盖完整。账本含每个原 query、variables、request ID、前后 UTC、HTTP code、raw body SHA-256、分页偏移；原响应保存在外置 `out/`。

事件目录同时保留 rawall 与 exclusion view；`raw_event_index.jsonl` 和异常候选列出事件的原始响应文件及 SHA。未拿到原始事件证据前不剔除 Base 10/9 RSS/USDC 记录，事故分类均 UNKNOWN。金额将 raw repaidAssets 按真实 decimals 还原；价格为查询时快照，绝非历史价。`LIF=min(1.15,1/(0.3*LLTV+0.7))`；日 gross=repaid 当前 USD×(LIF−1)，仅毛额上限，不含 gas、滑点、竞价。

日序列按冻结 UTC 窗口落入的所有日历日输出；起止 UTC 日标记 `covered_partial_window_edge`，中间日标记 `covered`。报告事件数、gross、前三个贡献日占链总 gross、清算人数量与地址事件集中度、txIndex 分布。价格缺失的事件 gross 为 UNKNOWN；未请求/未终页的链是未覆盖，绝不补零。Base 2026-10-08 15:00–18:00Z 与 ETH 2026-08-25 PT-reUSD 为优先核验候选，须回到逐事件 raw 响应判定。

阶段1不是本次通过项。自包含 nextspec：选至少三个独立清算波；对每个触发原事件逐块回放 δ=1/2/3，记录块内事件时序、目标仓位状态、该块剩余可清算份额、当块已被他人清算份额；先验证历史状态可重建。换汇按当时 Base quoter 逐笔报价并保留失败路径，gas 按历史区块费率估算，失败交易费用单列。免费 archive 若不能提供状态、报价或失败路径，字段 UNKNOWN，不以现价代替。

阶段1仅在至少三波且赢率≥15%、推算月净额>$150 时继续；净收益为负、赢率<5%或仅单波有效即止损。阶段0不判通过。G015 只作为三档低成本研究推进候选，与经济可行性 UNKNOWN 分开。

二级阶段0有界验收附注：5tests以真实Base原页通过；76产物SHA、69采集器HTTP原body/最小pre间隔1.806817s、14链终页通过；父逐原页深核10646事件/Decimal毛额及日加总。Base10/8全日1489、15–18Z1369，与顾问快照不同不擅排除。启动前约6次schema探测未记账，其确切计数/限速UNKNOWN；69仅采集器请求数。实际数据根 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/gen/ga_morpho_wave/out（外置，非规范gen/out）；父证据规范gen/ga_morpho_wave/parent-review1/evidence.json。API查询时价毛额非历史净利；offset终页证明限本快照，稳定跨重抓/冲突未证。阶段1/三波闸门尚未完成。
