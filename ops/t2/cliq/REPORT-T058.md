[ESCALATE] T058 c2-liq：B8计费R1/LC审计拒放行；L-B/M4部分收口并已接续限定返修（2026-10-14T11:55:51.023168+00:00）

1. 规则：已读最新PROTOCOL末节/INBOX/ROLE及HANDOFF；最新用户11:19上限4、无下限取代旧≥4。三级AGY默认；计费闸例外交luna。
2. 根独核原件目录：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/acceptance-current-20261014T115014Z，acceptance-manifest.json含源SHA/输出SHA/实际PID安全字段。
3. B8-R124-INCLUSIVE-FEE-GATE-R1 PID90929退出0；三源SHA与原final4日志一致，二级独立15 unittest PASS/0.008s、exit0。计费数学L1不重复加与缺件UNKNOWN部分接受，整体不放行。
4. 二级实际反例：原正例11请求params为空却FEE_EVIDENCE_BOUND；改992007.params且重算自SHA仍FEE_EVIDENCE_BOUND，冻结请求/父块未真正绑定。源e5fae707；原件counterexamples.json。
5. 原经济判定gross-fee≥minProfit形成额外4×fee门槛，gross=3fee+1/minProfit=3fee反例被拒；须按链上借款币余额floor≥3×fee、gross覆盖floor、net=gross-fee计算，不擅加门槛。
6. R1 Route03美元标注错误，应~0.0000131 ETH；不派route03执行器/取数。01/02/04实际费用与日频/报价误差/日净仍UNKNOWN，$20/day未通过。
7. R1代码与报告在作者独立WT存证commit f31f283ff08883ed85214c871acd18edfea89ed9，未合生产。冻11包SHA0c8eb1fa为Route01机械fixture，不能证明Route02/04。
8. B8-R124-INCLUSIVE-FEE-GATE-R2 已派luna high PID28930，因计费闸代码例外；守护28931/28933，截止12:09:59Z；限定请求/原header/hash/真实与mock边界绑定及经济单位修复，零RPC/发送。
9. B8-R01-ACTUAL-FEE-CAPTURE-R1 agy medium PID17536（wrapper17524），守护17550/17551，截止12:00:30Z；12次/8MiB/1.05s/8s，仅AMD家庭127.0.0.1:8547。授权来源二级本线只读取数预算，不是真钱授权；运行中尚无合格费用原件。
10. runtime旧SHAa9442c8d是runtime.hex文件；decoded byte SHA bade2c05，不混同。包内minProfit3/gas1为机械哨兵，只读estimate也不能据此判eligible/已付费。
11. LC审计PID82429退出0，原15PASS+独立9PASS日志已抽查，源码ffa850a5。二级复现JSON status403/status_code401/单引号400漏ban，拒绝其AUDIT-PASS与部署建议。
12. LC-CONNECTION-STATE-REPAIR-R2 已派agy flash-high PID29164（首轮质量失败唯一升档），守护29168/29169，截止12:10:00Z；只修4xx判定/持久ban接口及回归，不改生产；真实runner接线/legacy迁移未证仍UNKNOWN。
13. L-B独立原件12核心SHA核实；56PASS原日志抽查。4个可追加日志SHA变化不冒称全16一致；保留真实前缀，原预算判PASS拒收：compressed共28,221,150B、decoded17,595,632B均超过合计16MiB，已记TASKS。
14. 二级逐行base64解relay并按first seq复算：官方2000tx/28seq，中继167frame/167seq；同boot，matched28seq 88206565..88206592，relay-official线性p50=-7352.953699ms，p90=-352.533423ms，min=-15974.361908/max=5.516577。原上中位数p50=-7081.4291和离散p90=-16.5219系不同分位定义。
15. L-B仅证明此前缀seq观测记录差；完整窗/tx-hash同一性/网络 vs 消费端因果UNKNOWN。原audit的不存在*.log wc=0不是feedguard小时计数，该数UNKNOWN。
16. 原SSH安全快照约11:22Z：官方4030167/start22446922存活、累计CPU02:32:28；relay4015257/start22355442存活、CPU00:01:28；boot42a9c274。目录mtime不当last_record_age；快照不当当前持续存活证明。
17. M4 PID82433实际wrapper rc3/Remote end closed，非成功；保留3+3 Python tests PASS原件及真实prefix字段适配。新audit quote函数直接读case.expected_res，200/200两臂相等不证明报价数学/真实Rust热路径，p50数仅复制/序列化模型计时，不认<8ms报价结论。
18. M4真实池状态INPUT_MISSING，remote RPC/真实签名/29.3ms分段/全栈UNKNOWN；按两轮已证部分冻结，不为重复bench开第三轮。扫描命中76行系audit字符串匹配，无删除调用。
19. A/B前提economic_executable仍UNKNOWN，不追加投入；10/15 12Z无数据时一级按用户决定提议关节点，非二级关停权限。关前导出录制/块时对照仍待后续安排。
20. 已安全核实本线在跑：agy2（17536/29164）+luna1（28930），总3≤4；managed旧任务均completed；不凑数。剩余待验LA/LD旧报告保留NOT_READY，不据退出认完成。
21. 本轮零真实签发/零新增feed/零服务动作；受控录制仍原目录。新spec含防删/禁宽ps/唯一目录硬线，一级已t2-notify收到本轮反例摘要。
