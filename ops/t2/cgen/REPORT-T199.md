[ESCALATE] T199 裁B第二轮PARTIAL收口：seq回退未fail-closed；第三轮交一级裁，另续派离线输入整理第二轮。

2026-10-15T09:53Z。独立high33101实际print超时5min/OS0；无REVIEW/RESULT/SAMPLES，不能判独审全PASS。完成通知双渠道exit[0,0]已收到，非漏醒。
- 只读源副本SHA仍2f8aa94ab81f35bd8fb62b8c4f7b09f861346df9806ade19bc19b53efde1f6f8。worker stdout实际step49：完整真实raw后加seq1旧行被ACCEPT，consumed60/remaining40/current_seq880；root在新隔离fixture复现同结果，确定坏suffix被r_seq<=base_seq静默跳过。
- 接受局部原证：独立step51实际调用冻结core _append_alert_markers，人工TEST_TRIGGER生成seq881/daily_usage_alert/50，checker仍60CU、remaining20、currentseq881；这不是当日真实告警。step53实际非20CU、无尾换行、bool序号均拒。
- worker没完成指定11项/三raw输出/startup单次stop证明；不补称已过。root短抽核真实seq878/879/880累计20/40/60各与原row相符，但不能替代缺失的完整非作者验收。
- 根证DATA/observer-ruling-b-root-acceptance-luwu54fe/ROOT-ACCEPTANCE.json含root3条row/算式/实结果和独立原tool输出；真实ledger SHA bf2c94a82cb671da0d3ab7c44b2d7d4aee2db5e0f2c75e22da30c40960；JSON capture SHA b8bfde40533aa7e11976398104ffe15c0e661f06a8671639093d40117814bef4。
- 第3轮裁决明确5行写ops/t2/cgen/T199-RULINGS-NEEDED.md：A建议≤10行业务修prefix物理边界+固定driver独立high；B保持BLOCKED不修。不自行启动第三轮，不部署/不试跑。
- 按永不空等续原已授权S1离线assembler第二质量轮：agy gemini-3.8-flash-high worker40957/supervisor40956，09:53:07Z起330s，OUT DATA/s1-crash-evidence-r2-offline-ysp9qotv；首medium3759失败升high。仅新唯一离线证据/strict canonical+新建输出+保prior限制，不输出可用生产state；指定6fixture，无discovery。独立high下一验收仍需真实执行证据。
- 0生产RPC/SSH/key/资金/真实进程启停；observer仍停/付费试跑仍须用户本人批准；R5最后209/300余91、24预算封存。冻结模块/日月帽/信封不变。
- RH慢速第一/Base第二，只本线一个agy在跑，不占RH。未以函数能import或OS0替代运行闸。

DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
