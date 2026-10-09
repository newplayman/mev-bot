[DONE] 收工交接 — t2-feed / W-3LEG / T-010W

核验时间2026-10-09 03:32:14Z。替代旧HANDOFF作为本线当前入口；历史报告与原始证据保留。用户03:31Z收工：nitro已于03:30Z停，节点即将关机、/data会清空、根盘保留（以上来自最新INBOX，父未连接节点复核）。官方feed封禁预计至10/15 14:33Z是主脑通知，不构成自动恢复授权。本线停止工作，不自提、不派三级、不重启服务、不push；待用户/主脑恢复通知。

本线目标是三腿环路接入引擎，支持真实状态精确报价与影子成交模拟。feed直读原线保持PAUSED_UNPROVEN，不能写成热态路线已证伪。未进行真实交易或部署，不据此声明资金/账户零敞口（本线不核账户）。

已完成结论及证据：

- 当前汇总 ops/t2/feed/REPORT-T010W.md；最终节流验收 T010W-logs/THROTTLE_G16_G18_FINAL_ACCEPT_20261009T024947Z_CN.md。
- 标准V2有限子集前向窗口10/8 22:33:18–23:04:07Z：30个qB→qB1 closeout、qB1正毛利0/120，不能证明广义三腿无机会。1849.464s为有效观察前缀，终止缺口保留，不称全窗无缺口。该段在10/9 00:16Z feed断线前；之后DELAYED_FEED样本不得与它或旧NET合并。逐案/原RPC/计时限制均在REPORT。
- 对手三腿历史6640交易/2957池集合；UniV4³最多2218，精确top3池集合321/295/81，公共池0e44ed…+91e982…，第三边24107d…/3b0cbf…/efcec3…。G7 RANKING_FINAL_VERIFIED.json SHA457f4622aa2fe1efa2262aceb0ebcf2e39637218a8a525d6a8960b4d2d4628a3，历史PoolKey5/5 Keccak验证，非当前状态认证。
- G18已实现Rust历史V4 registry→触及池闭包→CLI，V4 bytes32与native0类型保留，未知池失败关闭、create_new拒覆盖。源码29526cdf7801f3bf222a928a925c2f6a17b9d438。三级报告697/697 receipt-conditioned拓扑可达，P50 218166ns/P99 594125ns；父只一次SHA/status/rg抽查，没有追加独立批量统计。该数字不是我方前向同块/qb1发现率，也不是报价/成交/利润。canonical discovery UNKNOWN，qualified quote0/NOT_READY。证据 g18-rust-discovery-replay/REPORT_CN.md与raw CLI/tests/逐笔输出。
- G15用户批准一次5请求30s，实际01:34:01–01:34:05Z完成5/5、exit0。raw SHA2e014da2ce95667eacd9c9c7ae8f996cd1ba6f12522b9874b8787031ef99479d，Mac已存。Manager response24009bytes SHA6eb21c69298b064e37fcf8089a941ae096fe08c0f179b2d399567aef1b10585b；StateView3531bytes SHA60cd24035661345b74c14895a641420f2598f910e376fb3f115bbd6bf504c8c0。采集没有raw_request，outer字段只PRODUCER_DECLARED，请求对象/目标/EIP1898绑定UNKNOWN。G16旧“绑定已核”拒收，正确裁决 g16-luna-binding-correction/REPORT_CN.md：MISSING_REQUEST_EVIDENCE、response-only字节观察，source/ABI/layout UNATTESTED，quote0/NO_GO。原5次授权已消耗，不能重跑。
- G9 V4/nativeETH执行合约差异设计仅草案供主脑复审，g9-v4-executor-spec-corrected/SPEC-V4-THREELEG-EXECUTOR-DELTA_FINAL_CN.md SHA506e27ad3fad36e568ccd25d60f9caee0082d35dea0cee148b80098db81f9242；未实现/部署，gasUNKNOWN，callback/reentrancy/清算语义仍需审阅。
- 原feed线T008准确37/37、冷态RPC NET中位约−4.1s；T009有效窗未达到25min，测量受阻未证伪，REPORT-T009.md及LINE_SUMMARY_CN.md为入口，不自动恢复。

在途：无。本线最后AGY PTY90320已实际exit0；G16 luna-high已completed。未杀任何在跑执行员；不再派新任务。

恢复后优先事项（现在不执行）：

1. 主脑统一push本地分支、复核存档未验收改动；不要把shutdown存档提交当验证过的功能修复。节点恢复/官方feed放行由主脑决定，本线不自行重启或绕过403。
2. 修capture transport实际发送处保存rawrequest bytes/ID/outcome，准备受限StateView getter probe。仅离线准备可在恢复工作指令后做；节点执行需新的具体请求数/地址/窗口批准，G15旧授权不可复用。
3. 认证当前Manager/StateView来源、ABI/layout与同hash状态，真实liquidity/ticks/currentfee/税状态齐后接精确V4报价链；缺状态保持failclosed/quote0。不得把selector存在或历史PoolKey当当前可成交证明。
4. 真实状态影子报价/成交率/grossh按新节点窗口采样，feed regime单列，避免用receipt-conditioned历史回放代替前向发现。执行合约由三级实现、主脑复审，不自动部署或发送。

关键分支、完整SHA、push状态（本次未fetch/push；无upstream不等于证实从未push）：

|分支|本地HEAD|upstream|push证据边界|
|---|---|---|---|
|r20/feed-observe|bd66623a79fb2ec7d8c1096adda616aba3cbb04c|origin/r20/feed-observe|origin缓存含该提交，远端未联网确认|
|r20/feed-order|50d73c86c5bc042217a78b1643cb5bb07884e176|origin/r20/feed-order|origin缓存含该提交，远端未联网确认|
|r20/feed-stage0|f6049ee896268117faacf387689c0b28207afbf1|origin/r20/feed-stage0|origin缓存含该提交，远端未联网确认|
|r20/feed-stage1|db2db13d51e569592d3fb5126c634df93f95e254|无 upstream|origin缓存含该提交，远端未联网确认|
|r20/feed-t008-closeout-a|fe43b3b57208b7e1e6d255081b1f2ff64ee278ef|无 upstream|origin缓存含该提交，远端未联网确认|
|r20/feed-t008-closeout-b|fe43b3b57208b7e1e6d255081b1f2ff64ee278ef|无 upstream|origin缓存含该提交，远端未联网确认|
|r20/feed-t008-closeout-c|fe43b3b57208b7e1e6d255081b1f2ff64ee278ef|无 upstream|origin缓存含该提交，远端未联网确认|
|r20/feed-t009-a|95af98b99ed3be9b6d340b5d2ed6578ec0c4000b|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-t009-a3|30644e2ec588c91fc1db6562e34764b8897cf6b0|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-t009-b|0b947621095d2a27dca68ef8ebd7749cb6ddf13d|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-t009-b2|04aa0088e5e4a7712542ca2350eea114e8aee581|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-t009-b3|438cc7a71d1b90c2658f528e9a67386af3db9959|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-t009-c|e2da33f0f9b22a983f3878be362f8609f5a44f40|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-t009-c3|279dde9601a6fbdd177579234ba7393cf490ebaa|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-t009-finalguard-b|a8f0f2536be04810c3938b6e6f244ea28b59d24c|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-t009-finalguard-c|0886c15b9528ba9e8e60ddca968e5e527fc21209|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-w3leg-bverify|0cfff32e27c7c1388450588c0772bbbb0f055f4f|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-w3leg-bverify-sha-pin-only|5b672d9b01498723bba6aeab63c251a57c055625|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-w3leg-cli-fix|22da7d832d025df6fa8a5f03a7eea5002268493a|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-w3leg-design|2c4e8ee9d1cef7471955c529c51a96c1f19b46ad|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-w3leg-engine|7ead458bcfd1d7ca345fdeba8f40d45bda9d91af|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-w3leg-head-order|a1c01448f0f6a66caafda38795657b17add8a4c3|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-w3leg-int|a05c7e4d94485c565dbd8df04f425bf64c6c5952|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-w3leg-node-prep|59fb72d524f72a012d29f567dd3ad0184fcbbb76|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-w3leg-ramses-quote|9105cc300829ea5b5466eb25cf7ed729ff8dde41|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-w3leg-replay|c914a8021cf0c12ee4ec95f10f86383a2ec558c3|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-w3leg-runtime-fix|69e8cdf1beb548f40a38179de73115d85b61f1fc|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-w3leg-safe|f65ed889f68b704ad4f6dc3db19c463fcb9dc2ad|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-w3leg-sampling-prep|51cc0df5d0c68b58891f501cfc7f3afa9d6c8559|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-w3leg-state|b380ff97ed9fd630f9eb1e6877a5b820b4027243|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|
|r20/feed-w3leg-v4-wire|29526cdf7801f3bf222a928a925c2f6a17b9d438|无 upstream|origin缓存未见，远端UNKNOWN；本轮未push|


所有本线r20/feed-*登记工作树收尾status均clean。六处存档新增commit见T010W-logs/SHUTDOWN_LOCAL_COMMITS_20261009_CN.log；四处旧T009源码仅保存未完成状态，不测试/不合主线；head-order仅存报告与pytest链接（不保证链接目标可重建）；safe仅存stage4日志。当前W3LEG主源码int收尾前8ba5be924d83587bbfca26faabd62432f77d1f4f，V4主源码29526cdf…未变；交接副本随后在int分支单独docs commit，实际SHA另记本入口末尾。

节点依赖与关机数据风险：

|节点路径/服务|作用与关机影响|Mac副本状态|
|---|---|---|
|/data/t025_shadow_v1_inputs/pool_whitelist.json|曾被V2只读影子stdin引用；关机/data清空后不能继续用|原路径完整字节副本未核实，UNKNOWN；历史采集/CASE与输入准备产物已在T010W-logs，不等同原文件完整备份|
|/data/census_work/P4_WINDOW|跨线互斥门，清空后丢失不代表以后获准运行|无需复制门作为有效授权；新窗口须重新由主脑裁决|
|/data/w3leg_staging_g4及G4R逐次唯一staging目录|旧Linux构建/暂存；确切逐次UUID目录清单未本次核实，关机失去节点缓存|Mac有G4/G4R登记、builder、二进制SHA/API核验日志与相关产物；不声称整个节点staging目录已完整镜像|
|127.0.0.1:8547/8548 nitro|来源RPC/WS；已由主脑停，不可继续补采|G15 raw全部在g15-approved-source-capture/raw_stdout.jsonl；T009三段gz/launcher在T009-capture/，可离线读取|
|旧feed采集/预状态/历史节点helper与原始源日志路径|历史REPORT-T002–T009引用；本次不访问节点核全盘|Mac报告/T009-capture/T009-logs/T006-logs等留存；未列出的节点独占源数据备份完整性UNKNOWN，不把报告等同完整原数据|

T010W前向原流位于Mac T010W-logs/g2-window-runtime/与g2-window-runtime-retry/segments，最终窗口其他segment路径以REPORT-T010W引用为准；本次未全量散列重验。Mac历史路径不是/data挂载；关机不影响这些已留存文件。未新增SSH/节点拷贝，不承诺UNKNOWN路径获备份。

Mac构建与证据根：

- artifact根 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts（非Git；不新建repo，文件已外置盘存档）。本线全部REPORT/TASKS/HANDOFF/原stdout在此。
- source worktrees均见上述分支映射，主树wt-feed-w3leg-int，V4 wt-feed-w3leg-v4-wire，Ramses wt-feed-w3leg-ramses-quote；实际路径清单SHUTDOWN_BRANCH_STATUS_20261009_CN.log。
- 唯一共享CARGO_TARGET_DIR=/Volumes/My Passport/Local-Migrations/codex-t2/cargo-target-feed；G18三级最后实报877MB，父未收工重跑du。历史错误目录mev-bot-work-20261004/codex-t2/cargo-target-feed约814M仍保留，无删除。
- TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/tmp；PYTHONPYCACHEPREFIX=/Volumes/My Passport/Local-Migrations/codex-t2/pycache-feed。禁新建target-*，日志/样本保留，不在Mac主盘写大文件。

纪律：用户收工/停机高于历史窗口授权，交接不构成继续工作的授权。没有production/node启停、资金/钱包/私钥/签名/桥/LIVE_STOP/RH_LIVE_ARMED或~/rh操作。推送由主脑统一安排。

交接副本本地提交：r20/feed-w3leg-int a05c7e4d94485c565dbd8df04f425bf64c6c5952，未push；Git副本正文表格为提交前核验SHA，此行记录提交后HEAD。
