禁止rm/unlink/rmtree/os.remove/TempDir Drop/TemporaryDirectory/os.replace/Delete File/覆盖重建；新产物仅新唯一路径，mkdtemp只建不删。禁宽ps/args/cmdline/environ/pgrep，只已知PID安全字段。0生产key/钱包锁/真实签名/广播/部署/服务操作/节点操作。禁止再次codex/agy/子模型转派。
用户一级T1I07:39明确令：T386余21项拆D1–D4，codex gpt-6-luna effort xhigh各重新计次；你是D1第1次。单项两次不达标停报一级，不再升Claude。**非作者A类独审由一级只读做，你只交代码与真实输出，不自判独审ACCEPT。**
ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t402-d1-semantic-20261016T074850Z/evidence-20261016T074850Z
AMDROOT=/data2/liq-g2-d1-semantic-20261016T074850Z
CTRL=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t402-d1-semantic-20261016T074850Z
计划 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t402-stage-d-narrow-plan-20261016T074850Z/D1-D4-PLAN.json；D2-D4当前未派，禁止你顺手一口气补21项。同g2_stage_d.rs只有你可写新候选，原冻结ROOT只读，不写他人分支。
所有编译/bench在AMD ssh d3-111-claude的/data2新ROOT，nice10/-j2/<=4GiB，新磁盘<=8GiB，Mac只轻量<300MiB；禁止实盘/node编译/诊断；0AF_INET外连，仅127.0.0.1本机TLS假服务与合成key。环境无key值写日志。全signed tx只能内存独立解码，不落盘；报告公开字段/hash/计数而非签名原文/私钥。
BASE冻结T386：
/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t386-staged-luna-r2-20261016T064719Z/evidence-20261016T064719Z/candidate-v7/worktree
AMD /data2/liq-g2-staged-luna-r2-20261016T064719Z （先受限rg --files定位candidate-v7/worktree；必要只复制Mac上源到新AMDROOT，不复制targets/generatedkeys/ACK原件）。
g2_stage_d.rs SHA1faffd33f53020089dd0f762d00eb01a8e72eef8326c6d0405ba65b4c73c1726；g2_stage_a_runtime.rs原语6562f4314c909bb81148df8d350230d90efe18578d7d4e040e55eb65a8472b14；Cargo.lock基线ba1c1886ff26cbe40c5ffc26a900f516f043e49ff86f3e4427f992610d9df631。先全源清单/sha核；若不同先说明实际版本，不随意切回v6/R8。
原交付README在evidence/ops/t2/cliq/REPORT-T001.md，已交11模块/8typed负例/1000TLS样本，但没有合约语义。已审源码原语不改，新增semantic层明确diff，保留private VerifiedSignedTx/gate+额度令牌/恰1fdatasync/STOP/no-retry/no-fallback。链4663/value0/wei帽与窗口10/21 19:38:20不改。
D1**唯一目标G01**：verify_signed_tx在原RLP/sign/recover/chain/nonce/to/value/gas/fee/accessList/calldata字节之后，核executeArbN selector与ABI结构/route各腿/amount/minProfit/maxBlock/deadline等字段和授权candidate语义相同，不能只hash任意Vec。必须拒selector错/ABI越界/非canonical offset/尾部未授权数据/腿数越界/错误poolKey/amount/minProfit/maxBlock/deadline/sqrtLimit/minOut/方向或token链不闭合等篡改；允许按冻结合约规格裁剪支持集并显式拒未知，不凭routeid字符串宣称已绑定。不得用“模组无golden”回避：golden来源下段已给，先取真实calldata与decoder逐字节往返。
golden与冻结encoder来源：
1. v31c冻结 src /data2/liq-g2-stagec-v31-universe-20261016T0324Z/src-copy/worktree/rh_preexec/src/g2_calldata.rs（SHA从out/SHA-v31c-final-src.txt独立核）及 g2_live_shadow.rs ee406d02336bae0ecd0c7c93200fea5f4613431babee1988e7d850ba380b564e。必须调用/对照相同编码模块，不手造别的ABI。
2. 已取得真实部署runtime /data2/liq-deployed-runtime-adc63869-20261016T023512Z/runtime.bin SHAadc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4，14231B；真实executor0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe。v3/v31c同runtime字节REVM测试原source g2_calldata_tests相关受限rg定位，有V3→V2/V2→V3 golden。
3. 真实完整2腿历史成功T377 /data2/liq-t377-luna-20261016T055950Z/inputs/raw_requests与raw_responses，caseN88367970/88414793；eth_simulate21calls中call10是执行器业务call（不得只抄索引，实际确认to/selector）;两样本gross263253297857423/955229201089825，样本仅作为公开unsigned calldata向量，不作当前可盈利证据。原包已由T384独审两case闭环，review469c396c…，3token历史范围。看analysis/final_audit_v8.json定位。**不联网取任何key/真钱状态**。
验收：
a) 至少2条上述真实来源golden ABI解码→与授权语义逐字段核→同冻结encoder重编码字节完全同；记录golden原response/request SHA/业务call_index/selector/unsigned calldataSHA与长度，原runtime测试出处。
b) synthetickey在内存签完整EIP1559 carrying这些golden，独立eth-account解码/recover原条款仍过；每个semantic字段篡改（即使重新用synthetickey签出合法签名）都须在语义绑定层拒，而不是签名损坏误当semantic拒。不保存rawsignedtx/签名。
c) 正常标准type2、wrongaccessList、route/pool/token/fee/amount/minProfit/maxBlock/deadline至少各一个有区分度反例，baseline必须BOUND。
d) 旧StageD11模块回归无删除API被执行；含TempDir Drop旧测试不跑，留D4改新安全镜像。report哪些未跑，不冒全套回归完成。
e) release常驻1000完整golden typedtx gate→submit_begin、fdatasync、hotkey、mockACK分段，p50<=1ms/p99<=2ms/hard10ms，AMD/data2组件不代生产盘。性能超界如实交，不偷删语义/同步。可先交正确性，时间指标缺UNKNOWN但不能写PASS。
A1/D2传输等未闭合不顺手修；若结构需新增文件g2_stage_d_semantic.rs可新增，由D1独占，只改必要pub接线。绝不touch原T386ACK。无生产配置创建/host账本创建；生产timeout8000ms/auth none必填null/显式UA，D-PROD R2在主仓库ops/c2/liq/t391-d-prod-binding-r2-20261016T070831Z/，集成创建还待一级批。
交源码candidate+全patch+父基线manifest/新manifest/测试真实stdout/stderr/exit/sourceSHA/PID/REPORT<=60行（阶段A非快线营利/0真实发送），KEY-ZEROIZE/CRASH剩余保持pending给D3/D4。20min检查，第一份40min内，不先写计划等确认。你不是独审者，不造reviewer，不把组件通过当生产准入。
