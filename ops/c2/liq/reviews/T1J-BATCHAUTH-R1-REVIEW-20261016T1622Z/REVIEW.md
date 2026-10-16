# T1J 审批量授权草稿 R1（26e2bb1f，2026-10-16T16:22Z）——**REVISE（5 处），框架 ACCEPT**

框架合格：20 次上限、单笔/日/累计/底线、R2 熔断（连续 10 / 日回滚帽 / status1 净亏 / UNKNOWN）、N+1 只收紧、minProfit 不降、5 项前置、收尾核对。必须修改：

1. **当日 proof 授权**：显式授权"自 2026-10-17 起每个 UTC 日按既有审定程序（native_ledger_rebuild 8a1a4523 → NativeWeiLedger.apply_daily_proof）在持锁下追加一次当日 daily_proof 事件，经一级只读核原件后使用"。否则第 4 项前置会要求用户再贴一次。
2. **arb 扩展账本授权**：显式授权在持生产钱包锁下创建一次 rh-arb-extension-ledger/v1 genesis（绑定 native 账本 SHA 与 attempt history），并按最终 sender 记录 reserve / signed / submit / settled / unknown / stop 事件；不得另建空账本或清 UNKNOWN。
3. **自动运行与时限**：授权 t2 启动最终 sender，在窗口内按影子实时候选自动逐笔尝试，直至 20 次 / 任一帽 / 熔断 / STOP / 2026-10-18T00:00:00Z（先到为准），期间不需逐笔贴原文；进程退出不自动重启。
4. **本轮探针 = 0**：删除"零值自转账探针 20 笔"（与原设计早退调用不符，且该路径未审）；本轮只做 ≤20 笔真实套利。
5. **日帽固定 wei**：日 gas 帽固定 500000000000000 wei（5e14，按 ETH≈$2,500 约 $1.25），删除"$2 折算 / FX 材料"依赖（ETH < $4,000 时 5e14 ≤ $2）；仍取 min(5e14, R2 日帽 1e15)。回滚日帽 3.9e14 ≤ 日帽，保留。

其余保留。改后交 R2 草稿 SHA；前置齐后一级再做终审，交用户本人贴。

## 2026-10-16T16:29Z R2（183a3b49）复核：**措辞 ACCEPT**
5 处修订全部落实（探针 0 / 日帽固定 5e14 / 扩展账本 genesis + 事件且禁空账本、禁清 UNKNOWN、禁重置累计 / 自动逐笔至 20 次·帽·熔断·STOP·2026-10-18T00Z 先到为准，不自动重启 / 每日 daily_proof 经冻结 8a1a4523 + apply_daily_proof）。FINAL-BINDINGS 与 readonly / live 命令待前置齐后填实，再做逐 SHA 终审，之后交用户本人贴。
**排雷**：apply_daily_proof 会校验 previous_proof_sha256 = 账本最后一份 proof；下午出现的前驱不符（ab33 vs 60ad）若在 00Z 重现，会卡住首单。要求 c2 **现在**就在真实 11 行副本（b1a09072）上离线演练 10/17 rebuild → apply_daily_proof（合成或现时输入），确认前驱链兼容；若不兼容，立即报一级，不改冻结程序。
