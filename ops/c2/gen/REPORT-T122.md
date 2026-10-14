[ESCALATE] T122 首次LIVE输入诊断首验REJECT-1，字段定位接受；原暂停状态未被改变。

时间2026-10-14T20:40:28.397591+00:00。T121网络重试medium22272于20:36:03 exit0，有REPORT.md/INPUTS.json/verify_bootstrap.py，无实际测试stdout/exit；先做防删与脚本内容核查，未执行其假proof。
- 接受：冻结sender5f89/crashgate19299b sourceSHA一致，sender1806要求已有生产crashstate，P7旧human3/10与逐窗ack确在源代码。
- 拒：bootstrap直接head cursor+paused=false+window_events=[]没有近60s完整Liquidate覆盖/旧锁停provenance，会跳过尚未观测窗口；没有生产初始化或启用。
- 拒：脚本只assert写死SHA长度/常量自等与重写schema接受，没读取K1fixture真hash也没调用真实consumer。其最小state PASS不能当bootstrap真PASS。
- 拒：规则常量可读就判实际状态/241覆盖可证；s1_monitor128是sender事件120s心跳，不是observer3块/6s/30s；K1四行ledger错写为fees.jsonl。6请求最低数缺timestamp范围/末尾canonical/重试界，不当完整预算PASS。
- 核用户常设原文：P7免逐窗授权，但滚动10min≤10保持；最低冷却30min不等自动解除资金/用户STOP，UNKNOWN/成交亏损仍一次停止，严禁混为无人值守自动清锁。
- 质量轮2已实际派agy flash-high worker28350/guard28349，非质量网络失败不计round；新OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-live-input-bootstrap-r2-high-88kwsw3h，7min上界/真实局部函数反例+输入矩阵，0网络/key/生产，不改钱码。
- 方案待二轮明确：state只接受真实近窗事件coverage与历史STOP/paused/UNKNOWN继承；未证就paused/UNKNOWN，不空造PASS。runtime window/sender gas/history/crashstate分离；R5余91全dry能否完成仍UNKNOWN。
原证DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-live-input-bootstrap-network1-q_a4hhak/{REPORT.md,INPUTS.json,verify_bootstrap.py,ENDED.json,ROOT-REJECT-1.md}。本批无新RPC/R5仍209/300余91；新机observer停/U26D599177原样/S0/S1不变。本线1三级不占RH。
