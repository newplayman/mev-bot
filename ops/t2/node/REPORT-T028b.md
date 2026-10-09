[DONE] T-028b 节点 locked 构建、DRY、TLS 与零发送全路径彩排通过；等主脑核对后交用户命令

候选 `d9ad85a4f6ea571de558c3ca448a3d5493faf190`，本地 clean，交付目录 `T028b-staging/compare-d9ad85a4`。按本会话主脑13:53Z明文开窗执行，节点新目录 `/data/t028_candidate_t028b_d9ad85a4f6ea_20261008T135052Z`，源码包SHA `a074ef9dd1279922190fd9ae7580e965efe7ebcc0a54c5a2b41a983cff7b210f`；所有源码、target、cargo-home、tmp和产物在/data，nice19/jobs2，P4/磁盘/冲突进程及runtime SHA护栏保留。未启动用户helper、未读真实signer.key、未发交易、未部署或动生产进程。

实际最终命令原件 `T028b-logs/node-recheck.log`（exit0，SHA `aa8fe75ccd1f0f0c0eb1a697acc75566cc9745b4918f7a50561c4ecc2855ff5f`）：

```text
cargo build --offline --release --locked --jobs 2 --manifest-path <stage>/source/rh-lprobe-compare-d9ad85a4f6ea/rh_lprobe/Cargo.toml --bin rh-lprobe-compare
Finished release profile [optimized] in 13.51s
binary SHA256 2722dd74545051f3e684ad1434f22425e6cb9f99f84d78573ecdfbcac22efc10
DRY_PLAN: transactions=30, L/R/Rp=10/10/10, key_read=false, network=false, worst_case_fee_wei=78000000000000
TLS_SMOKE: ok=true, HTTP=200, node_chain_id=4663, send_probe_HTTP=200, send_probe_error_code=-32000, kind=decode_error, key_read=false, transactions_sent=0
REHEARSE_OFFLINE: complete=true, prepared=validated=intents=30, L/R/Rp=10/10/10, send_calls=0
selected_gas L=27087 R=27087 Rp=39450; tx_gas_metadata逐笔一致且<=50000
T028B_NODE_RECHECK_COMPLETE commit=d9ad85a4f6ea571de558c3ca448a3d5493faf190
```

三项CLI和独立彩排验证处于同一 `set -euo pipefail` 闸门；整门实得exit0。新彩排原件 `<stage>/rehearsal-recheck.jsonl` 和 `rehearsal-recheck.intent.jsonl`，30唯一hash、trial/intent集合相等；构造/签名/预发送校验/持久化intent与live共用，发送边界前停。不把synthetic gas估计当真实网络估算，也不把0计数当抓包证据；实际TLS零交易探测与离线彩排各有独立边界。

最终进程原件 `T028b-logs/node-final-processes.json`（根复核时间2026-10-08T14:08:08Z）：`processes=[]`、`conflict_count=0`，未见rh-engine、bridge和脚本识别的影子进程。本次节点门无剩余构建/发送工具作业。磁盘原件 `node-build-progress.json`：根62.906%、data64.010%。T017既有只读resident未启停；T026税RPC尚未启动，当前T028用户窗口不引入税缓存负载。

过程异常如实保留：首轮SSH在输出回传阶段挂起，原 `node-gate-attempt2.log` 未收到最终退出码，不能按已生成文件判全门PASS。节点13:54Z已生成二进制和彩排文件，后续只读核本次作业已无进程；只关闭本地自有SSH客户端，旧日志保留且exit255。随后在同一冻结source/target复核locked构建、DRY、TLS，并用新文件做彩排，实际exit0。**完整回报未达到原≤10min墙钟目标**（等待SSH回传超时），没有据此隐去耗时或标首轮成功；最终复核编译13.51s，节点未遗留作业。原彩排文件不覆盖。

主脑核对该输出后再交用户新版命令；根没有提前交命令或运行用户helper。配置30笔/四guard/fee硬帽不改，旧442c命令仍不再交付。更新：2026-10-08T14:10:56.837899+00:00

---
以下历史报告保留，不代表当前状态：

[BLOCKED] T-028b 本地验收已收；按主脑13:20Z安排等待约14:20Z明文开窗

主脑已安排节点门排在T025影子结束后；收到--tmux明文开窗才执行locked构建、DRY、TLS、零发送彩排（预算<=10min）并贴实际输出，主脑核对后才交用户命令。期间不反复预检，不停止影子。

[BLOCKED] T-028b 修复与本地全路径彩排通过；节点门被T025影子424486拒绝，等待一级让路

结论：根因已确认并修复，候选r20/rust-t028b-final commit d9ad85a4f6ea571de558c3ca448a3d5493faf190，SHA存在、status clean。旧442c签名按臂gas估算27087/39450，但固定config验证按50000，前置及发送内部二次校验均触发拒绝。新compare selected-gas validator要求选定gas与交易元数据及raw精确一致且不超过配置与编译上限；其余self/value0/data/chain/nonce/fee/hash/raw_hex与签名恢复约束保留。旧verify_probe_for_config固定配置gas语义保留，普通广播入口未放宽；compare三臂通过狭窄shared validators。生产sender/connection/Permit与真实key-loader未改。

Live与rehearse共用prepare_compare_trial、validate_prepared_compare_trial和write_durable_intent；R/Rp内部dispatch wrapper二次调用同一selected-gas/raw/endpoint检查，L在pinned send_compare_raw前同样验证。--rehearse-offline进程内OS RNG新临时密钥、Zeroizing临时缓冲、仅lprobe feature开放构造，不读取真实signer/secret/armed值、不建Sender/EndpointClient/RPC/feed，不伪造SendAuthorization。30次随机交错synthetic trial写独占新output与intent、实际prepare/validate/intent计数与三臂数满足才complete。发送边界计数只在真实live三条dispatch调用增加；彩排无dispatch，counter实读为0。网络/TLS/feed/实时nonce/余额/live授权明确not_performed，不声称已验证。

根实际验证：parent-all-targets-tests.log exit0（53lib+19integration=72passed，1live-only ignored），parent-clippy.log exit0；data/to篡改、gas metadata/配置上限/硬帽/hash/nonce/fee负例均在全套中通过。根直接用正式配置执行默认DRY与--rehearse-offline各exit0，parent-rehearsal.jsonl/intent实际各30行、10/臂、30唯一hash一一对应、选定gas与metadata一致<=50000、summary send_calls0；parent-final-verification.json记录复核。三级release与signer lprobe clippy实际日志拷贝worker-final/，未以worker判词替代根复算。

冻结交付T028b-staging/compare-d9ad85a4，源码包28972400bytes、SHA a074ef9dd1279922190fd9ae7580e965efe7ebcc0a54c5a2b41a983cff7b210f；helper SHA74bc73f11362a998d612f5594276a35c98eef068cca46baf9f898eca1085c6d6。旧包与旧helper保留，新helper pin d9ad85a4，在live TLS/observer启动之前先强制--rehearse-offline；bash-n0，root未运行用户helper任何路径。配置三臂各10/总30、fee上界7.8e13 wei及原guard不改。PROTOCOL_CN.md已按本会话T028b要求追加“节点发送工具彩排”强制规则。

节点当前门：node-stage.log首个只读process_details预检exit78，conflict_count1。rh-engine PID424486，cwd /data/t025_baseline800_tool_v5_after_AB_20261008T1305Z，mode shadow/block-final/duration4300，etime522.08s；关联profit_decay.py PID424517，cwd同目录/duration3660/etime519.07s。完整脱敏argv均在原件；bridge0。尚未创建节点目录、上传、构建或RPC/彩排；未停止任何影子/服务。根已请求一级安排让路，elapsed自然到期不视作授权停止。下一步窗口可用时新/data目录nice19/jobs2 locked→DRY→TLS→offline rehearsal，独立核30trial/intent/各10/send0，全部实际0并重新列进程现状后才交付用户一行命令。当前不交付新版发送命令，不将旧d9本地彩排称作Node通过。

原第二次用户现场已实际只读核：run/intent0bytes，未从节点读取任何真实密钥；Python153.691s writer_queue_overflow/dropped1及watchdog deadline单独报告，禁止把其UNKNOWN覆盖包装成功。原件failed-run-readonly.json。这不是本次gas拒绝根因，既有observer预算不放宽。T026按12:27Z本会话指令继续等待明确“T-028 窗口结束”，不得从目录after_AB命名推定结束。

更新时间：2026-10-08T13:16:58.238343+00:00

---
历史进展保留：
[BLOCKED] T-028b 修复与零发送全路径彩排进行中，旧用户命令暂停交付

已读INBOX12:50Z：442c038b用户第二次运行首笔签名后形状拒绝，未发交易，nonce231，run/intent为空（主脑证据，待只读文件核实）。根本地源码确认：compare508按臂选择gas_r/gas_rp，ab1086/1110使用config.gas_limit精确校验；R/Rp发送函数二次校验复用同一错误。旧DRY只列计划、TLS仅空字节/读状态，不覆盖签名后形状，因此已完成门不能代表用户全路径可运行。此前T028工具门验收原件保留，旧命令暂不可再交付。

AGY gemini-3.8-flash-medium Mac isolated ownWT wt-t028b-rehearse、branchr20/rust-t028b-rehearse，base442c038b实施；spec T028b-specs/fix-rehearse.md。首次CLI参数300缺单位exit2，仅参数错误已更正300s，并非一次实现失败；运行log T028b-logs/agy-attempt1-run.log。修复要求选定臂gas与签名raw精确一致、<=配置与硬帽，三臂及发送函数二次验证一致，其他字段/STOP/P4/nonce/fee不放宽。新增--rehearse-offline使用进程内随机一次性密钥，无真实signer/key/secret读取、无network；沿共享live准备/全部发送前形状检查/intent路径，30笔10各，在dispatch前停，实际计数输出。

下一验收：根全测/clippy、共享路径和零network核查；新包与helperpin及强制用户命令前彩排；节点locked/DRY/TLS/rehearse实际全0+进程清单后再交付新版用户命令。按用户授权只做synthetic测试签名，不发交易、不部署。T026保持窗口内禁止RPC，等待主脑明确窗口结束。

更新时间：2026-10-08T12:47:25.035812+00:00

12:58Z：AGY两实际300s实现尝试均timeout partial、无代码/测试/commit，按协议转Codex Luna在新wt-t028b-final（r20/rust-t028b-final）实施。根已实际读取第二次用户运行文件：run与intent均0bytes；Python collector153.691s触发writer_queue_overflow，dropped1、bytes33462966；watchdog experiment_deadline150s。独立采集覆盖限制不与gas错误混为一谈、不放宽原budget。原件T028b-logs/failed-run-readonly.json；候选共享路径审计清单PRESEND_AUDIT_CN.md。

独立最终只读复核 FINAL_PRESEND_AUDIT_CN.md 已核SHA/status/callgraph，无blocking finding，SHA256 d4cc7aa19867f75cb056bbea180c879b049062c68f470d7a8ce1d16cc974e988。发送计数限制：offline代码路径从不invoke dispatch counter，零发送证明同时依赖静态无client/无dispatch调用图；计数边界单测实际invoke1返回1，不能把offline0称作网络抓包证明。此处不影响gas修复/节点彩排验收边界。
