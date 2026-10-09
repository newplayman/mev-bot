[DONE] T-028 用户结果分析交付；全周期观测UNKNOWN，历史R2观测器偏差因果未定

三级AGY原分析与限定核验均已落盘，二级读取报告、numeric-audit.json、analysis-summary.json及脚本尾部抽查。用户原run冻结SHA 82dc2e7c30920a7261a9828d96d96ebee6e1e026ea8fcce226b56a79ba3da733。原记录30笔去重txhash、L/R/Rp各10、nonce231..260连续、下一个261，费用15064663584000wei，与主脑给定结果一致；回执来自既有run，本轮未重新查询链上。原记录每臂10/10 qb+1。

发送→Rust feed时延按主脑上中位数（n10排序第6项）：L101.852 / R97.721 / Rp98.816ms，舍入即101.9/97.7/98.8。普通插值中位数分别99.146/96.063/97.3655ms，不混称同一种P50。三臂描述结果未显示接近363ms的实现/体积差距；没有做显著性检验，不声称普遍排除。Rp为1028B calldata自转账，不能替代真实executor合约执行负载。

Python−Rust同txhash30/30：最近秩P50 −12.580ms（第15项），上中位数 −12.573ms（第16项），插值 −12.5765ms，P90 −11.852ms，min −36.874ms，max +11.450ms；29/30为负，不clip、不把负值变成零。Python为用户态完整WS frame接收后、解压/JSON前的应用戳，Rust为read_message返回戳，均非网卡/内核硬件戳。T017只有receipt区块hash代理映射，不能称第三个独立逐txhash观测器。

对R2的463ms裁决：本次轻载样本没有支持Python固定多出约363ms的证据；但本次与历史R2不同时段、不同engine负载，不能据此排除R2 collector运行积压，也不能归因排序器负载。历史R2观测偏差原因仍UNKNOWN；不建议仅凭本实验更换sender或声称已定位全部差距。

完整性必须保留：试验早段30笔都匹配，阶段health记录drop0；Python全周期在130.888s因32MiB预算停止，实际written33511818/预算33554432、drop1、writer_queue_overflow、exit3，OBSERVER_FAILURE=owned_observer_unavailable。故full-period acceptance NOT_PASS / UNKNOWN_OBSERVER_COVERAGE，collector INCOMPLETE。DONE仅指结果分析交付，不代表实验全周期验收通过。不能用早段覆盖抹掉后段失败。

证据：T028-logs/results-agy40/{analysis-summary.json,same-hash-alignment.json,observer-analysis.json,OBSERVER_FAILURE}；T028-logs/results-boundary-agy40/{RESULT_BRIEF_CN.md,numeric-audit.json,audit-execution.log,audit.py}。保留原报告过强表述，更正以上述范围为准。限定报告“n<30故数学上不能参数检验”不是普遍规则，二级不采纳；本任务只因未做检验且n小而不作显著性结论。三级限定核验未联网/未改原件。官方直连禁令有效，旧发送helper命令不再执行/交付，未启动任何新采集器。

更新时间：2026-10-08T15:22:04.010675+00:00

---
历史原件：

[BLOCKED] T-028 用户30/30成功；三观测器结果分析正由AGY执行

本会话主脑14:35Z明确窗口结束并给成功原件 `/data/t028-lprobe-compare-d9ad85a4f6ea-20261008T142435Z-77680/runs/run-20261008T142803Z.jsonl`。主脑提供：30/30 qb+1、nonce231→261、fee15064663584000，send→feed P50 L101.9/R97.7/Rp98.8ms。以上作为一级提供的结果，当前未由二级新RPC复核；不把旧442c失败现场当本次数据。

已派AGY gemini-3.8-flash-medium前台2400s：T028-specs/results-agy40.md，日志T028-logs/agy-results-40min.log。三级只读固定Node公开日志并冻结SHA/size，在Mac做既有分析器/同hash Python-Rust/T017时间对齐，报告coverage/drop/采集完成性、frame receive与decode时间、epoch/offset、P50/P90/max及逐hash证据。重点检验Python-Rust偏差能否解释R2的463ms；若现时偏差小，不据此宣称历史R2高负载collector无积压。n10/臂及calldata自转账不等于executor实际执行，发送与payload判断必须限定本次匹配实验。

T028b节点四门最终exit0记录见REPORT-T028b，旧SSH回传异常如实保留。二级按新纪律不执行Node脚本/全套或批量计算，只抽查三级RESULT_ANALYSIS_CN.md后收为最终结果段。T026已按新窗口裁决交AGY执行，未发任何新交易、未改生产。

更新时间：2026-10-08T14:41:59.406672+00:00

---
以下历史工具验收和旧窗口进展保留：

[DONE] T-028 三臂工具及节点locked/dry/TLS全0；当前新影子在位，startup_ready=false

INBOX 11:15Z 同期对照已实现为 L/R/Rp 各10笔，随机交错，固定同一SEQUENCER；只准备用户自行执行的零金额自转账实验。无真实交易、签名、密钥内容读取、生产部署、服务启停或STOP移除。

对照源码：r20/rust-t028-compare-final，commit 442c038b6a255813ef561b951bc4f0bdd28a6ca9，工作树clean，固定公开源码包SHA256 4026e25213ff38d3b03e2ea6f5d2f47e272abe4b0103bc7265955b9b4ec65d94（28966006 bytes）。目录 T028-staging/compare-442c038b；配置 config.compare.30-balanced.user.json；helper stage-and-run-user.sh。helper是用户专用，root没有执行。节点locked构建、DRY_PLAN、TLS smoke全部exit0，helper已冻结。当前新的影子竞争会被helper首个只读预检安全拒绝，须一级安排让路后用户执行。

L复用pinned0a的PreWarmedConnection、双TLS池、maintenance和独立FIFOreader；比较适配器复制同一HTTP framing/write/enqueue/轮转，调用返回不等待回包，测试300ms延迟HTTP确认。connection.rs与0a逐字相同，SHA ead604a8b7313105b4137e6df208e6ae6902829667c172126c9bd7fc909fe880。L仅覆盖sender传输路径，未复刻实盘submit规划/签名/journal；生产Permit/LiveKeys/send_raw不放宽。R/Rp复用签名前冒烟通过的同一reqwest client；R wire-complete缺戳保持UNKNOWN。每笔request/write/reader/accept/return阶段和Rusthash首次到达独立记录，trigger戳单列；阶段attempt/ack/final合并为一笔。

Rp固定R2实际输入中位1028bytes（11笔中9笔1028、2笔900），仅self EOA/value0/chain4663，exactpayload SHA52cd4c7313a7e507d310b8010af8da7cbdf1f5d81190fe44741ecf04d0fa4ed6；不调用合约。节点只读验证chain4663、selfcodeempty，gas estimate R22572/Rp32875；20%上取整27087/39450，30笔估计936240gas。配置硬上界1500000gas、50mwei/gas及每笔100bwei reserve=>worst_case_fee78000000000000wei（7.8e13）；总fee编译硬帽3e15、总笔数30且≤40。实际live重新估gas/余额/nonce，不能将历史estimate当成交。

已实际根验：
- parent-compare-tests.log：49lib+18integration=67passed，1live-only ignored；FIFO mock独立复跑1passed；parent-compare-clippy.log exit0。
- sender观测补丁r20/rust-t028-obs-final commit618a4fbdb1e65cb0756098b5e576fd164dd5feeb，clean；parent-obs-full-tests.log58passed/1ignored、parent-obs-clippy.log0、parent-obs-live-check.log features live编译0，观测mock抽跑通过。defaultNone，bounded try_send/drop，sharedOnceLock，真实CLOCK_MONOTONIC；只采safehash/id/slot/generation，缺失和clockerror显式；不部署，供int6。
- parent-observer-tests-final.log9/9；原T006 RawWSClient源码SHA e20cc4d3125d6ba40e4fb103fac5f74bb19fb24afc09f5542c3fdf2a358a11a4。Node8s collector实际exit0，78frames，独立Rustdecode428txhash，drops0，真实start/health/end已保存；未发送任何交易。decoder仅feed行，merge_observer_metadata.py恢复原metadata并校验mono来自实际rawframe，不改hash。
- process-details-tests-final.json4checks、observer-guard-tests.json4checks；helper bash-n0。进程argv结构保留，URL与鉴权值脱敏。

用户helper先旧T016共享flock、P4/磁盘/engine/bridge/STOP/nonce/fee预检，启动自己的180s Python+T017旁路（现存resident保持）；等Python真实ready/首frame与T017 feed/head后才签名。ready+150s硬截止，owned-observer watchdog的新增stage私有guard追加到原guards；丢帧/observer退出即阻止后续签名，不能碰生产LIVE_STOP。分析按同txhash Python/Rust配对，T017仅receipt blockhash验证代理；L−R/Rp−R是非配对组中位差，缺health/end/drop/decode错误总体UNKNOWN_OBSERVER_COVERAGE，非因果证明。

节点实际gate：新/data目录 /data/t028_candidate_442c038b6a25_20261008T115254Z，source与runtime校验全部OK。首次 node-build-dry-smoke.log 实际exit78，在构建前被T023c影子PID1929拒绝；该原日志保留。12:05Z复核冲突0后，续跑node-build-dry-smoke-attempt2.log **exit0**：nice19/jobs2/--locked release构建1m38s；Node binary SHA256 233705a60bac89d0d74de670c6f68b27abfae2e108b351f90309c4609f82daea。DRY_PLAN=30笔10/10/10，key_read=false/network=false/worstfee78000000000000；TLS_SMOKE HTTP200，SEQ send_probe HTTP200/decode_error(-32000)，node_chain_id4663，ok=true、key_read=false、transactions_sent0。根Mac冻结配置defaultdry也exit0。门前/门后当时冲突0，根盘63%、data62%，完整log保留。

**交付前最新进程清单（12:11–12:12Z）**：node-process-details-delivery.json 显示新一轮T025影子已启动，rh-engine PID395881、cwd /data/t025_baseline800_tool_v4_20261008T115629Z、--mode shadow --duration-s4300、etime98.17s，使用baseline800076e8。关联Python PID395911运行profit_decay.py，cwd同目录、--duration-s3660、etime95.17s；argv中backend引用shadow_candidate_fillsim.py。bridge0，engine1；完整脱敏argv在JSON原件。不停止它们、不放宽拒绝。**startup_ready=false** 仅由于当前窗口竞争；工具/Node门验收完成。用户命令此刻会先打印进程详情再exit78，不上传/签名/发送。一级让路后helper会再次fresh查进程/P4/磁盘/nonce/fee，不采用报告的历史无进程状态。

一行用户命令（只供一级协调让路后由用户执行；root未执行）：
```bash
cd '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts' && bash ops/t2/node/T028-staging/compare-442c038b/stage-and-run-user.sh ubuntu@18.191.158.48 ops/t2/node/T028-staging/compare-442c038b/config.compare.30-balanced.user.json --live --ack --owner-exclusive
```

最终helper SHA ca1c4c7e323da4f70df380bd4489f0a031e4d4a87fe0a3a6d2982fc984f94a73；config SHA83e0387e6ef9c107b2b130fcfa148399cf4eebacbfece1ed5c4eb01e0fb68a0b；其他runtime与publicbundle SHA见T028-logs/delivery-manifest.json及staging source-bundle/runtime.sha256。新增metadata merge实际原件验证及正反例3项通过，原collector health/end照抄、decodedhash不改。

范围限制：Python使用原T006 RawWSClient到达戳的feed-only wrapper；本实验不复刻R2完整engine、多通道collector与磁盘负载。R′是EOA calldata，不代表executor合约执行成本。可拆本窗口sender/payload/observer差异，但不能单独排除历史负载引起的积压，也不把10笔/臂数据直接外推真实盈利。当前未执行30笔实验，因此没有T028真实性能结果。

T026两轮AGY未交付后转Luna isolated wrapper59368ee9，根实际8tests/CLI0、clean；重刷须≥12Z且避开当前T025重负载，已登记窗口等待，目标staging20261008d，不部署。T028当前交付不依赖T026。

更新时间：2026-10-08T12:14:59.268825+00:00

主脑12:27Z续令：用户窗口已开，节点已空（主脑通知，本线未额外节点检查）。原12:11–12:12Z影子清单为历史证据，不代表当前仍有冲突。本线暂停T026节点RPC，离线结果核验准备见T028-logs/RESULT_ANALYSIS_READY_CN.md；等待主脑贴运行路径。只有明确收到“T-028 窗口结束”才启动T026，不依据计时推定结束。记录时间：2026-10-08T12:27:25.959621+00:00
