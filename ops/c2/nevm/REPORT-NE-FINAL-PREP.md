[DONE] N-E 10/14 终裁口径准备；最终数值待三个槽位齐备
- 依据：用户/一级 2026-10-13 新规；按链核算，不按单一策略或成交量门槛关闭。
- 数据：onchain-research-data/nevm/ne/proxy_t092/{2026-10-12,2026-10-13,2026-10-14}/RESULT.json 与 FINAL.json；原始 outcomeMeta/candles/USD 响应留存。
- 调度实际为 watcher PID 62104（已核实存活），CONFIG 规定每日 07:00Z；非 cron；不重启、不改系统调度。
- 10/12 RESULT：PROXY_OBSERVED，weekly_proxy_usd=22184.3574056634253229520，candles=1；这不是完整四周市场成交量，也不是我方收益。
- 旧 read_once.py/watcher.py 输出 ABANDON_PROXY 属旧 $3M 阈值；仅保留原始读数，旧标签不构成终裁、不驱动关停。
- 10/14 07:00Z 后核对三次槽位、原始响应、覆盖小时、新市场年龄、重复/缺失、价格新鲜度；不完整写 UNKNOWN，不补成 0。
- 成本账：该链专用 RPC + 专用 VPS/节点日常成本 ×365；共用且占用不大的机器记 0；新增预算未授权，不购买。
- 收益账：该链全部策略的可达年均净收益合计，分别列证据/假设；扣 gas、失败费与资本成本，避免策略重复计数。
- 成交量代理不能证明套利现金流；N-E 可达收益及与 N-D/N-C 的去重关系目前 UNKNOWN，不能用成交量 ×365 冒充利润。
- 只有已证链年化日常成本 > 全部策略年均收益之和，才可建议链级关停；成本/收益未知时保持待命或证据不足。
- 目前已知免费 API、共享机器；链成本账仍须覆盖同链其他策略，现阶段不建议关停。
- 最终交付应列：观测/收益区别、全年成本、全策略净收益区间、资金需求、监控预算/到期日及未知项。
- 不立项、不写发送/签名/部署代码、不执行资金动作。

- 12:56Z短单数字补审以 REPORT-C024-NE-PREP-ACCEPTANCE.md / NE_PREP/numbers.json 为准：两日均仅1h蜡烛，非日/周量，年均我方收益UNKNOWN；明日槽位PENDING。

- 离线预演入口已验收：NE_FINAL_REHEARSAL/final_audit.py --json；明日第三槽到达后运行，以C040/canonical为准，R2安全fixtures保留，无删除收尾。原watcher FINAL旧proxy标签不作新终裁。
