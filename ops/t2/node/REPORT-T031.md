[DONE] T-031：int6 组装、本地矩阵、节点离线闸门与第三轮启动包 DRYRUN 已交付；仅候选交付，最终 go/no-go 由主脑裁定。

候选 `7212295799e82c098afa77e8daa623efa905bc27`，分支 `r20/rust-p4-int6-t031-20261008-222514z`，工作树 clean。源码包 [rust-p4-int6-t031-72122957.tar.gz](T031/integration/output/rust-p4-int6-t031-72122957.tar.gz)，SHA256 `ff40c0a9099a86c16b938297497c2a9b4430a7df2c1f443ef2ac1d01c325ab88`。本报告取代此前进度结论；旧原件保留。

合入与冲突审查：formal int6-pre `2bcadb23293ddf5838fee8be54d656e2a3e5be71`（含 int5c、sender观测618a4fbd、广播834b5105）、税守卫 `516a697aa59d8bf63178d06748d2fabefc1958db`、O/S完整链 `27352554 → 2112522b → 752e6d34 → 4f9fe87e`、唯一P4冻结 `39f4ec21bab404af5c1d7ce4f164229f2a235252`。merge `d7d000f3` 的父为4f9fe87e/39f4ec21；最终721仅补测试fixture局部tax初始化一行。

相对formal pre：21文件，4416新增/95删除，完整diff见 [full.diff](T031/integration/output/full.diff)；详细合入链和冲突见 [INTEGRATION_CN.md](T031/integration/output/INTEGRATION_CN.md)（其首轮测试计数/退出码结论不采，实际矩阵以下方补证为准）。sender与diag_writer保留4f版本，避免39祖先旧ResponseObserver覆盖新版广播、nonce、permit与B′3路径；runner合入T023c background_scan/取走signals，同时保留新版有界O/S；pipeline合流式tick、pool text/stack fingerprint复用，税fixture补status/probed_at。O/S与广播默认None；split_scan只允许shadow，本次live草案不启用。未合09/a836/ec9c/593d、诊断7d2/565/557、T025、5406/5b/a141自提分支；上游冻结分支未改。

本地实际验证：10个crates default、4个实际声明live的crates，全目标14次test与14次clippy（-D warnings）共28条命令exit0；1068次测试执行、9 ignored、21空目标不算覆盖。689仅测试符号集合，不当作独立样本数；首报709及空退出码不采用。[VERIFIED_READY.json](T031/integration-audit/output/VERIFIED_READY.json)、[commands.json](T031/integration-audit/output/commands.json) 和rawlogs包含实际argv/rc。二级抽复跑一个过期税负例：1 passed、exit0，证据 [PARENT_SPOTCHECK.json](T031/PARENT_SPOTCHECK.json)。

节点工作根 `/data/t031-gate-72122957-233200`，release/live `--build-info` 实跑exit0，`test_bypasses_compiled=false`。保留二进制：

| 产物 | SHA256 |
|---|---|
| `bin/rh-engine-live` | `9f01745bae85dd6deeea3ae1d10403fad539bbd78ca74cbc15779d4926df5c65` |
| `bin/rh-replay` | `dfaae36c4a77c368e2eb9543af20011926deefdfd2da4d0542933e7559859d95` |

节点归档树无git元数据，身份以clean Mac SHA与实际源码包SHA绑定。构建日志保留Finished输出，但精确原始build argv/独立shell rc未保留，标UNKNOWN；不编造命令记录。节点回放、build-info、缓存正反例各有实际输出，见 [GATE_REPORT_CN.md](T031/node-luna/output/GATE_REPORT_CN.md) 与 [NODE_READY.json](T031/node-luna/output/NODE_READY.json)。

| 节点检查 | 实测结论与边界 |
|---|---|
| f1/f2 legacy | 两次回放exit0，summary/orders/mismatches六项cmp均0；f1零订单 |
| f1/f2 block-final | 缺recorded applied_jobs，预期exit1，负例fail-closed成立；财务UNKNOWN，不算完整正确性通过 |
| run3 block-final | exit0、0订单，DEGENERATE；不能推断订单/收益正确性 |
| run5 All/Best1 | exit0，21/3条；与39基线关键plan/calldata/amount/gross逐条一致，Best1 orders逐字节一致；All整文件不一致，其他字段差异未全分类，财务NOT_A_FILL_RECORD |
| 税缓存 | e加载1517条；16个生产tax_entry_guard测试全pass；修正helper后9个正反例全pass |

正确性范围仍限录制corpus，canonical completeness/window coverage UNKNOWN。历史门②2.77577倍是int5c→39的录制批次结果，本次未重测，不宣称int6实盘提速；门③closure/type UNKNOWN依主脑不阻塞组装。

缓存 e staging 路径 `/data/taxcache_staging/20261008e/rh_tax_probe_cache.engine.20261008e.json`，SHA256 `817363d0ef468637afdb851c3664a1be7f28b0bcc58aa0d813c660c139c0b538`。首轮helper test7类型错配（V3/V4样本配dummy_v2）产生UNKNOWN，不能归因过期；原件保留，纠正记录见 [staging_e_livecheck.log](T031/node-luna/output/staging_e_livecheck.log)。23:56:50Z按样本kind调用真实production `lookup_live` 返回KNOWN，两腿deficit=0；age25572s<TTL86400s。1517个OK条目最早expiry为2026-10-09T16:49:59.903480Z，23:58:16Z仍余60703s，见 [11_cache_expiry_actual.json](T031/node-luna/output/11_cache_expiry_actual.json)。缺键/过期/非OK均拒，不把单个缺recipient组合泛化为整token一律封禁。e未部署。

启动包最终草案在 [startup-final/output](T031/startup-final/output/STARTUP_FINAL_CN.md)：e、`--quote-mode block-final`、`--min-net-profit-usd 0.03`（USD）、canary1→window，O/S和广播不传开关；额度按持久governor的200-orders_total动态重算，不重置ledger/ACK/nonce。规划生产bin/input路径尚未部署。go/stop在非DRY第一道exit1；DRY为纯打印。节点暂存 `/data/t031-dry-721-20261008_235700Z` 的 go DRY、window-only DRY、stop DRY均exit0，非DRY go/stop各exit1，见 [node_dryrun_run.log](T031/startup-final/output/node_dryrun_run.log)。dry_ready=true，production_ready=false，未放行生产。

23:55:09Z实际只读预检：本机8547 chain4663/head age1s；公开sender latest/pending nonce261/261、余额2561684917535870wei；6070 feed sources=2；P4_WINDOW不存在；无live engine/bridge。原件 [node_preflight_raw.log](T031/startup-final/output/node_preflight_raw.log)。本次未启动引擎、未部署、未改STOP、未建window、未连官方feed、未重启nitro；其他线进程未停止。

按本会话用户构建后清理授权，先保存bin SHA，再只删除本次target873MB与独占cargo_home112KB；共享registry仍在，两目录absent，bin SHA未变，源码/日志/结果保留。前后df根盘65%、data65%，data可用572→573GB；[12_pre_cleanup_proof.raw](T031/node-luna/output/12_pre_cleanup_proof.raw)、[13_post_cleanup_proof.raw](T031/node-luna/output/13_post_cleanup_proof.raw)。Mac单共享target17785596KiB，未新建target-*。

执行器：A AGY本地矩阵补证；C AGY两次40min未齐指定原件后按强制顺序升级luna-high，恢复真实节点产物并修helper/清理；D AGY完成pin/DRY/只读预检，最终JSON与报告口径同步另交同级AGY。日志、两次未达要求依据与执行器见TASKS.md。二级仅拆派、Git/SHA与关键报告抽查、一个定点测试复跑和报告。

用户一行安全DRY审阅命令（纯打印，不是实盘go）：

```bash
ssh -i ~/.ssh/aws-rh.pem ubuntu@18.191.158.48 'nice -n 19 env P4_DRYRUN=1 bash /data/t031-dry-721-20261008_235700Z/p4_go.draft.sh'
```

请主脑基于合入diff、录制corpus边界、门③UNKNOWN与本报告决定最终go/no-go；本线不执行生产部署或启动。

主脑00:15Z最新复审：第三轮go/no-go现由Q1/Q2/Q3复审阻塞。T-031工程交付完成不等于实盘放行；split-scan仍严格Shadow+BlockFinal，未更改ensure。本线已按新指令将Q3安全不变量只读审计派AGY，结果另见REPORT-T031-Q3.md；Q1/Q2由t2-p4负责。

最终文档同步验收：同级AGY实际CLI exit0，FINAL_PIN_STATUS已COMPLETED/dry_ready=true/production_ready=false/approved=false，并绑定修正helper源码、将其二进制SHA留UNKNOWN；go脚本SHA保持`89e9ebceac950ef4af65f947507910861820373d954a3ea6e835a90c3571b243`，实际DRY原件不变。

主脑00:20Z最新裁决：官方主feed于00:16Z断线、重连403，nitro仅连延迟feed（约500ms落后）。解封前第三轮NO-GO；本报告23:55:09Z的sources=2仅为断线前历史预检，不能代表当前就绪。00:16Z后延迟/抢块/qb+1测量必须标“延迟feed期间”，与此前数据分开。Q1–Q3离线与正确性工作继续用于解封后准备；本线不重启nitro、不换IP、不连官方feed。

P4最新Q2勘误：旧2.77577倍测量新侧实际`--t023c-hot-only`触发split，旧侧忽略flag，不能证明live无split收益；详P4 REPORT-Q2-FLAG-AUDIT.md与原命令/artifact。Q1精确int5c vs721无split实测由P4继续。本线不将历史2.78倍计入live可放行依据。

P4 Q1/Q2最终回执已消费，证据 [REPORT-Q1-Q2-0015.md](../p4/REPORT-Q1-Q2-0015.md)。精确0a743b4f→72122957、同run5冻结corpus、block-final/recorded clock/无hot-only/无split，6次replay与独核均exit0；计划All21/Best1 3对齐。whole P50/P99倍数分别为：全部6851批1.68627/1.16757；共同非空5574批1.63161/1.15863；订单批n=3为1.36768/1.13690，DEGENERATE，P99只是样本最大值。whole含离线录制任务与仪表，不代表完整live engine/socket/sender延迟或收益。五个无split优化file:line与算法口径见P4报告；本线不重复复算或重测。旧2.78为不同路径比较仍不适用live；feed解封前NO-GO保持。
