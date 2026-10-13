[ESCALATE] R4已提交冻结且第一轮只读预飞PASS；同SHA≥65min二次定时已挂。S0 P0首轮因预算实反例退回high，尚未恢复。

1. 依一级18:45Z裁决（INBOX16:27Z更正其实际时间约16:25Z），R4提交bd6ce236；sender SHA822fd1382e827f3ad00e0e2e9adeb9f6240e025d2da8f7fcd661b65e8fe24dd6。二级101/15.530s/OK/exit0，四SHA/blob相等。
2. archive SKIP逐项说明见REPORT-S1-SMOKE-EXEC-R4-ACCEPT.md：测试中SKIP是mock反例；历史50293052/stateOverride/空calldata属于另一场景，不声称通用run_all通过。本次scope必要a/b/c/d与当前链上健康早退技术闸全真验，无SKIP冒称PASS。
3. 第一轮actual UTC16:34:40.411完成，block52559953/nonce1/1/钱包$50.2961/selector0xddeb79ba/GPO上界13453042764wei，未签发。45allowance=0/9 contract token余额=0、codehash/source/owner/停机PASS。
4. 原250池52起，本轮73，累计125/剩125；125PRE+125UPDATE+125raw hash全相等/全200、min本轮PRE1.004809s/key2=0。stage-check/first.audit.json与remote-first保存真实证据；生产config SHA95628b0c…保持LIVE=false/$4低值，未改生产sender。
5. second同SHA定时器12997 PPID1，due2026-10-13T17:39:41Z，时间基于第一次完成+3900s，代码/依赖/配置/registry/artifact/proof都钉stage-check/r4-frozen.json SHA5a7933f1…；出口自动notify。两次都PASS后才写冒烟原文ESCALATE，当前没有原文放行/没有冒烟交易。
6. S0 medium91512/guard92223退出：43test输出OK但二级真实对象实反例limit1→实际2/row1/hour1；坏hourly JSON后仍请求成功；实际403 GateTrip exit3/offset0/noUNKNOWN，600s同仓风险仍在。新test还含rmtree，未重复跑删除路径。REPORT-S0-P0-PROGRESS-ACCEPT.md REJECT-1。
7. 按medium首失败允许升agy gemini-3.8-flash-high，R2 PID15740/guard16203 PPID1，deadline17:15Z；只修同P0物理预算/跨暂停同仓续费/损坏账failclosed/403终结/禁止删除。生产2133741仍无替代，不部署此失败版，原16:12Z S0管线预授权仍有效，修验后按start_pipeline恢复，不含S1 sender。
8. S0旧已提交EOF130672/338行批处理历史未完成仍UNKNOWN，不回退offset。初恢复保守窗口16:46:40Z不绕。observer2684789新机主/U26D599177备，不再吞吐优化；shadow908277不碰。
