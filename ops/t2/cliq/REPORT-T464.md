[ESCALATE] T464 完整readonly输入已在实盘新唯一目录装配，申请T1J审新argv后由t2跑CLI。

五项闭合：
1. qual40c6a609，af881/93，18键两角色ART1c6de080b与b77ae6cb1；实盘冻结SmokeQualification.check=ACCEPT，两角色真实provenance均PASS。
2. Git对象不只两角色：共23对象（两提交及gas审核3a34f852的commit/tree/blob最小闭包），实盘hash-object逐OID一致。旧审查库/包/生产账本均未覆盖；新base内独立审查git库。
3. GAS_PLAN_NOT_READY具体根因已读原readonly-result：gas_blocker=REVIEW_ART_COMMIT_UNAVAILABLE。材料已存在且值无过期字段，6654003f保持；其GAS-BOUND-REVIEW静态审核引用3a34f852未布。现已布gas-review的原3文件+Git对象，实盘冻结verify_review_provenance PASS；原真实录制gas数据离线喂原GasPlan.evaluate PASS（gasLimit156000/cost9655776000000，仅历史数据重放，不冒称当前预飞）。
4. 当日proof文件dc3ffa65/逻辑proof7d36f1a2（10/16、nonce319、累计70145101650000）由冻结8a1a4523程序离线重建校验相等，无账本SHA/行数绑定；五legacy+daily两文件+重建程序已齐。实盘对真实六行账本副本_load及3e13最大冒烟成本evaluate PASS。重要区别：nonce恰等319时evaluate明确不应用daily_proof，保留账本完整累计；这不是准其作为nonce变化时的桥接proof。该proof previous_proof ab33225d与账本last60ad5b4d不同；如nonce变化，现有闸会拒绝，须停止另核，不假称该分支可过。当前nonce319，故不用重建，也未写daily_proof事件。00Z到期规则保持。
5. 新base /home/ubuntu/ohio_research/rh-smoke-ready-20261016T110531Z，readonly out verification/readonly-out-001 尚未创建；生产账本6行81020cf0只读复制到verification/readonly-ledger.jsonl，副本仍引用永久证据路径，_load已可重载。EXACT-COMMANDS.json两命令完整，唯一四差mode/out/ledger/lock，其余解释器/cwd/argv逐字一致；五输入SHA固定。

本轮仅布置新输入+静态库函数检查（200文件/23Git对象/0RPC），CLI未跑，key未读，生产锁未取，生产账本SHA前后81020cf0不变；未运行追加入口或任何签发。T1J审过新命令后t2再决定依原文执行readonly，本线不向t2下指令。

原件 ops/c2/liq/t464-smoke-readonly-complete-inputs-20261016T110531Z；argv046b9b73、静态实盘核结果与SHA摘要见该目录。
