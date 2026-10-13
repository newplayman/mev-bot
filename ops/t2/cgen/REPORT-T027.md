[DONE] 最新裁决已落地派活：P0 S0修复与S1 R4并行；运输实验离线收尾，observer优化待命。管线恢复/冒烟授权尚未完成。

1. 一级16:12Z预授权只限S0管线修复后按start_pipeline.sh重启，不含S1 sender。一级16:13Z R4仅修费用spend API+回归；通过后直接拟授权原文ESCALATE。17:55Z战略决定Base S0/S1优先、10/17目标≥3可发送逐对对上；LIVE仍需用户同意。
2. 新机实际16:14Z核：2133741退出且无替代；candidate HB15:46:40/rpc_failure/HTTP525。observer2684789与shadow908277不碰；S0未重启、未签发。
3. 实际生产endpoint为mainnet.base.org。alerts line_no12736写的是loop_index，不是输入行号；同一大批逐仓fallback+hourly暂停。source393在处理前提交整批offset，需修复提前提交/无durable跳过记录。
4. 冻结positions_liq130672bytes/338lines，offset130672恰EOF；line_count168是旧会话计数不是338总行数。纠正此前“待读取170行”的推断：历史未完成输入需UNKNOWN记账，不倒退生产offset。
5. S0-P0-PROGRESS：agy gemini-3.8-flash-medium（独立新生产故障默认），PID91512/guard92223，均PPID1；截止10/13 17:15Z。独立WT wt-gen-s0-p0-progress-20261013，7生产相关文件冻结后起；单行≤120含失败、UNKNOWN持久/逐仓推进、525剔除免费回退、总2400不重置/429600s/≤1rps、STOP原规程。
6. S1-SMOKE-EXEC-R4：codex gpt-6-luna high（真实发送代码例外），PID92220/guard92226，均PPID1；截止10/14 02:00Z。独立WT wt-gen-s1-settlement-accounting-20261013，R3-R2四候选为基线；严格只spend API排除flag+实际settle回归，不扩其它旧残余。三级禁止网络/生产/签发。
7. DATA两个新目录s0-p0-progress-20261013、s1-smoke-exec-r4-20261013；规格ops/c2/gen/SPEC-S0-P0-PROGRESS-CN.md、SPEC-S1-SMOKE-EXEC-R4-CN.md。守护退出通知后15min内二级验收。截止预算不重置：S1原250用52，observer原2000用689。
8. STATE-RPC-TRANSPORT-BENCH59834/62649退出，二级mock重跑6/6 exit0、189calls/94markets/89oracles和payload SHA重算相等；gzip SHA不可全复现，保留附注。没有追加真实RPC，不合production，详REPORT-STATE-RPC-TRANSPORT-BENCH-ACCEPT.md。
9. 依一级16:13Z，新机主源/U26D备份持续；暂停吞吐优化与getLogs新架构，待新机lag失控再开。Mac主sync78107/备份78102/退出watch2981已核PPID1。
10. S1当前只签前静态/只读检查证据，未达到≥1真实最小交易上链的“演练通过”；R4验收后原文钉完整SHA与≥65min复验条件交一级，不启动sender。S0≥3可发送逐对对上仍缺，不制造样本。
