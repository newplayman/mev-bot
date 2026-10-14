unattended, do not ask Proceed. 禁止rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir自动清理/覆盖重建；只追加到新路径；mkdtemp/Rust keep/into_path留存。禁宽ps/args/cmdline/environ，仅已知PID安全字段。不读密钥/AGENTS，不签发/nonce/钱包/LIVE/STOP/部署，不SSH节点/碰~/rh，不改生产/起停。
三级codex gpt-6-luna high，新范围LC-ACTUAL-RUNTIME-GUARD-ADAPTER-R1，18min，非资金写码默认agy。基准30b35766：二级根复跑20 tests PASS和JSON403反例已过；但是尚未接实际官方录制runtime。不要重复第三轮state machine修改；本单只写独立兼容adapter/stage builder/真实runtime假运输回放，零RPC/WS/SSH/部署。
真实现行录制源码快照目录 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/accelerated-20261014T0440Z/followups-0515Z/official-relay-recovery-072002Z，不是报告里猜的c020_approved_v2：
- official_hourly_disk_v3.py SHA b24cbfc3445fb55e3ce01ea559306acad3bcfa1684fa681d3e565e3f9bf1b157
- r046_runtime.py SHA 4a7f70f02214cc3f81a237e6caa1ba6b6da20eccd9a92cb44c51d6436671fcd9
- feed_conn_guard_nodel.py SHA bc641965f6ef69181c7a6e97e522b5c4f95b1a6278fe53fc8b4e719092041fba（保留temp副本的fe7策略，当前未部署fast）
原launch.stdout/switch-v3.stdout中路径是历史元数据，禁止执行它们。现目录 /home/ubuntu/ohio_research/rh-official-record-fix-20261014T073859Z/official；官方PID4030167、relay4015257只是已知历史安全快照，禁止kill。共享生产ledger ~/.feed_conn_ledger.json、锁 /home/ubuntu/ohio_research/liq-feed.lock，不是作者虚构 ~/.c2liq/feed_guard_ledger.json；只在fake复制账本测试，禁止访问真实生产路径。
1. 基于这些真实源码生成唯一新stage，采用adapter保留旧FeedConnGuard/public aliases/acquire/release/check接口、共享hostledger与flock，不另立账本/只按tag计数。字段映射从真实guard代码推导，strict schema/原lease token/pid/cross-tag重复timestamp/banned/attempt/backoff迁移保守failclosed，必须有旧真实shape golden+坏例，无清理旧lease/重置历史。
2. 将state machine 4xx/CF永久ban与raw error classification接到实际runtime调用链；runtime fake child transport回放证明首合格网络错误30s仅一次、应用ValueError不走30s、后>=300s、硬6/软4跨tag、两client单lease、不忽略4xx。fake clock替换睡眠，禁止真实connect/ws/RPC。
3. 检查wrapper lambda与runtimeguard双重4xx判定不要相互覆盖；任一路径拒绝就STOP，不授权清ban。保留小时+64MB滚动/free<10GB stop、no2GBcap、raw文件留存，禁止顺带改feed parser/spool/报价。
4. source freeze pre/post SHA、adapter+builder+fake-tests stdout/exit；扫描禁删除调用/坏budget；new stage存在就拒、别overwrite-recreate。Mac轻Python<300MB，无cargo。
5. 交REPORT-LC-ACTUAL-RUNTIME-GUARD-ADAPTER-R1.md及完整可审stage清单与离线测试证据。真实部署/采样为UNKNOWN未做；下一步独立复核后再考虑一级预授权部署，本单不申请新权限不动生产。只提交自己新增adapter/tests/stage-builder/report，旧state machine不改，若确需改报UNKNOWN附原因。

执行器来源更正：AGY原轮传输失败rc3、零产物/无diff，不算质量完成。c2-liq 1h内至少两次grpc2传输断线（M4 11:34:32、readsafe12:08:26 503、LC12:09:32 SSL EOF），按PROTOCOL用户13:52断线回退条直接codex luna high，TASKS注明agy断线回退。不是第三轮实施，不扩大范围。只做上述原范围零网络代码/测试/诊断。新任务标记 LC-ACTUAL-RUNTIME-GUARD-ADAPTER-R1-FALLBACK；报告保持原范围名并明确FALLBACK。
