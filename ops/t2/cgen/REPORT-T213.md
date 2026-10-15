[ESCALATE] T213 — T212补验收、真机全路径演练与独立high已完成；新包待用户重批

- T212作者11:15Z产物未及时接验，本轮12:46Z巡查后补验；不以作者mac SKIP冒称真机PASS。候选SHA d1539e4c79d02230bf069cb5c43e232b901a8172f1884f0888c4a1512c5bdb79，实际仅Path一行业务+新RUN_ID，基线8f及旧失败目录保留。
- 12:49:11Z root在实盘机新隔离staging执行唯一一次真实main preflight→apply，两个exit均0；5文件validate/stage、fixture gap追加、cursor+180、真实stub1434576/1434577启停均有逐步日志。15事件同sourceSHA。stub两个exit0/已无进程，真实observer匹配0。
- fixture审批/路径/head与Popen替换边界明确；head模拟1，真实公共/付费RPC均0，原账seq880/SHA不变，本次0CU/$0。生产cursor/gap完整SHA及S0 PID3696337/908277身份hash前后同；没动S0/S1/U26D/钱包。
- 作者harness有就绪竞态与UNKNOWN相等隐患，root只在新副本补READY等待/未知快照拒，原件与HARNESS-DIFF保留；controller业务源未再改。打包AST literal_eval本地失误原证保留，不是再次演练；真机演练未重跑。
- 第一非作者high93938退出0但缺REVIEW，14/14+5raw仅部分接受；最后high97365（supervisor97364）12:57:13Z退出0，14/14+5raw与书面ACCEPT齐。root数值对账通过，剔除报告8项无定义/解压措辞，不采其扩展判词。两轮已收口，不再派审。
- 原件DATA/observer-fullpath-target-once-ipmx95ee；独审DATA/observer-bundlepath-independent-r2-5psr3k94及guard，ROOT-ACCEPTANCE-T213.json可核。新包ops/c2/gen/OBSERVER-TRIAL-APPROVAL-PACKET-T213-CN.md + OBSERVER-TRIAL-REVIEW-MANIFEST-T213.json已完整落盘，含新SHA批准草稿。
- T210单次批准已经用尽，本轮未启动真实observer/未执行付费试跑。请一级审新包后交用户本人重新批准；下一次仍须重新只读核生产输入/唯一目录/额度/pause，未知不启动。日1.9M/$0.57/月10、20000CU监视阈值非原子/超调UNKNOWN沿用，未扩大S1信封或LIVE资格。
- 当前三级0，本线未占RH；原R5与24只读预算不动。真实observer保持停止。

DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
