[ESCALATE] T290 实时源只读重核：当前无合格observer输入，全路径真实预飞仍阻断

- 01:56:15Z新机只读SSH固定3文件(各≤1MiB)+精确已知PID；S0 pipeline3696337存活，旧observer209868不在，未做宽进程扫描/不称已排除其他未知PID。HB=2026-10-15T14:15:34.135353Z，age42041.546712s、cursor52642151/gaps9；其data_fresh=true只是旧记录字段，当前不能采信。
- 01:56:18Z U26D PID599177存活；HB=2026-10-15T23:49:47.717813Z、age7590.876695s/data_fresh=false；cursor文件01:56:16写，last52658007/自报head52659428/差1421，gaps1。证明进程在更新cursor，不证明追得上真实链头。不能把旧HB52654200当实际最新cursor。
- 两侧HB年龄均>30s，新机源旧、U26D源不合格；没有任何当前sealed head/触发/仓位闭环可供3块/6s/30s资格。actual_chain_head=UNKNOWN_NO_RPC，不推算真实lag或把unknown当0。
- 0 RPC/API/paid/账户key/生产变更；只读生产文件SHA/mtime/安全字段与精确PID输出齐，证据 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t290-current-source-readonly-vmsnpm1e/RESULT.json及READONLY-PRODUCER.py。未读秘密文件/未启服务/未连feed。
- 后续新observer运行须基于具体新源码/配置/manifest/成本/STOP/回滚审阅包另获一级批准；当前T288补epoch-round材料、T289整合审查尚在跑，不以T286离线组件PASS发起真实网络预飞或盲重启。全路径预飞先备唯一manifest/逐步预算，再按真实输入与另批窗口执行，不绕现有publicnode ban。
