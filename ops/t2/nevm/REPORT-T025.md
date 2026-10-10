[DONE] N015-HYPERCORE medium验收失败；已实派high接续
时间：2026-10-10T20:58:02.042217+00:00；medium rc0≠验收通过，源895daedef，未合入代码或报告数字。
实际tail -65/rg检查：三候选gross/gas/signer为静态字面量，未从receipt解析；top1与FOMO倍数写死。
原始缓存3笔仅Swap日志可匹配，无receipt/transaction/Transfer缓存；A投入/回收/中间dust/费用不能核实。
其他问题：连续151尾块非uniform样本；tip0无证、同actor失败缺失，程序专有所有权/块首垄断未证。
失败证据：N015/HYPERCORE/T2-MEDIUM-FAIL.json、T2-MEDIUM-CHECK.log；不采信worker自判。
按v2从medium失败一次升级flash-high一次，独立45minrunner和shell退出守护，规格附实际失败、要求缓存raw并逐笔离线重算。
派工：N015/HYPERCORE/HIGH/DISPATCH.json、SPEC.md；执行器同独立worktree，只改本链自有文件，medium旧源保留。
其余Aptos/TON/Tron/Cosmos/NEAR五个executor PID已kill0核实运行；加high共6个，不闲置；不新增收费/账号/key/交易。
后续退出通知15min内验收；若high不可用按v2再升luna medium，不把spec歧义/小返修当失败。
