禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；临时仅mkdtemp只建不删。0RPC/0数据API/0SSH/0key/0签发/0生产/不改源码/branch，只在新OUT前台分析。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转；负结论可接受。
2. **禁止用形容词替代计算。** 一致/优于/充裕等紧跟数值差；不能换算说明原因。
3. **判据退化要自己发现并报告。** 标DEGENERATE排除总判。

ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
CODE_OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-live-b0-fr-code-ehic010o
OUT由root启动时填新唯一目录

任务：observer head节奏/新鲜度阈值/全成本CU，一页可审设计+动态cost.json+真实producer负例，agy flash-medium。只能钱码luna退出后由root启动，不与其并行；RH优先、本线一执行器。
先读旧延期DATA/observer-head-cadence-offline-nmwyhfur的REPORT/RESULT/counter，以及真实WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-observer-paid-gap-e-20261014T1410Z（generator在tools/onchain_research/gen_c112_base_shadow.py，控制器在ops/c2/gen/observer-paid-mainpath-deploy-prep-20261014T1328Z-rev3/）。当前STOP209868/cursor52599934/gaps8，今天没有新重启授权，design不算部署PASS。
一级最新采纳常设LIVE新鲜闸是真实独立链头−cursor<=3块、head/header年龄<=6s、HB年龄<=30s（运维lag150不能代替LIVE）。过去head3次/100s、read_age57.754导致停机，51块/100.01s不是稳态全日吞吐证明。旧4s满95k请求无任何retry/receipt付费余量、5/10s轮询不可直接满足6s（同步bulk call最长8s更无法保证）。
目标设计：明确head优先调度如何在长catchup/MC/408/429/budget/refresh期间保持head更新或立即标UNKNOWN/LIVE禁止；不要只把sleep变4s/把head时间戳刷为now。独立head worker/优先队列or批循环按elapsed插入，任选可评审；考虑rate锁等待+物理间隔+timeout/多请求数量，能否给6s保证，不能就写条件保证或BLOCKED。区分请求时间、response时刻、区块header本身timestamp（旧head值不能仅因请求成功变fresh）。getLogs最高log块/空logs不能证明head，必须独立链头。
paid当前core只准eth_call/eth_blockNumber/eth_getLogs；如提用eth_getBlockByNumber latest替head需明确申请额外read-only方法allowlist，不能谎称已准。所有paid实际method现官方20CU，$.30/1MCU（root已经HTTP官方原证存CODE_OUT/official-factory-sources/drpc-cu.raw和MANIFEST；没有新HTTP需求）。所有发出尝试包括失败、batch内条数发出即记/永不减；日1.9MCU&$.57/月17/本月预存10/余额<2停/50%80%alert不变。现免费canonical/receipts在预算中也列请求数、失败概率或不确定性，不能把公网成功假定成无限0CU容量。paid fallback当前未准则写不准，而不是给0CU。
全成本按43200块/UTC日+实时head/getLogs批窗口+MC全部刷新和价/启动bootstrap/20block追平+oracle/headers/清算receipt/失败重试/HTTP重复计，不限最低条件；未知需求别藏硬cap假称吞吐够。可以提出预算重分配，但不能超95000个20CU物理请求/日，必须同时列理论需求/有界上限/被限后UNKNOWN影响。支付上限可以PASS，LIVE连续fresh可因未知仍BLOCKED。日志cursor仅靠过滤getLogs推进、仅清算交易receipt异步，不为普通Morpho事件整块receipt，这思路允许设计，不写部署。
给一张建议方法quota表（例如head21600/log21600/calls44800/receipt1000/header2000/retry4000合95000，仅算式候选不是强制正确；实际证明不能成立就否决），最少留真实retry/启动余量。说明月30/31日不会自动全天供给（17月帽/余额2优先停止），预存10余额2满.57约14天，不能写本月24/7保证。
真实producer反例：引用或0RPC调用现有generator.write_heartbeat/controller对长call片段以及paid_transport实际metric emit，证明HB新但head旧=>LIVE false（actualexisting代码阈值30与新6差别注明），别手写dict当producer。未来调度若尚未实现不能称10min链上PASS。新fresh谓词的nan/bool/负age/cachedhead/hash/缺method负例可纯计算但明确未部署。
交REPORT<100行（核心一页即可）、cost.json、counter脚本/原始stdout/exit（所有新路径）和改动建议file:line；动态变量可翻转。禁止生产进程操作、付费key读、后台采样；设计交一级审后才考虑新实施/部署授权。

ROOT追加实核：旧offline_head_cadence_analysis.py的write_test_heartbeat是手写dict，不是generator.write_heartbeat，因此旧counter只证明真实transport出5metric+控制器消费模拟HB，不能当真实HBproducer证据。必须实际调用generator类write_heartbeat(force=True)，import时禁HTTP/GraphQL+绕__init__只设置该方法必要属性，每样本heartbeat_file给新唯一路径保留（避免os.replace覆盖旧样本）；有实际原代码调用stdout。不需完整observer启动。
_prefetch_paid_morpho_logs:1614对每有Morpho事件块另取canonical header，目前普通cursor靠getLogs但process_block perblock eth_call时间戳/仓位仍同步。header需求未知最多43200/日，不是拍脑袋2000已够；free只标UNKNOWN容量，若付费fallback全43200=864k CU额外不能藏。旧5kreceipt也不是实测需求，数据不足明确DEGENERATE。单次header最新读取替eth_blockNumber可合number/hash/链上timestamp，须申请新增paid method而不是假已准。

Root已补真正HBproducer5样本(counter.py/ROOT-ACTUAL-PRODUCER.json/stdout/exit0)：DATA/observer-real-hb-root-qe71caq0，实际sourceSHA525444bd2036ed654ed4c2b5586ceb7ade4a036b34c21bd7c2b120bc8a810d58；调用真实MorphoBlueShadowObserver.write_heartbeat(force=True)，未用手写HB。age6.1/10旧data_fresh仍true，age35false；HB age0/lag0；5样本均没有head/header timestamp，严格LIVE资格不能仅因read新就PASS。设计时复核这份原始source/hash+调用，说明要求新增header取数+输出，不需重造劣质mock大脚本。
