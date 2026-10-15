[ESCALATE] T244 agy R2 有代码但验不过；按 v3 已升 codex luna xhigh 第一尝试

时间：2026-10-15T19:21:52.810263+00:00，依据用户19:14阶梯v3。任务仍是T234 gen/非签名S0实现，不新增范围。

T241 R2 PID66753到1200秒被controller停自有树，最终确有commit a67cc9c82fe705242b1a941ef4dcd0c233f4e573、REPORT/INTERFACES/diff及6次固定driver原件；末次test-run-06真实35项/fail0/error0/skip0/网络进程deny0。非零交付，保存这些事实；不采信作者“已完成”文字。保护9路径（含基线缺失项）未变，新增diff禁删扫描0。

root实际离线反例 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t244-r2-acceptance-2wtrr0_l/COUNTEREXAMPLES.json：
1. S98→B100缺完整coverage证明，塞一条block0/异市场无关日志，使logs列表非空，就仍产1个候选。当前仅空列表检查coverage，不能证明完整重放，属原闸未修。
2. acquired_at_utc=当前+60秒、proof_hash='x'、replay_coverage='not-evidence'时schema issues=[]。future+120s容忍是作者新增未批阈值，不符合future拒与3/6/30不放宽。
3. 源码残余：S0只导入未调用registry/candidates；gen headsource实例始终enabled=False；cursor persist后直接同步drain不等于异步，物理次数仍wrapper++1且内存小时计数重启归零；历史路径也无条件max_requests=2。新“集成”测试用预填缓存/假quote，registry cache测试仅比较字符串；不能据此宣称真实闭环。原35test数不作规格完整性PASS。

按v3：本任务agy档第2次不达标（验收不过，不称零交付）→现在升档位2/model=gpt-6-luna/effort=xhigh/第1次。已实际codex exec PID93560，retained前台exec24074/独立双wake7247，20min截止自有树硬停；CLI原始头实核model gpt-6-luna、reasoning effort xhigh、provider openai。OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t244-luna-xhigh-attempt1-nt2l_pr5；控制 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t244-control-3rotsd3n。同原自有WT从a67续作，未合并主工作树。

spec明确同7业务+5指定测试，修真实proof/全重放/IRM整数/原时间/来源、opt-in gen→S0闭环、head注入、receipt物理80h耐久异步、live4/2且历史模式保留；改掉镜像或空壳测试。0真实RPC/免费API/paid/SSH/WS/key/生产启停，不触四冻结文件或t2三文件/签发，钱码仍只走t2本人授权。本线没有改agy2或mode。任务升档不放宽任何验收/资金闸。

codex本任务第1次若不达标只余同档第2次；2次不达标才ESCALATE一级派sonnet-5.5 high，不再派第三次agy。修后照既有B/C规则组织非作者审与获批真实只读窗口，未就绪不烧窗口/paid。
