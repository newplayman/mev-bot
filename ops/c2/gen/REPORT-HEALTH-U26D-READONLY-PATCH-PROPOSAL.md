[ESCALATE] health_tick U26D错路径审阅补丁已交，增删合计9行（≤10）；原脚本未改/未整段运行，等一级看后才落盘。

实际UTC 2026-10-14T01:36:23.514548+00:00。按一级要求proposal只放新DATA，原ops/c2/bin/health_tick.sh全SHA6de1629c2d1aa0ce0902d333c6eafa6e6445faf69ddccb09a9030bccdee9c3bb保持。diff4旧行→5新行，合计9；不改其它机器检测/新机observer/S0/S1/告警阈值/既有headprobe函数。
U26D行改为只读ssh u26d取独立/home/u00/mev-research/gen/c112_base_shadow/run_7d/runtime/{heartbeat,cursor,gate}.json，核当前599177 alive；不再读Mac新机run_7d副本。打印age对应cursor.updated_at，block对应真实cursor；保独立hb_age以见HB延迟，总请求数来自gate累计attempt而非陈旧HB总数。SSH超时20s/连接10s/失败明确WARN unreadable，无旧副本静默fallback；PID变化须同步此pin，不假alive。
已bash -n actualexit0，嵌入collector AST可解析；独立实际只读SSH collector exit0，正确显示cursor52575916/cursor_ts2026-10-14T01:36:23.330963+00:00/hb_ts2026-10-14T01:29:15.204321+00:00，两个时间不冒同一个。只核collector，未运行health_tick全段（其原head两请求不因验证增加）；本次0新增链RPC。原heartbeat不修改，当前U26D跟链头资格仍T064未过，不切S0。
可审原证/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/health-u26d-review-908f2c9155da4850babb056520019c50：health_tick.review.patch、health_tick.original.sh、health_tick.proposed.sh、review-summary.json、bash-n.stdout/stderr/exit、collector-readonly.stdout/stderr/exit。未git add/编辑一级owner原health_tick，不改其分支，只commit本线报告。
先交9行patch供一级审；收到批准后才原位写入，若原SHA漂移先重base新proposal再审，不拿旧整文件覆盖他人变化。继续S0medium39142代码验与新付费轨离线实现派活；Alchemy开户/提供商硬cap证据前不接入、local月18停与独立新key文件引用，禁复用key2。
