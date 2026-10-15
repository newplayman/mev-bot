[DONE] T207 新裁scope已实际派；旧8dfa试跑批准已用尽，原生产gate只读副本就绪。

2026-10-15T10:33Z。已读一级10:29 INBOX：允许只_pause_state适配生产endpoints.*.backoff_until/total_requests、坏/缺字段fail-closed；一次非作者high+生产副本三例，0生产RPC；通过出新SHA包请用户重批，未获重新启动授权。
- medium75840 OS0，DIAG/NARROW-SCOPE/REPORT.json有交付。接受真实schema差别与源码字段映射；root核native:548 EndpointPaused阻止后续、:557 total_requests累加、:563 _post_keepalive，因此count不是epoch，计数无增在覆盖链路可约束attempt；不采“缺timestamp就不能证明0物理”的过强判词，持久化延迟与其它调用链覆盖仍需分别界定。ROOT-DIAG-ACCEPTANCE-T207保留。
- 新取生产gate只读原件：DATA/observer-native-gate-readonly-copy-8qm430co/gate.production-copy.json，6091字节/3 endpoint、SHAaf1d200140e5318cf253092db4e5a728c4a6e053311749f9cc11d2db0e25a3c6；CAPTURE.json记录原路径/时间/sha，CAPTURE-EXEC0。远程仅读文件，未改gate/读key/调用RPC。
- 唯一作者agy flash-high80492/supervisor80491，10:32:50Z起270s，OUT DATA/observer-native-pause-adapter-code-_6cq625r，CONTROL DATA/supervisor-owned-native-pause-code-j8wopmip。重要暂停闸纯读适配用agy，非签发/真实部署代码修改；AST应只有_pause_state变，其余常量/CLI/apply/monitor/账/5模块不动。
- 三例明确只有1生产原件及派生TEST_FIXTURE：原copy无backoff、派生未来backoff/计数变化、缺失或坏字段。native计数和host时间戳分开跟踪，未知不当未暂停；缺文件/JSON/NaN/Inf/bool均拒，不能修生产文件伪造schema。作者一次指定3方法后交非作者high，不自动循环。
- controller8dfa原14/14仍属旧源离线证据，新源待产出/验收；新包须钉新SHA与差异、同样max20000/日1.9M CU/$0.57/月$10和监视阈值非原子风险，不复用用户旧批准。head真实timestamp未知仍记录，不在scope暗加RPC或放宽6s。
- 0生产RPC/新增CU/$0，observer停/无新生产PID、cursor/gaps不动，S0/S1/钱包不动；R5最后209余91/24封存。本线单槽，不占RH。

DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
