[DONE] T-029 int6-pre 离线预组装、适用测试/clippy、同机回放对照与启动包草案完成

交付分支 `r20/rust-p4-int6-pre`，正式工作树 `../wt-t029-int6-final`，冻结且clean SHA `2bcadb23293ddf5838fee8be54d656e2a3e5be71`。双亲精确 `d79c489a22f11527827e27c82643a25b9a0d7d1d`（int5c0a+obs618 no-ff）与 `834b5105a45639a9259691e0a6c4735ef7f321c8`。广播默认None/OFF；未合T023c、未推main、未节点构建int6、未部署/启动生产。根实际cat-file/show/status抽查通过；固定0a、618、834 ancestry均通过，已知T023c8e9d4b08/tail3 f7b0a836不在祖先链。

冲突处理：lib.rs同时保留broadcast与observation导出；sender.rs保留两个默认None字段以及原Permit/STOP/live授权校验，legacy写入/FIFO reader观测与fanout路由均保留；mock_server.rs统一已变更请求/响应形状，不以整文件择边覆盖。合并Cargo.toml重复libc去重、相关lock更新；private connection新增generation的trybuild stderr只同步编译签名；测试mock改用新loopback临时端口，避免固定18547已被占用，生产路径未借此放宽。原失败及修复后全套日志都保留。`MERGE_INTERACTION_AUDIT_CN.md`有关键blob和file:line证据：同一signed raw/hash/nonce、多端点独立超时、first合法accept、BR>=5000ms跳过、Rejected/Unknown不markSent、Bprime3仅成功Sent记票据、canonicalproof仍沿原路径。源码TLS/ring已在834，不混入T016 probe修复或T028b工具。

最终实际矩阵（passed/ignored；来源core与AGY验收原件）：

| crate | default tests | live tests | test-mock tests | clippy -D warnings |
|---|---|---|---|---|
| rh_sender | 36/1 exit0 | 45/1 exit0 | 72/1 exit0 | default/live/mock exit0 |
| rh_submit | 53/0 exit0 | 56/0 exit0 | 167/0 exit0 | default/live/mock exit0 |
| rh_engine | 138/1 exit0 | 187/2 exit0 | 串行160/9 exit0 | default/live/mock exit0 |
| rh_replay | 59/0 exit0 | 无live feature | 未单独跑mock全套，不声称通过 | default exit0 |

新增AGY40min实际执行：失败用例单跑exit0（测试0.35s；完整command12s），完整engine mock `--all-targets -- --test-threads=1` exit0（466s、160passed/9ignored）；engine default/live/mock clippy各exit0（7/7/5s）。新完整argv/exit/logSHA在 `T029-logs/acceptance-agy40/acceptance-matrix.json`（SHA5953a078…），文字报告 `ACCEPTANCE_CN.md`（SHAa6887437…），CLI前台2400s任务实际exit0。根抽查mock关键测试及21/21 suite命中，未亲自重跑全套；源码未变，符合新纪律。旧部分argv未落盘，矩阵明确UNKNOWN，不伪造完整历史argv。

必须限定AGY报告中两处泛化：①并行原全套 `test_e2e_refuse_mode_never_commits` watchdog失败确实存在；仅单测/串行复跑通过，**具体CPU/I/O/调度根因未测定，不能宣布代码逻辑无缺陷或性能问题已修复**；cargo通常按测试binary依次执行，不采纳其“多个binary并发导致负载”的断言。②实际clippy矩阵只按上表，不能把replay泛称拥有live或独立mock验证；缺失applied_jobs保持无记录语义，不解释成已记录空调度。这些文字推断不作为PASS证据。

回放交付：Mac exact0a与候选固定相同输入f1/f2 legacy均exit0，summary/orders/mismatches共6文件 **6/6逐字节一致，新差异0**；candidate replay release SHA f64197e72b1b5600118c66b23ab08e8bb6afeb38c61327e1b03cefd9c55777f8。旧Linux节点基线仅orders2/6一致，summary/mismatches4文件差异；Mac exact0a同样已有f1 state19/signal256、f2 state12/signal4，不能据此声称Linux gate PASS或擅定架构原因。原comparison整体exit2、root-reviewed分作用域结论与输入15件SHA全部保留。f1/f2 block-final expected exit1，orders=null/evaluation=false/financial与canonical UNKNOWN，不记完整回放PASS。原件 `replay-root-reviewed.json`、`replay-comparison.json`、两版commands.json、`frozen-replay-fixtures.json`；performance不参与决定数据cmp。此回放本身不证明真实发送时延。

启动包交付：`T029-staging/STARTUP_PACKAGE_CHANGESET_CN.md` 与 `draft-manifest.json`。列go/stop候选/data/p4r2_2bcadb23/bin/rh-engine路径及预期SHA、税缓存20261008d根路径、9-input manifest/配置/同canary-window可选--broadcast-config/env引用等需变更项；保持额度账本剩余、ACK归档和block-final flags。不写真实URL/key，不改正式go/stop。LinuxLIVE二进制与税缓存d实际SHA/条数/expiry仍null；草案不宣称startup_ready。obs618当前仅API，无生产consumer接线；fanout没接完整SendObserver跨阶段事件，归因能力有限，不新增假CLI。T023c仅保留后续精确冻结提交合入点，届时受影响测试与Node门另排。

后续节点闸门由主脑在T028用户窗口后安排或合T023c统一；本任务DONE范围仅离线预组装/验证和草案。新增工作按14:15Z规则三级执行，二级只统筹/抽查/报告。

最新调度：本会话14:35Z明确T028窗口结束，已立即下发AGY前台40min T026税缓存实际执行与T028成功结果三观测器同hash分析；二级未再执行Node脚本。T026只写/data/taxcache_staging/20261008d不部署；T028原件路径按用户给定，资金发送仅用户完成。

更新时间：2026-10-08T14:39:34.736029+00:00

---
历史进度原件保留：

[BLOCKED] T-029 int6-pre 已冻结；同机回放一致，engine mock watchdog失败正交AGY验收

正式分支 `r20/rust-p4-int6-pre`，工作树 `../wt-t029-int6-final`，clean SHA `2bcadb23293ddf5838fee8be54d656e2a3e5be71`。最终merge双亲：`d79c489a22f11527827e27c82643a25b9a0d7d1d`（精确0a+618的no-ff合并）与精确 `834b5105a45639a9259691e0a6c4735ef7f321c8`。广播默认关闭，未合T023c；未节点构建int6、未部署/生产改动。固定0a、618、834均祖先；已知T023c8e9d4b08及tail3 f7b0a836均非祖先。关键6源码blob复核和file:line路径审计在 `T029-logs/MERGE_INTERACTION_AUDIT_CN.md`，SHA72f76479…；生产Permit/STOP/live gate、同raw/hash/nonce、first合法接受/Bprime仅Sent以及canonicalproof保留。legacy observer API目前无生产consumer，fanout有RequestStart但无完整子阶段SendObserver覆盖；不虚构运行观测或性能证据。

实际离线回放：15固定公开输入/基线文件共103128928B逐件大小/SHA核验，manifest `T029-logs/frozen-replay-fixtures.json`；从节点仅复制既有公开文件，无RPC/Node写/Node回放。Mac exact0a baseline release build exit0；候选replay binary SHA `f64197e72b1b5600118c66b23ab08e8bb6afeb38c61327e1b03cefd9c55777f8`。两版固定输入f1/f2 legacy均exit0，`summary.json/orders.jsonl/mismatches.jsonl`共6件 **同Mac逐字节6/6一致**，无归一化、performance排除。与已验收Linux Node0a基线只有orders两件逐字节一致，summary/mismatches四件不同：f1 state19/signal256、f2 state12/signal4；Mac exact0a基线已有同样差异，本次新增差异0。跨平台原因未证明，不称Linux gate PASS，留待主脑安排节点门。原件 `replay-comparison.json`（整体比较exit2如实保留）、`replay-root-reviewed.json`、两版commands.json。f1/f2 block-final均expected exit1，orders=null/evaluation=false及schedule/financial/canonical UNKNOWN全部实断言，不算完整回放PASS。

源码矩阵：sender/submit default/live/test-mock测试及clippy已实际exit0；replay default测试、clippy与release build exit0；engine default/live全测exit0。**engine test-mock全套exit101**：`test_e2e_refuse_mode_never_commits`内部15s WATCHDOG TIMEOUT，mock_live_e2e20/21；不得将其写成通过或放宽测试。缺项engine live/test-mock clippy与失败复核正交AGY；实际原件在 `T029-logs/core/`，后续汇总只以实际日志为准。

启动包两草案已冻结绑定：`T029-staging/STARTUP_PACKAGE_CHANGESET_CN.md` SHAc47ee733… 与 `draft-manifest.json` SHA115ae7e5…。列go/stop候选/data/p4r2_2bcadb23/bin/rh-engine路径/SHA替换、tax d根路径、manifest/配置/env引用和通道可选--broadcast-config（默认None）；d及LinuxLIVE二进制尚未产出，SHA/条目/expiry仍null，不复用旧值，不部署、不宣称startup_ready。

新执行器纪律：已读PROTOCOL14:10Z末节，停止所有新Codex子代理派活；现有worker仅完成在途mock步骤后停止。此前AGY300s短超时不是新规则的真实失败，不用该历史作为新Luna放行。当前40min AGY验收spec `T029-specs/acceptance-agy40.md`；只读冻结副本 `../wt-t029-acceptance-agy40`，前台 `agy-cpa --model gemini-3.8-flash-medium --print-timeout2400s`，日志 `T029-logs/agy-acceptance-40min.log`。任务：失败测试独跑+完整mock串行全测（不放宽watchdog）、engine default/live/mock clippy、既有日志矩阵验真及局限归档。根仅抽查；没有因前台短等待宣告失败。

T028b已完成节点最终复核，REPORT-T028b首行DONE（含原SSH回传异常/完整回报>10min事实）；等主脑核对后交用户命令。T026未启动RPC，当前T028用户窗口不混入税负载。

更新时间：2026-10-08T14:12:39.270139+00:00

---
以下历史保留：

[BLOCKED] T-029 离线预组装与验证进行中，尚未交付候选

已读INBOX13:27Z：r20/rust-p4-int6-pre = int5c0a743b4fa408249318db0f7a686658772be7f79e + senderobs618a4fbdb1e65cb0756098b5e576fd164dd5feeb + fanout834b5105a45639a9259691e0a6c4735ef7f321c8，广播默认关闭，不合T023c、不部署/不生产改动。三个SHA对象实际存在；834广播manifest已有reqwest TLS rustls与显式ring依赖，T016根原验收也记录已启TLS，不直接套用lprobe缺TLS结论。

ownWT wt-t029-int6-pre已建，基线0a clean；AGY gemini-3.8-flash-medium前台300s实施精确merge/冲突语义/核心testclippy，日志T029-logs/agy-attempt1.log。并行三级只读准备启动包文件清单/manifest草案与Mac replay输入定位，不修改候选。全测default/live、已有mock/回放及f1/f2基线cmp要实际结果，缺applied_jobs的blockfinal INCOMPLETE保持UNKNOWN。不能仅因merge成功声称可启动。

T028b按主脑13:20Z安排，约14:20Z收到明文开窗才做Node门<=10min，不反复预检。T026正式输入dry1524/0RPC0，税重探并行负载安排尚待明确；本T029全离线，不访问节点/资金/真实密钥。

更新时间：2026-10-08T13:28:51.323310+00:00

2026-10-08T13:41:45.078850+00:00：AGY两轮300s超时，无最终可验收集成；a2已ff到618但834三冲突未完。原WT/branch保留，正式ownbranch在新wt-t029-int6-final由Luna实施，obs合并commitd79c489a已创建，广播冲突已处理编译验证中。公开Node固定f1/f2语料及0a已验收legacy输出只读复制到Mac（无RPC/Node写/Node回放），输入manifest逐件SHA后才使用；固定0a standalone Mac replay release build实际exit0，T029-logs/baseline/build-release.log。草案两文件已写、tax d目标按wrapper593修正，observability API无生产CLI接线、所有d/livebinary未知保持null。
