# nevm 任务表

| 编号 | 状态 | 执行器及理由 | 分支 | PID/日志 | 开始 UTC | 下一检查点 |
|---|---|---|---|---|---|---|
| N-001-SOL / N-002-SOL | 桌面修订验收；600-slot采集中；N004增补 | agy gemini-3.8-flash-medium；桌面/原始采集，归因另派 luna medium | nevm/n001-sol | 91190 / ops/t2/nevm/N001/SOL-agy-hosted-1.log | 2026-10-09 16:18:00Z | READY→STARTED/BLOCKED，桌面≤1h、采集≤4h |
| N-001-SUI / N-002-SUI | 第二次验收失败；raw分页采集继续；luna修正会计字段 | agy gemini-3.8-flash-medium；桌面/原始采集，归因另派 luna medium | nevm/n001-sui | 91199 / ops/t2/nevm/N001/SUI-agy-hosted-1.log | 2026-10-09 16:18:00Z | READY→STARTED/BLOCKED，桌面≤1h、采集≤4h |
| N-001-XRPL / N-002-XRPL | 桌面修订验收；1200账本采集中 | agy gemini-3.8-flash-medium；桌面/原始采集，归因另派 luna medium | nevm/n001-xrpl | 91208 / ops/t2/nevm/N001/XRPL-agy-hosted-1.log | 2026-10-09 16:18:00Z | READY→STARTED/BLOCKED，桌面≤1h、采集≤4h |
| N-001-STRK / N-002-STRK | 修订中；首采集因限速不符已停 | agy gemini-3.8-flash-medium；桌面/原始采集，归因另派 luna medium | nevm/n001-strk | 91218 / ops/t2/nevm/N001/STRK-agy-hosted-1.log | 2026-10-09 16:18:00Z | READY→STARTED/BLOCKED，桌面≤1h、采集≤4h |
| N-001-XLM / N-002-XLM | 修订中；初采集进行中 | agy gemini-3.8-flash-medium；桌面/原始采集，归因另派 luna medium | nevm/n001-xlm | 91228 / ops/t2/nevm/N001/XLM-agy-hosted-1.log | 2026-10-09 16:18:00Z | READY→STARTED/BLOCKED，桌面≤1h、采集≤4h |
| N-001-SEI / N-002-SEI | 修订中；6h普查采集进行中 | agy gemini-3.8-flash-medium；桌面/原始采集，归因另派 luna medium | nevm/n001-sei | 91237 / ops/t2/nevm/N001/SEI-agy-hosted-1.log | 2026-10-09 16:18:00Z | READY→STARTED/BLOCKED，桌面≤1h、采集≤4h |

| N-002-ACCOUNTING | 完成（修订后验收） | luna medium；ROLE允许会计归因直派 | nevm/n002-accounting | /root/nevm_accounting；本线40058313 | 2026-10-09 16:21Z | 原生手续费/小费重复扣除、失败成本与抽样CI清单 |

| N-002-XRPL-AUDIT | 进行中 | luna medium；会计归因与原始三笔抽查 | nevm/n002-xrpl-audit | /root/xrpl_accounting_audit | 2026-10-09 16:26Z | 自循环不等于全资产获利，手续费/DEX调用证据核验 |

N-003：排队，待逐链验收。无编译目录新增；数据≤20GB，单链暂限2GB。
首次 nohup 脱离工具会话后进程消失/日志为空，属托管问题，不计执行器失败；改用持续托管会话。
最新用户裁决16:15Z：六链并行，单链就绪即启动N-002。

XRPL 初交付QA未通过（1次）：3d510633，论文/手续费/节点计数错误；audit SHA8a2bca4c；修订日志N001/XRPL-agy-revision-1.log。另修复实时时间窗口、预算和独立tmux生命周期；不计启动托管错误为执行器失败。

SOL初交付QA未通过（1次）：77a27d49，PID已死亡/日志27slot终止，DEX标识/候选净利/窗口断言错误；修订N001/SOL-agy-revision-1.log，独立tmux生命周期与冻结抽样。

SUI初交付QA未通过（1次）：fa32df8d，first50未翻页却计完整checkpoint；修订N001/SUI-agy-revision-1.log，分页/冻结恢复/持续tmux及官方源精度。

N-004 已读取：统一v1唯一数据集，逐笔version及分布，不另做v0。裁决写入SOL-REVISION-SPEC与sol/PRIMARY_N004.md；正在运行执行器可能已读取旧spec，须交付后核实/补派同级增补，不计失败。

SEI首交付QA未通过（1次）：b44adfb9，未知限额却1rps/stock无deadline预算仍声称4h自动收尾；修订N001/SEI-agy-revision-1.log；原检测器保持不改。

XRPL修订验收：c00e071a真实SHA/工作树干净/PID98721活着且进度50/1200；二级抽跑window+dedup两测试OK。桌面/采集工具已合入本线，最终会计未验收。

N-004增补派agy（不是失败重试）：SOL dcdac6ef采集器RPC已v1但记录缺version；独立离线enrichment/helper+真实部分分布，不重启/重复RPC。日志N001/SOL-agy-n004.log。

SOL修订dcdac6ef验收：SHA/干净工作树/真实gzip与整型费防重扣两测试OK；PID1981存活；原版及修订已合入，N004version离线增补待验。

XLM首交付QA未通过（1次）：1d549975，issuer忽略/随机ledger后首50非完整样本/3point烟测混正式/失败成本漏；独立revision分支nevm/n001-xlm-revision，N001/XLM-agy-revision-1.log；新旧collector严格不并发。

SUI第2次QA失败：212c434d / N001/SUI-agy-revision-1.log；二级复跑真实checkpoint331737320三笔balanceChanges.address有-4814604/-1874280/-447688，但parse_tx均输出sender_deltas={}，且RGP缺失仍兜底100。两次agy未达到准确机械字段要求，升luna medium（ROLE允许），新nevm/n002-sui-qa工作树，只离线修正/回放，不重复RPC/不停止安全raw采集。

N004增补第1次QA失败：6d427d2b / N001/SOL-agy-n004.log；加载plan_set却未过滤文件，二级命令发现旧raw27文件中26不在冻结600plan，117slot版本分布无效；missingversion当legacy/预算仅截写不截计数。同级agy修订N001/SOL-agy-n004-correction.log，不重复RPC、不停PID1981。

STRK首交付QA未通过（1次）：e6b168c8 / N001/STRK-agy-hosted-1.log；未知限额却delay.4=2.5rps，二级TERM核实自己的研究PID9589并确认退出；Ekubo标签+同事件selector双计2DEX，TransferABI与窗口仍需核验。同级agy修订N001/STRK-agy-revision-1.log，纠偏前不恢复原速率。

N004验收通过：d5a0f9f源 / 81772077主线；二级2项测试OK；169-slot权威快照；旧117slot混计划外26作废。XLM修订98e92582源 / 52bf624e主线；2项issuer/stroops复跑通过，完整账本PSU抽样采集中。STRK第2次agyQA失败0acb：候选is_atomic_arb=true、selector无合约身份仍当Swap、未定dust/缺fee0；升luna strk_final_audit做raw核验及小修，旧采集仅raw作为依据。

N001汇总验收：主线35fd69b9 / REPORT-T001；完成UTC17:14Z。STRK第二次agyQA失败后luna795b8b7a主线e33edc0e，二级2项定向OK+3原始receipt sender/fee/gzipSHA复核；旧parser raw最终重放。XLM初次luna会计误分类tx/pay和next.href完整性，二级独立6375/4805数核对后退回修正；原会计目录final_accounting_20261010T171329Z无效不能引用最终结果。N002各采集未重置deadline，N003未完成。

XLM最终luna子集会计final_accounting_20261009T172009Z，二级3RPCgzip+effects/fee bump实际复核；3同actor-feepayernet492/419/862stroops，不外推。文档8a5d2e48。全部三级已结束；N002五链后台独立有界采集继续，N003未完成；下一接手HANDOFF_20261009T1722Z.md+STATE快照，不能重置deadline。

| 2026-10-09T18:06:49.278759+00:00 | N005 成本纪律/watcher | agy gemini-3.8-flash-high | nevm/cost-watcher / wt-nevm-cost-watcher | 已派、待notify | 编码第一手按新PROTOCOL默认；不启luna、不用模型监督；独立复审最多2轮 |

N006最新裁决：N005远端断连未交付已纠正，实际调度脚本N006/runner.py负责通知+自动接续，不再让已有完结采集无人处理。
| 2026-10-09T19:13:02.933910+00:00 | N006-SOL会计/归因 | agy gemini-3.8-flash-high | nevm/n006-sol / wt-nevm-n006-sol | ACCOUNTING_RUNNING | 会计第一手按用户新成本纪律；完整数据立即开工，未结束采集由脚本接续，非模型监督 |
| 2026-10-09T19:13:02.933910+00:00 | N006-XRPL会计/归因 | agy gemini-3.8-flash-high | nevm/n006-xrpl / wt-nevm-n006-xrpl | ACCOUNTING_RUNNING | 会计第一手按用户新成本纪律；完整数据立即开工，未结束采集由脚本接续，非模型监督 |
| 2026-10-09T19:13:02.933910+00:00 | N006-SEI会计/归因 | agy gemini-3.8-flash-high | nevm/n006-sei / wt-nevm-n006-sei | ACCOUNTING_RUNNING | 会计第一手按用户新成本纪律；完整数据立即开工，未结束采集由脚本接续，非模型监督 |
| 2026-10-09T19:13:02.933910+00:00 | N006-SUI会计/归因 | agy gemini-3.8-flash-high | nevm/n006-sui / wt-nevm-n006-sui | SCRIPT_WAITING | 会计第一手按用户新成本纪律；完整数据立即开工，未结束采集由脚本接续，非模型监督 |
| 2026-10-09T19:13:02.933910+00:00 | N006-STRK会计/归因 | agy gemini-3.8-flash-high | nevm/n006-strk / wt-nevm-n006-strk | SCRIPT_WAITING | 会计第一手按用户新成本纪律；完整数据立即开工，未结束采集由脚本接续，非模型监督 |
| 2026-10-09T19:13:02.933910+00:00 | N006-XLM会计/归因 | agy gemini-3.8-flash-high | nevm/n006-xlm / wt-nevm-n006-xlm | ACCOUNTING_RUNNING | 会计第一手按用户新成本纪律；完整数据立即开工，未结束采集由脚本接续，非模型监督 |

N007第一轮：四链raw样本已核，整表退修，保守行已写N003；审计见N007_T2_REVIEW_CN.md。
| 2026-10-09T19:39:02.210137+00:00 | N007-SOL第一轮纠正 | agy gemini-3.8-flash-high | nevm/n006-sol | 修订已派，原汇总未采信 | 会计按成本纪律默认high；第二轮复审后仍不一致交一级，不开第三轮 |
| 2026-10-09T19:39:02.210137+00:00 | N007-XRPL第一轮纠正 | agy gemini-3.8-flash-high | nevm/n006-xrpl | 修订已派，原汇总未采信 | 会计按成本纪律默认high；第二轮复审后仍不一致交一级，不开第三轮 |
| 2026-10-09T19:39:02.210137+00:00 | N007-SEI第一轮纠正 | agy gemini-3.8-flash-high | nevm/n006-sei | 修订已派，原汇总未采信 | 会计按成本纪律默认high；第二轮复审后仍不一致交一级，不开第三轮 |
| 2026-10-09T19:39:02.210137+00:00 | N007-XLM第一轮纠正 | agy gemini-3.8-flash-high | nevm/n006-xlm | 修订已派，原汇总未采信 | 会计按成本纪律默认high；第二轮复审后仍不一致交一级，不开第三轮 |

| 2026-10-09T19:44:11.015241+00:00 | N007-SEI第二轮验收 | 二级抽查；三级agy flash-high源0acafeae | nevm/n006-sei | T2c有限附录验收；严格净利待证 | 已到独立复审2轮上限；全部48候选原Transfer/gas重算一致，未复跑大Bootstrap；不再派第3轮 |

| 2026-10-09T19:46:24.393117+00:00 | N007-XRPL第二轮 | 二级实际抽查；三级agy flash-high源d1176f28 | nevm/n006-xrpl | ESCALATED，三排除金额过/整表不过 | 已到2轮独立复审上限，成交覆盖/价格窗口缺口交一级，不再第3轮 |
| 2026-10-09T19:49:38.407920+00:00 | N008-XRPL正向已定价上界 | agy gemini-3.8-flash-high | nevm/n008-xrpl | 已派（STRK脚本接续） | 用户明确六链上界优先，会计默认high；XRPL30min一次终裁，不再独立复审；无模型监督 |
| 2026-10-09T19:49:38.407920+00:00 | N008-SOL正向已定价上界 | agy gemini-3.8-flash-high | nevm/n008-sol | 已派（STRK脚本接续） | 用户明确六链上界优先，会计默认high；XRPL30min一次终裁，不再独立复审；无模型监督 |
| 2026-10-09T19:49:38.407920+00:00 | N008-SEI正向已定价上界 | agy gemini-3.8-flash-high | nevm/n008-sei | 已派（STRK脚本接续） | 用户明确六链上界优先，会计默认high；XRPL30min一次终裁，不再独立复审；无模型监督 |
| 2026-10-09T19:49:38.407920+00:00 | N008-XLM正向已定价上界 | agy gemini-3.8-flash-high | nevm/n008-xlm | 已派（STRK脚本接续） | 用户明确六链上界优先，会计默认high；XRPL30min一次终裁，不再独立复审；无模型监督 |
| 2026-10-09T19:49:38.407920+00:00 | N008-SUI正向已定价上界 | agy gemini-3.8-flash-high | nevm/n008-sui | 已派（STRK脚本接续） | 用户明确六链上界优先，会计默认high；XRPL30min一次终裁，不再独立复审；无模型监督 |
| 2026-10-09T19:49:38.407920+00:00 | N008-STRK正向已定价上界 | agy gemini-3.8-flash-high | nevm/n008-strk | 已派（STRK脚本接续） | 用户明确六链上界优先，会计默认high；XRPL30min一次终裁，不再独立复审；无模型监督 |
| 2026-10-09T20:01:38.539666+00:00 | N008-XRPL交付登记 | agy flash-high；二级JSON/权重对账 | nevm/n008-xrpl | PRECISION_REQUIRED_FINAL_SCREEN_NO_REVIEW | 上界8357991.95USD/day≥100不能判关；XRPL依裁决不再复审；SUI沿用既有N006第2次会计 |
| 2026-10-09T20:01:38.539666+00:00 | N008-SUI交付登记 | agy flash-high；二级JSON/权重对账 | nevm/n008-sui | PRECISION_REQUIRED_EXISTING_ACCOUNTING_RUNNING | 上界925356501.78USD/day≥100不能判关；XRPL依裁决不再复审；SUI沿用既有N006第2次会计 |
| 2026-10-09T20:05:41.494366+00:00 | N009-SOL循环A正差上界重算 | agy gemini-3.8-flash-high | nevm/n009-sol | 已派独立30min有限任务 | 一级改定义，新目标；只算同A循环/中间dust/2DEX，不沿用N008普通正入账；无模型监督 |
| 2026-10-09T20:05:41.494366+00:00 | N009-XRPL循环A正差上界重算 | agy gemini-3.8-flash-high | nevm/n009-xrpl | 已派独立30min有限任务 | 一级改定义，新目标；只算同A循环/中间dust/2DEX，不沿用N008普通正入账；无模型监督 |
| 2026-10-09T20:05:41.494366+00:00 | N009-SUI循环A正差上界重算 | agy gemini-3.8-flash-high | nevm/n009-sui | 已派独立30min有限任务 | 一级改定义，新目标；只算同A循环/中间dust/2DEX，不沿用N008普通正入账；无模型监督 |
| 2026-10-09T20:05:41.494366+00:00 | N009-STRK循环A正差上界重算 | agy gemini-3.8-flash-high | nevm/n009-strk | 已派独立30min有限任务 | 一级改定义，新目标；只算同A循环/中间dust/2DEX，不沿用N008普通正入账；无模型监督 |
| 2026-10-09T20:05:41.494366+00:00 | N009-SEI循环A正差上界重算 | agy gemini-3.8-flash-high | nevm/n009-sei | 已派独立30min有限任务 | 一级改定义，新目标；只算同A循环/中间dust/2DEX，不沿用N008普通正入账；无模型监督 |
| 2026-10-09T20:05:41.494366+00:00 | N009-XLM循环A正差上界重算 | agy gemini-3.8-flash-high | nevm/n009-xlm | 已派独立30min有限任务 | 一级改定义，新目标；只算同A循环/中间dust/2DEX，不沿用N008普通正入账；无模型监督 |
| 2026-10-09T20:08:14.425681+00:00 | N010六链可达/设施成本/FOMO资料 | agy gemini-3.8-flash-medium | nevm/n010-access-cost | 已派30min有限研究 | 非编码桌面资料默认medium节约GPT，一任务统筹六链，不开六独立费用研究；比例门槛替代绝对100门槛 |
| 2026-10-09T20:09:49.117605+00:00 | STRK N006三例抽查/N010接续 | 二级仅原样本核实，三级原agyhigh8ca78eaa | nevm/n006-strk | 原三例PASS/整表待证 | 新N009循环重算已独立派，不额外开启精修模型；最新N010取消100绝对门槛 |
| 2026-10-09T20:25:10.591897+00:00 | N009六链/N010有限验收 | 二级仅抽样与证据规范化；原agy high/medium | 六链SHA见T2-SOURCE-REGISTER | 限定登记/三链未验收 | 不把候选上界当可达收益；取消100绝对闸门；执行月成本UNKNOWN |
| 2026-10-09T20:25:10.591897+00:00 | N009-SOL唯一修订 | agy gemini-3.8-flash-high | nevm/n009-sol | 已派，20:35:44Z截止 | 会计编码默认high；第一验收指出实际问题；无额外独立审/模型监督/重新采集 |
| 2026-10-09T20:25:10.591897+00:00 | N009-SUI唯一修订 | agy gemini-3.8-flash-high | nevm/n009-sui | 已派，20:35:44Z截止 | 会计编码默认high；第一验收指出实际问题；无额外独立审/模型监督/重新采集 |
| 2026-10-09T20:25:10.591897+00:00 | N009-STRK唯一修订 | agy gemini-3.8-flash-high | nevm/n009-strk | 已派，20:35:44Z截止 | 会计编码默认high；第一验收指出实际问题；无额外独立审/模型监督/重新采集 |
| 2026-10-09T20:28:02.174710+00:00 | N011六链90天成交量代理/公开报价 | agy gemini-3.8-flash-medium | nevm/n011-volume-cost | 已派30min，PID98454 | 用户指定一执行器覆盖六链；桌面medium；无模型监督 |
| 2026-10-09T20:38:07.342060+00:00 | N009-SOL截止验收 | 原agy flash-high；二级有限raw核实 | nevm/n009-sol | rc124/部分或缺失，未合并 | 不重置预算、不第三审；见REPORT-T016；N011独立继续 |
| 2026-10-09T20:38:07.342060+00:00 | N009-SUI截止验收 | 原agy flash-high；二级有限raw核实 | nevm/n009-sui | rc124/部分或缺失，未合并 | 不重置预算、不第三审；见REPORT-T016；N011独立继续 |
| 2026-10-09T20:38:07.342060+00:00 | N009-STRK截止验收 | 原agy flash-high；二级有限raw核实 | nevm/n009-strk | rc124/部分或缺失，未合并 | 不重置预算、不第三审；见REPORT-T016；N011独立继续 |
| 2026-10-09T20:42:42.308076+00:00 | N011限定验收 | 原agy flash-medium；二级cache/计算核实 | nevm/n011-volume-cost d1cf6d81 | 六链代理PASS/报价修正 | 不增加模型；N003补三列但净覆盖比UNKNOWN |
| 2026-10-09T20:42:42.308076+00:00 | N012-SOL严格逐笔/top20/聚类 | codex gpt-6-luna medium | nevm/n012-sol | 已派45min，21:25Z截止 | 用户N012明确agy两败升级；编码非监督；无第三审 |
| 2026-10-09T20:42:42.308076+00:00 | N012-SUI严格逐笔/top20/聚类 | codex gpt-6-luna medium | nevm/n012-sui | 已派45min，21:25Z截止 | 用户N012明确agy两败升级；编码非监督；无第三审 |
| 2026-10-09T20:53:59.052669+00:00 | N012-SOL限定验收 | luna medium原执行器；二级3raw/聚合核实 | nevm/n012-sol d360474c | LIMITED_ACCEPTED | 实际样本exit0；总体未知缺口保留；六链初版交一级 |
| 2026-10-09T20:53:59.052669+00:00 | N012-SUI限定验收 | luna medium原执行器；二级3raw/聚合核实 | nevm/n012-sui 8b9da236 | LIMITED_ACCEPTED | 实际样本exit0；总体未知缺口保留；六链初版交一级 |
| 2026-10-09T20:58:10.528373+00:00 | N013 SOL净利/长尾 | codex gpt-6-luna medium | nevm/n013-sol | 已派60min至2026-10-09T21:56:39Z | 用户明确授权；单一编码/会计执行器，无模型监督；其余五链停止模型投入 |
| 2026-10-09T22:04:42.273813+00:00 | N013 SOL验收 | luna medium原执行器；二级3raw/聚合核实 | nevm/n013-sol 697bb2c3 | LIMITED_DONE截止前交付 | 已知净额1096.88/day、5signer10–300；可达UNKNOWN，长尾复核建议交一级 |
| 2026-10-09T22:07:49.724228+00:00 | N014 SOL14>=10/day画像 | agy gemini-3.8-flash-high | nevm/n014-sol-profiles | 已派30min至2026-10-09T22:37:11.363086+00:00 | 用户指定high最后一次；五链不增模型，完成后HANDOFF收工 |
| 2026-10-09T22:19:57.680391+00:00 | N014最终限定验收/HANDOFF | 原agy flash-high；二级14对账+3raw核实 | nevm/n014-sol-profiles 49d3c729 | LIMITED_DONE/今晚收工 | 旧SHA与未证机制修正；未合硬编码工具；六链待命不增模型 |
| 2026-10-10T11:35:00.800145+00:00 | 执行器升级阶梯v2登记 | 二级仅规则核对；无三级执行器 | 当前本线 | DONE/下个新任务生效 | medium→high→luna medium→luna high每档1次；失败证据逐次登记，spec歧义/小返修不算升级；N014不重开 |
| 2026-10-10T20:43:42.860593+00:00 | N015-HYPERCORE首批普查 | agy gemini-3.8-flash-medium | nevm/n015-hypercore | RUNNING pid72145 deadline2026-10-10T21:28:21.705096+00:00 | 用户N015六链45min并行；v2首档，无失败升级；独立runner+shell守护，完成通知后验收接续 |
| 2026-10-10T20:43:42.860593+00:00 | N015-APTOS首批普查 | agy gemini-3.8-flash-medium | nevm/n015-aptos | RUNNING pid72159 deadline2026-10-10T21:28:22.430873+00:00 | 用户N015六链45min并行；v2首档，无失败升级；独立runner+shell守护，完成通知后验收接续 |
| 2026-10-10T20:43:42.860593+00:00 | N015-TON首批普查 | agy gemini-3.8-flash-medium | nevm/n015-ton | RUNNING pid72180 deadline2026-10-10T21:28:23.276754+00:00 | 用户N015六链45min并行；v2首档，无失败升级；独立runner+shell守护，完成通知后验收接续 |
| 2026-10-10T20:43:42.860593+00:00 | N015-TRON首批普查 | agy gemini-3.8-flash-medium | nevm/n015-tron | RUNNING pid72231 deadline2026-10-10T21:28:24.357753+00:00 | 用户N015六链45min并行；v2首档，无失败升级；独立runner+shell守护，完成通知后验收接续 |
| 2026-10-10T20:43:42.860593+00:00 | N015-COSMOS首批普查 | agy gemini-3.8-flash-medium | nevm/n015-cosmos | RUNNING pid72271 deadline2026-10-10T21:28:25.409242+00:00 | 用户N015六链45min并行；v2首档，无失败升级；独立runner+shell守护，完成通知后验收接续 |
| 2026-10-10T20:43:42.860593+00:00 | N015-NEAR首批普查 | agy gemini-3.8-flash-medium | nevm/n015-near | RUNNING pid72306 deadline2026-10-10T21:28:26.277511+00:00 | 用户N015六链45min并行；v2首档，无失败升级；独立runner+shell守护，完成通知后验收接续 |
| 2026-10-10T20:58:02.042217+00:00 | N015-HYPERCORE medium验收/升级 | agy flash-medium FAIL→flash-high一次 | nevm/n015-hypercore | HIGH_RUNNING runner79873 watcher79874 | 不可用：候选金额/gas/top1硬编码且缺receipt；T2-MEDIUM-FAIL.json；其他5项仍在跑，不接受旧数 |
| 2026-10-10T21:00:36.565934+00:00 | N015-TONmedium验收/升级 | flash-medium FAIL→agy flash-high一次 | nevm/n015-ton | HIGH_RUNNING runner81578/watcher81579 | 3排除raw核实；普查不可用，见T2-MEDIUM-FAIL.json，保留缓存重算，不采worker自判 |
| 2026-10-10T21:00:36.571786+00:00 | N015-TRONmedium验收/升级 | flash-medium FAIL→agy flash-high一次 | nevm/n015-tron | HIGH_RUNNING runner81580/watcher81581 | 3排除raw核实；普查不可用，见T2-MEDIUM-FAIL.json，保留缓存重算，不采worker自判 |
| 2026-10-10T21:01:41.361240+00:00 | N015-APTOS验收/升级 | flash-medium FAIL→flash-high一次 | nevm/n015-aptos | HIGH_RUNNING runner82451 | actual_profit事件不是A闭环证据，top1单笔冒充聚类；3raw仅sender/gas/status核实；T2-MEDIUM-FAIL.json |
| 2026-10-10T21:12:24.387271+00:00 | N015-HyperCore high验收/升级 | agy high FAIL→codex gpt-6-luna medium一次 | nevm/n015-hypercore-luna | RUNNING runner87978/watcher87979 | 两档不可用；3receipt signer Aout均0仍称strict且硬编码，HIGH/T2-HIGH-FAIL.json；45min冻结缓存实现非第三复审 |
| 2026-10-10T21:16:48.777224+00:00 | N015-NEAR接续 | agy gemini-3.8-flash-high | nevm/n015-near | RUNNING runner90047/watcher90048 | medium FAIL raw未落盘/循环与失败费不成立，T2-MEDIUM-FAIL.json；45min有限守护 |
| 2026-10-10T21:16:49.867556+00:00 | N015-ALGORAND接续 | agy gemini-3.8-flash-medium | nevm/n015-algorand | RUNNING runner90076/watcher90077 | HyperCore三缓存限定验收后立即补派未触达Algorand，原子group/低费机制适合广覆盖；v2首档；45min有限守护 |
| 2026-10-10T21:16:49.867556+00:00 | N015-HyperCore luna验收 | 原luna medium；二级3raw+离线变异 | nevm/n015-hypercore-luna 8cd56914 | LIMITED_DONE/接续Algorand | 0/3严格已证不推总体0，3gas/Transfer实核；两行A出入总额小修；可达/净额UNKNOWN |
| 2026-10-10T21:22:41.350095+00:00 | N015-TRON high验收/升级 | agy high FAIL→codex gpt-6-luna medium一次 | nevm/n015-tron-luna | RUNNING runner94636/watcher94637 | v2两失败，HIGH/T2-HIGH-FAIL.json；实施缓存账本，非第三独立审，45min |
| 2026-10-10T21:22:41.928892+00:00 | N015-TON high验收/升级 | agy high FAIL→codex gpt-6-luna medium一次 | nevm/n015-ton-luna | RUNNING runner94831/watcher94832 | v2两失败，HIGH/T2-HIGH-FAIL.json；实施缓存账本，非第三独立审，45min |
| 2026-10-10T21:22:42.591918+00:00 | N015-APTOS high验收/升级 | agy high FAIL→codex gpt-6-luna medium一次 | nevm/n015-aptos-luna | RUNNING runner95036/watcher95037 | v2两失败，HIGH/T2-HIGH-FAIL.json；实施缓存账本，非第三独立审，45min |
| 2026-10-10T21:26:13.318001+00:00 | N015第二批HYDRATION | agy flash-medium首次 | nevm/n015-hydration | RUNNING runner98782/watcher98783 | 未触达生态/不同原子账本与3/4跳路由；首批限定验收后按用户广覆盖授权立即接续，45min |
| 2026-10-10T21:26:13.821540+00:00 | N015第二批CARDANO | agy flash-medium首次 | nevm/n015-cardano | RUNNING runner98800/watcher98801 | 未触达生态/不同原子账本与3/4跳路由；首批限定验收后按用户广覆盖授权立即接续，45min |
| 2026-10-10T21:26:14.382404+00:00 | N015第二批MULTIVERSX | agy flash-medium首次 | nevm/n015-multiversx | RUNNING runner98822/watcher98823 | 未触达生态/不同原子账本与3/4跳路由；首批限定验收后按用户广覆盖授权立即接续，45min |

| 2026-10-10T21:30:02.375671+00:00 | N015-TON有限验收 | 原LUNA_MEDIUM；二级3raw核实 | source 67338c60 | LIMITED_FROZEN_MESSAGES_FEES_ACCEPTED | 3raw账户/hash/费用/SHA匹配；离线正1负5；4真实输入缺资产字段保持UNKNOWN；总体/净额UNKNOWN；不额外独立复审 |

| 2026-10-10T21:30:02.375671+00:00 | N015-APTOS有限验收 | 原LUNA_MEDIUM；二级3raw核实 | source 449c9b20 | LIMITED_FROZEN_ACTOR_FEES_ACCEPTED | 3raw sender/status/hash/gas匹配；离线正1负5；未实现完整Move资产解码；总体/净额UNKNOWN；不额外独立复审 |

| 2026-10-10T21:30:02.375671+00:00 | N015-NEAR有限验收 | 原HIGH；二级3raw核实 | source 7c12ae10 | LIMITED_RAW_EXCLUSIONS_ACCEPTED | 3raw SHA/signer/receipt费用匹配；离线验证exit0及4变异；不导入通用检测器；总体/净额UNKNOWN；不额外独立复审 |

| 2026-10-10T21:30:02.375671+00:00 | N015-TRON有限验收 | 原LUNA_MEDIUM；二级3raw核实 | source d29f5ba5 | LIMITED_SIGNER_TOKEN_CACHE_ACCEPTED | 3raw SHA/owner/gross出入/fee独立重算PASS；离线变异+小缓存全量重算exit0；总体/净额UNKNOWN；不额外独立复审 |

| 2026-10-10T21:30:02.375671+00:00 | N015-COSMOS medium拒收升级 | medium FAIL→agy flash-high一次 | nevm/n015-cosmos | HIGH_RUNNING | 只存meta未存RPC响应；借还/利润未断言，Injective字面量0；T2-MEDIUM-FAIL.json；补原始证据45min |

| 2026-10-10T21:37:01.506185+00:00 | N015-Algorand验收升级 | agy flash-medium FAIL→flash-high一次 | nevm/n015-algorand sourceb0b1d367 | HIGH_RUNNING截止2026-10-10T22:21:32.342212+00:00 | 3raw字段/SHA已核；native fee混闭环判据、无gross出入/实际DEX/真实抽样覆盖；T2-MEDIUM-FAIL.json |

| 2026-10-10T21:42:35.112952+00:00 | N015-MultiversX验收升级 | flash-medium FAIL→agy flash-high一次 | nevm/n015-multiversx source83a364e6 | HIGH_RUNNING截止2026-10-10T22:27:08.439581+00:00 | receiver dust替代owner误判复现；collector/verify不一致、100背景未采；3raw batch身份已核；T2-MEDIUM-FAIL.json |

| 2026-10-10T21:44:40.998529+00:00 | N015-Cosmos high验收升级 | agy high FAIL→codex gpt-6-luna medium一次 | nevm/n015-cosmos-luna sourcef068fbd4 | RUNNING截止2026-10-10T22:29:12.594204+00:00 | 2未成交订单+赠款无A出误判已复现，3raw ledger核实；HIGH/T2-HIGH-FAIL.json；冻结缓存45min实施非第三独立审 |

| 2026-10-10T21:46:34.511077+00:00 | N015-Algorand high有限验收 | 原agy high；二级3raw递归ledger | source010cf33a | LIMITED_RECURSIVE_GROUP_LEDGER_ACCEPTED | 金库净2703raw/外部fee14000microALGO；ownership/USD/总体UNKNOWN；不合通用engine；立即接Flow |
| 2026-10-10T21:46:34.511077+00:00 | N015-Flow未触达接续 | agy gemini-3.8-flash-medium首档 | nevm/n015-flow | RUNNING截止2026-10-10T22:31:02.555134+00:00 | 用户广覆盖授权；Cadence资源与EVM不同执行域/3四跳，免费可得性先核，45min有限runner+watcher |

| 2026-10-10T21:48:30.865115+00:00 | N015-Hydration medium验收升级 | flash-medium FAIL→agy flash-high一次 | nevm/n015-hydration source9b65f39d | HIGH_RUNNING截止2026-10-10T22:33:04.424872+00:00 | strict0/量代理硬编码、41非空块不证1508全覆盖；3hex一致性过/解码UNKNOWN；T2-MEDIUM-FAIL.json |

| 2026-10-10T21:51:08.786942+00:00 | N015-Cardano medium失败升级 | flash-medium FAIL→agy flash-high一次 | nevm/n015-cardano source8f03d763 | HIGH_RUNNING截止2026-10-10T22:35:06.674946+00:00 | rc3 grpc远端中断无RESULT/DELIVERY；T2-MEDIUM-FAIL.json；未跟踪文件保留 |
| 2026-10-10T21:51:08.786942+00:00 | N015-Cosmos luna有限验收 | 原codex luna medium；二级3raw/缓存计数 | source58f93e46 | LIMITED_FROZEN_ACTOR_TRANSFER_LEDGER_ACCEPTED | 五测试exit0/3gross多币ledger核实，detector0/2不外推/日净UNKNOWN；接Tezos |
| 2026-10-10T21:51:08.786942+00:00 | N015-Tezos未触达接续 | agy flash-medium首档 | nevm/n015-tezos | RUNNING截止2026-10-10T22:35:07.754777+00:00 | 用户广覆盖授权；原生Michelson/FA资产与internal operations不同账本，45min免key免费read可得性/实际循环 |

| 2026-10-10T21:52:36.670180+00:00 | N015-MultiversX high验收升级 | agy high FAIL→codex gpt-6-luna medium一次 | nevm/n015-multiversx-luna sourcef634346b | RUNNING截止2026-10-10T22:37:09.075907+00:00 | 重复event+跨shard空SCR误判复现；3冻结raw核实；HIGH/T2-HIGH-FAIL.json；45min只读离线实施非第三独立审 |

| 2026-10-10T22:01:15.384628+00:00 | N015-MultiversX luna有限验收 | 原luna medium；二级3raw核实 | sourceeadadb36 | LIMITED_RAW_OPERATIONS_UNKNOWN_GATE_ACCEPTED | UNKNOWN2/失败排除1；raw缺identifier不猜，成功/失败费用分列；全链/日净UNKNOWN，接IOTA |
| 2026-10-10T22:01:15.384628+00:00 | N015-Flow medium验收升级 | flash-medium FAIL→agy flash-high一次 | nevm/n015-flow sourcec94417b3 | HIGH_RUNNING截止2026-10-10T22:45:37.354539+00:00 | 3raw receipt核实；原AST gate未用status/2DEX/dust误判复现，Cadence无执行账本；T2-MEDIUM-FAIL.json |
| 2026-10-10T22:01:15.384628+00:00 | N015-IOTA未触达接续 | agy flash-medium首档 | nevm/n015-iota | RUNNING截止2026-10-10T22:45:37.354517+00:00 | 用户广覆盖授权；官方核当前协议/执行模型，免key公开数据/实际owner资产循环，45min有界 |

| 2026-10-10T22:04:50.905550+00:00 | N015-Tezos medium验收升级 | flash-medium FAIL→agy flash-high一次 | nevm/n015-tezos sourcefc7a5dc8 | HIGH_RUNNING截止2026-10-10T22:49:21.625115+00:00 | 3raw精确operation/token账本重现；原AST failed+dust999999999仍strict，identity/actualDEX缺证；T2-MEDIUM-FAIL.json |

| 2026-10-10T22:07:29.452252+00:00 | N015-Cardano high有限验收 | 原agy high；二级16SHA/3raw核实 | source910e025e | LIMITED_CACHED_UTXO_FEE_LEDGER_ACCEPTED | 缓存200总fee39488964lovelace/3守恒；全资产/2实际DEX/总体日净UNKNOWN，不合ADA-only检测器，接Neo |
| 2026-10-10T22:07:29.452252+00:00 | N015-Hydration high失败升级 | high FAIL→codex gpt-6-luna medium一次 | nevm/n015-hydration-luna | RUNNING截止2026-10-10T22:51:25.291530+00:00 | rc3 grpc；HEAD/交付仍medium陈旧无新产物，HIGH/T2-HIGH-FAIL.json；45min冻结离线 |
| 2026-10-10T22:07:29.452252+00:00 | N015-Neo未触达接续 | agy flash-medium首档 | nevm/n015-neo | RUNNING截止2026-10-10T22:51:25.294113+00:00 | 用户广覆盖授权；Neo N3/NEP17/applicationlog不同执行模型，官方免keyread先核，45min有界 |

| 2026-10-10T22:12:02.718148+00:00 | N015-Hydration luna有限验收 | 原luna medium；二级3hex/SHA+6tests核实 | sourcea3ff0427 | LIMITED_FROZEN_HEX_DERIVED_FIELDS_UNKNOWN_ACCEPTED | 两轮后自主部分接受；全链/会计UNKNOWN，不合检测器，接Stacks |
| 2026-10-10T22:12:02.718148+00:00 | N015-Stacks未触达接续 | agy flash-medium首档 | nevm/n015-stacks | RUNNING截止2026-10-10T22:55:23.790501+00:00 | 用户广覆盖授权；Clarity/STX/FT不同执行模型，免keyread，45min；3实际运行 |

| 2026-10-10T22:14:29.987037+00:00 | N015-FLOW high部分验收 | 原agy high；二级3raw与测试核实 | sourcebd20daaa | LIMITED_RAW_GROSS_LEDGER_ACCEPTED | 22:12Z自主部分接受；完整DEX/全链/日净UNKNOWN，不合检测器，下一未触达接续 |

| 2026-10-10T22:14:29.987037+00:00 | N015-TEZOS high部分验收 | 原agy high；二级3raw与测试核实 | source479e5531 | LIMITED_RAW_GROSS_LEDGER_ACCEPTED | 22:12Z自主部分接受；完整DEX/全链/日净UNKNOWN，不合检测器，下一未触达接续 |

| 2026-10-10T22:14:29.987037+00:00 | N015-KADENA未触达接续 | agy flash-medium首档45min | nevm/n015-kadena | RUNNING截止2026-10-10T22:58:55.651798+00:00 | 用户广覆盖授权；不同原生执行账本/DEX生态，先官方协议与免key数据可得性，完整raw，UNKNOWN允许 |

| 2026-10-10T22:14:29.987037+00:00 | N015-VAULTA未触达接续 | agy flash-medium首档45min | nevm/n015-vaulta | RUNNING截止2026-10-10T22:58:56.131300+00:00 | 用户广覆盖授权；不同原生执行账本/DEX生态，先官方协议与免key数据可得性，完整raw，UNKNOWN允许 |

| 2026-10-10T22:21:32.096959+00:00 | N015-KADENA资源阻塞与接续 | agy medium rc3配额→误派high同配额；已纠正不计实现失败 | nevm/n015-kadena | BLOCKED_QUOTA / high queued 23:01:31Z | 两档429无交付，非grpc实现错误；不转luna绕过，HIGH/QUOTA_RESUME脚本定时一次，45min从实际启动计 |

| 2026-10-10T22:21:32.096959+00:00 | N015-VAULTA资源阻塞与接续 | agy medium rc3配额→误派high同配额；已纠正不计实现失败 | nevm/n015-vaulta | BLOCKED_QUOTA / high queued 23:01:31Z | 两档429无交付，非grpc实现错误；不转luna绕过，HIGH/QUOTA_RESUME脚本定时一次，45min从实际启动计 |

| 2026-10-10T22:21:32.096959+00:00 | N015-IOTA资源阻塞与接续 | agy medium rc3配额→误派high同配额；已纠正不计实现失败 | nevm/n015-iota | BLOCKED_QUOTA / high queued 23:01:31Z | 两档429无交付，非grpc实现错误；不转luna绕过，HIGH/QUOTA_RESUME脚本定时一次，45min从实际启动计 |

| 2026-10-10T22:21:32.096959+00:00 | N015-Neo首次验收升级 | flash-medium strict detector FAIL→flash-high首档排队 | nevm/n015-neo source430ce852 | QUEUED23:01:31Z | 3raw账本核实/5tests+verify exit0；Transfer数除2估DEX不可用，先冻结修复；agy配额阻塞，不转luna |

| 2026-10-10T22:28:00.709995+00:00 | N015-Stacks配额退出恢复 | agy flash-medium同档资源恢复，不升级 | nevm/n015-stacks HEAD6409e553 | BLOCKED_QUOTA / QUEUED23:01:31Z | rc3/429无交付；231文件仅库存，2partial脚本保留；T045 scheduler PID21048一次45min，原四队列保留 |

| 2026-10-10T23:01:51.765843+00:00 | N015-KADENA/HIGH/QUOTA_RESUME配额恢复实启 | gemini-3.8-flash-high，沿已登记队列 | wt-nevm-n015-kadena | RUNNING PID28707 截止2026-10-10T23:46:31.077214+00:00 | STARTED/DISPATCH/kill0/无ENDED与watcher核实，资源恢复非新升级；研究产出尚未验收 |

| 2026-10-10T23:01:51.765843+00:00 | N015-VAULTA/HIGH/QUOTA_RESUME配额恢复实启 | gemini-3.8-flash-high，沿已登记队列 | wt-nevm-n015-vaulta | RUNNING PID28716 截止2026-10-10T23:46:31.088840+00:00 | STARTED/DISPATCH/kill0/无ENDED与watcher核实，资源恢复非新升级；研究产出尚未验收 |

| 2026-10-10T23:01:51.765843+00:00 | N015-IOTA/HIGH/QUOTA_RESUME配额恢复实启 | gemini-3.8-flash-high，沿已登记队列 | wt-nevm-n015-iota | RUNNING PID28711 截止2026-10-10T23:46:31.086324+00:00 | STARTED/DISPATCH/kill0/无ENDED与watcher核实，资源恢复非新升级；研究产出尚未验收 |

| 2026-10-10T23:01:51.765843+00:00 | N015-NEO/HIGH配额恢复实启 | gemini-3.8-flash-high，沿已登记队列 | wt-nevm-n015-neo | RUNNING PID28714 截止2026-10-10T23:46:31.088307+00:00 | STARTED/DISPATCH/kill0/无ENDED与watcher核实，资源恢复非新升级；研究产出尚未验收 |

| 2026-10-10T23:01:51.765843+00:00 | N015-STACKS/QUOTA_RESUME配额恢复实启 | gemini-3.8-flash-medium，沿已登记队列 | wt-nevm-n015-stacks | RUNNING PID28708 截止2026-10-10T23:46:31.077232+00:00 | STARTED/DISPATCH/kill0/无ENDED与watcher核实，资源恢复非新升级；研究产出尚未验收 |

| 2026-10-10T23:09:22.922559+00:00 | N015-Stacks实现失败升级 | medium FAIL→agy flash-high一次45min | nevm/n015-stacks source15c7156e | HIGH_RUNNING截止2026-10-10T23:53:49.161313+00:00 | 3raw SHA/vault账本核实；noDEX赠款误判、13vs8、sponsor/owner缺证，T2-MEDIUM-FAIL.json；冻结修复 |

| 2026-10-10T23:11:13.490961+00:00 | N015-Neo high有限验收 | 原agy high；二级3raw+6tests/verify | source7ac21891 | LIMITED_RAW_NFT_OWNER_FEE_ACCEPTED | 两轮后自主部分接受NFT/owner/fee；全链/日净UNKNOWN，不合通用检测器，接ICP |
| 2026-10-10T23:11:13.490961+00:00 | N015-ICP未触达接续 | agy flash-medium首档45min | nevm/n015-icp | RUNNING截止2026-10-10T23:55:42.340752+00:00 | 用户广覆盖授权；ICRC ledger/principal+subaccount/异步canister不同生态，官方免keyread-only query可得性先核 |

| 2026-10-10T23:15:38.025246+00:00 | N015-KADENA high有限验收 | 原agy high；二级raw/命令核验 | source8c9da699 | LIMITED_PUBLIC_AVAILABILITY_ACCEPTED | 8份原始HTTP SHA独立核实；3DoH返回Status3/NXDOMAIN；官方release/changelog缓存记录2025-11-15T23:26:15Z停块。无真实tx，3合成样本不计真实交易；6合成测试实跑OK。 全链/日净/可达UNKNOWN，接下一未触达链 |

| 2026-10-10T23:15:38.025246+00:00 | N015-IOTA high有限验收 | 原agy high；二级raw/命令核验 | source1d427331 | LIMITED_RAW_GAS_CALL_LEDGER_ACCEPTED | 三raw SHA/sender/status/净gas2000000/2000000/1000000与真实MoveCall/balanceChanges独立核实；verify实跑exit0。swap关键词筛选非实际成交证明，net balance非gross A出回；5864/100%完整覆盖与strict0不采。 全链/日净/可达UNKNOWN，接下一未触达链 |

| 2026-10-10T23:15:38.025246+00:00 | N015-WAVES未触达接续 | agy flash-medium首档45min | nevm/n015-waves | RUNNING截止2026-10-11T00:00:06.542593+00:00 | 用户广覆盖授权；Ride nested invokes或ErgoScript eUTXO不同执行模型，免key历史可得性先核，raw-only+UNKNOWN允许 |

| 2026-10-10T23:15:38.025246+00:00 | N015-ERGO未触达接续 | agy flash-medium首档45min | nevm/n015-ergo | RUNNING截止2026-10-11T00:00:07.055252+00:00 | 用户广覆盖授权；Ride nested invokes或ErgoScript eUTXO不同执行模型，免key历史可得性先核，raw-only+UNKNOWN允许 |

| 2026-10-10T23:17:16.661707+00:00 | N015-Vaulta high部分验收 | 原agy high；二级3raw/实际测试 | sourcec4e0bfad | LIMITED_OUT_OF_WINDOW_TRANSFER_RESOURCE_ACCEPTED | 三原始授权/转账/资源核实，A净5/3与EOS2raw全部窗口外；严格/日净UNKNOWN，不合检测器，接Zilliqa |
| 2026-10-10T23:17:16.661707+00:00 | N015-Zilliqa未触达接续 | agy flash-medium首档45min | nevm/n015-zilliqa | RUNNING截止2026-10-11T00:01:43.133024+00:00 | 用户广覆盖；官方核升级后Scilla/EVM边界，实际免key历史可得性/不同原生执行模型，缺证UNKNOWN允许 |

| 2026-10-10T23:26:11.527878+00:00 | N015-ICP有限raw验收 | 原agy medium；二级3raw/离线命令 | source1e9d57ba | LIMITED_RAW_LEDGER_TRANSFER_FEE_ACCEPTED | 三Rosetta原始block SHA/account/COMPLETED/转账1510000000、10000、136035832390e8s与fee各10000e8s独立核实；account identifier不可倒推已证principal+subaccount/签名者归属。 严格总体/日净UNKNOWN；接未触达 |

| 2026-10-10T23:26:11.527878+00:00 | N015-ERGO有限raw验收 | 原agy medium；二级3raw/离线命令 | source9ed5b5d6 | LIMITED_RAW_BOX_CONSERVATION_ACCEPTED | 三原始block SHA/实际box输入输出金额守恒1225697552、344002820367、832000000nanoERG及首输入地址净变化独立核实；首输入地址非完整策略owner。 严格总体/日净UNKNOWN；接未触达 |

| 2026-10-10T23:26:11.527878+00:00 | N015-Stacks high无交付升级 | medium实际FAIL/high rc3→gpt-6-luna medium一次45min | nevm/n015-stacks-luna | RUNNING截止2026-10-11T00:09:35.571964+00:00 | grpc remote closed，HEAD15c7156e/medium报告陈旧，T2-HIGH-FAIL.json；非配额，冻结离线修复gate/owner/sponsor |

| 2026-10-10T23:26:11.527878+00:00 | N015-RADIX未触达接续 | agy flash-medium首档45min | nevm/n015-radix | RUNNING截止2026-10-11T00:10:17.714345+00:00 | 用户广覆盖授权；resource/vault模型或WASM/mana不同账本，官方免keyread历史可得性先核，缺证UNKNOWN允许 |

| 2026-10-10T23:26:11.527878+00:00 | N015-KOINOS未触达接续 | agy flash-medium首档45min | nevm/n015-koinos | RUNNING截止2026-10-11T00:10:18.224829+00:00 | 用户广覆盖授权；resource/vault模型或WASM/mana不同账本，官方免keyread历史可得性先核，缺证UNKNOWN允许 |

| 2026-10-10T23:29:13.176791+00:00 | N015-Stacks luna有限验收 | 原luna medium；二级3raw/209SHA/6tests | sourceedce7ed6 | LIMITED_FROZEN_EVENTS_OWNER_UNKNOWN_ACCEPTED | unique208/截断19/实际6tests；11线索非已证owner收益，全链UNKNOWN，不合检测器，接Mina |
| 2026-10-10T23:29:13.176791+00:00 | N015-Mina未触达接续 | agy flash-medium首档45min | nevm/n015-mina | RUNNING截止2026-10-11T00:13:40.239647+00:00 | 用户广覆盖授权；zkApp/accountUpdates不同执行模型，官方mainnet免key历史先核，非主网不并，UNKNOWN允许 |

| 2026-10-10T23:38:44.494508+00:00 | N015-KOINOS有限raw验收 | 原agy flash-medium；二级3raw/独立全缓存统计/实际7tests | sourceb1b26bd7 | LIMITED_RAW_BLOCK_PAYER_RESOURCE_ACCEPTED | 1200block/8receipt/RC667219631/实际3482.09s；payer非owner，常量success与gas0不采，全链经济UNKNOWN |
| 2026-10-10T23:38:44.494508+00:00 | N015-HEDERA未触达接续 | agy flash-medium首档45min | nevm/n015-hedera | RUNNING截止2026-10-11T00:21:47.763172+00:00 | 用户广覆盖授权；HTS/consensus/mirror不同模型，免费只读；实际executor39207，watcher39205 |

| 2026-10-10T23:40:54.471150+00:00 | N015-ZILLIQA medium失败→high | agy flash-medium rc3 → flash-high一次45min | nevm/n015-zilliqa | RUNNING截止2026-10-11T00:25:32.541462+00:00 | grpc远端连接关闭，非配额；无RESULT/DELIVERY；34缓存/3raw SHA已核，partial固定延迟断言与实际冲突；T2-MEDIUM-FAIL.json |

| 2026-10-10T23:46:57.662008+00:00 | N015-RADIX medium实际FAIL→high | flash-medium → flash-high一次45min | nevm/n015-radix | RUNNING截止2026-10-11T00:31:33.692660+00:00 | 3raw/4tests实际核实；foreign提款owner仍strictTrue反例复现，旧strict8/净398.14拒收；冻结离线修复，T2-MEDIUM-FAIL.json |

| 2026-10-10T23:49:09.731888+00:00 | N015-WAVES有限raw验收 | 原agy medium；二级267SHA/61block/3raw/实际测试 | source38c3f63d | LIMITED_RAW_RIDE_EXCHANGE_LEDGER_ACCEPTED | 530tx与311非native feeAsset核实，旧全native结论拒收；单层detector不采总体strict0，全链经济UNKNOWN |
| 2026-10-10T23:49:09.731888+00:00 | N015-BCH未触达接续 | agy flash-medium首档45min | nevm/n015-bch | RUNNING截止2026-10-11T00:33:44.836357+00:00 | 用户广覆盖；CashTokens/UTXO/covenant不同模型，免keyprevout/gross/多池成交证据；不足UNKNOWN |

| 2026-10-10T23:51:45.440821+00:00 | N015-ZILLIQA两轮有限接受 | medium rc3/high交付；二级17SHA/真实5在窗 | sourced1452413 | LIMITED_RAW_RPC_ACCEPTED | 旧12等距scope拒收，其余UNKNOWN；按22:12自行接受不第三审 |
| 2026-10-10T23:51:45.440821+00:00 | N015-HEDERA首轮FAIL→high | medium→flash-high一次45min | nevm/n015-hedera | RUNNING截止2026-10-11T00:36:13.205273+00:00 | 175SHA/3raw/3tests已核，B库存损失+空delta仍True反例、payer-owner未证，旧净额拒收；冻结离线 |
| 2026-10-10T23:51:45.440821+00:00 | N015-POLKADOT未触达接续 | flash-medium首档45min | nevm/n015-polkadot | RUNNING截止2026-10-11T00:36:14.341944+00:00 | Asset Hub原生asset-conversion/SCALE模型，区别Hydration；用户广覆盖，免费只读 |

| 2026-10-10T23:53:03.998519+00:00 | N015-MINA有限raw接受 | 原agy medium；二级25SHA/3commands/实际测试 | source24ab6c67 | LIMITED_RAW_GRAPHQL_BLOCK_COMMAND_ACCEPTED | 25block/60user/0zkapp/112.5min，缺HTTPmeta/执行status，费用与全链经济UNKNOWN，拒生态无DEX推断 |
| 2026-10-10T23:53:03.998519+00:00 | N015-ICON未触达接续 | flash-medium首档45min | nevm/n015-icon | RUNNING截止2026-10-11T00:37:39.629408+00:00 | 用户广覆盖，SCORE/IRC2/step fee不同模型；实际executor43462，watcher43460，免费只读 |

| 2026-10-10T23:55:11.636961+00:00 | N015-RADIX两轮有限接受 | 原medium/high；二级63SHA/59raw/3raw/5tests | sourced0ee2f75 | LIMITED_FROZEN_MANIFEST_OWNER_FEE_ACCEPTED | foreign提款修复，成功/失败费用重算；strict9与候选净未扣失败费拒收，按22:12不第三审，其余UNKNOWN |
| 2026-10-10T23:55:11.636961+00:00 | N015-AETERNITY未触达接续 | flash-medium首档45min | nevm/n015-aeternity | RUNNING截止2026-10-11T00:39:46.093362+00:00 | 用户广覆盖；Sophia/FATE/keyblock/microblock/GA不同执行模型，免费只读；executor44693 |

| 2026-10-10T23:59:21.199186+00:00 | N015-HEDERA两轮有限接受 | 原medium/high；二级175SHA/3raw/10calls/3tests | source45380664 | LIMITED_RAW_CONTRACT_TRANSFERS_PAYER_FEES_ACCEPTED | 库存反例修复；5成功/5失败费128027016/28519080tinybar实核，token精度/owner/pool/完整payer未知，源放弃建议不采，不第三审 |
| 2026-10-10T23:59:21.199186+00:00 | N015-VITE未触达接续 | flash-medium首档45min | nevm/n015-vite | RUNNING截止2026-10-11T00:43:52.716646+00:00 | 用户广覆盖，DAG/snapshot/send-receive/ViteX结算不同模型；免费只读，非原子线索分列 |

| 2026-10-11T00:07:29.555303+00:00 | N015-AETERNITY首档FAIL→high | flash-medium→flash-high一次45min | nevm/n015-aeternity | RUNNING截止2026-10-11T00:52:05.096959+00:00 | 72SHA/6699unique/3raw核实；synthetic PASS字面量/7tests只比较字符串；RESULT timestamp与原始摘要冲突，T2-MEDIUM-FAIL.json，冻结离线修复 |

| 2026-10-11T00:11:25.688121+00:00 | N015-VITE有限端点接受 | 原agy medium；二级11SHA/实际4结构tests | source8fc6eb7f | LIMITED_PUBLIC_ENDPOINT_PROBE_ACCEPTED_NO_CHAIN_DATA | 5HTTP200/6本机错误，0真实tx；主网/测试网分列，全局offline/架构无原子循环/报价估计不采，全链UNKNOWN |
| 2026-10-11T00:11:25.688121+00:00 | N015-ONTOLOGY未触达接续 | flash-medium首档45min | nevm/n015-ontology | RUNNING截止2026-10-11T00:56:02.030157+00:00 | 用户广覆盖；Native/NeoVM/WASM/OEP4/ONT-ONG费用与NEO不同，免费只读；executor48922 |

| 2026-10-11T00:14:19.187215+00:00 | N015-AETERNITY两轮有限接受 | 原medium/high，二级72SHA/3raw/7tests | sourcea2f9007f | LIMITED_MDW_GENERATION_TRANSACTION_ACCEPTED | micro/key窗口分列及静态controls已修；6699unique事实接受，其余UNKNOWN、不第三审 |
| 2026-10-11T00:14:19.187215+00:00 | N015-BCH首档FAIL→high | flash-medium→flash-high一次45min | nevm/n015-bch | RUNNING截止2026-10-11T00:58:36.355331+00:00 | 676parsed/666embedded金额守恒/3样本已核；strict常量0、无HTTPraw SHA可比对，T2-MEDIUM-FAIL.json，冻结修复 |
| 2026-10-11T00:14:19.187215+00:00 | N015-THORCHAIN未触达接续 | flash-medium首档45min | nevm/n015-thorchain | RUNNING截止2026-10-11T00:58:37.578928+00:00 | 用户广覆盖原生pool/action结算不同模型，异步只分列线索，不桥/交易，免费只读 |

| 2026-10-11T00:21:41.524681+00:00 | N015-ONTOLOGY历史raw有限接受 | 原medium；二级168block/87event/3raw/6tests | source71820199 | LIMITED_NATIVE_BLOCK_EVENT_PAYER_LEDGER_ACCEPTED | 3580s但窗口约9h旧，raw State1/GasConsumed/ONG transfer事实接受，严格全链/经济UNKNOWN，单域非全网100% |
| 2026-10-11T00:21:41.524681+00:00 | N015-WAX未触达接续 | flash-medium首档45min | nevm/n015-wax | RUNNING截止2026-10-11T01:06:15.389081+00:00 | 用户广覆盖；区别Vaulta网络，原生DEX/NFT/资源payer市场，免费只读，不注册或质押，executor51966 |

| 2026-10-11T00:23:31.339923+00:00 | N015-BCH两轮有限接受 | 原medium/high；二级冻结SHA/666金额/3parsed/actual positive control | source0671715a | LIMITED_PARSED_UTXO_PREVOUT_VALUE_FEE_ACCEPTED | raw HTTP/父prevout未知；循环0改计算但confirmedDEX2字面量拒收，不采总体经济、不第三审 |
| 2026-10-11T00:23:31.339923+00:00 | N015-NULS未触达接续 | flash-medium首档45min | nevm/n015-nuls | RUNNING截止2026-10-11T01:08:05.466587+00:00 | 用户广覆盖，原生多资产coinFrom/coinTo/合约VM，与Nerve分列，免费只读；executor52488 |

| 2026-10-11T00:30:26.834034+00:00 | N015-THORCHAIN T066 | HIGH：flash-high唯一第二轮，仅冻结数据45min | nevm/n015-thorchain | QUEUED_NOT_RUNNING 04:01:31Z | 1662缓存unique交易：1658 code0、1 code6、3 code99；三raw SHA/hash/height/status/sender核实。 coin_spent全算费用错误：首样本2000000与503313250766rune为不同recipient转账；不采1776421105073费用。真实分类每分支reject，另设synthetic gate的6tests通过不能证检测0。 |

| 2026-10-11T00:30:26.834034+00:00 | N015-POLKADOT T066 | HIGH：flash-high唯一第二轮，仅冻结数据45min | nevm/n015-polkadot | QUEUED_NOT_RUNNING 04:01:31Z | 300解析块/612 extrinsics及三条原始hex SHA核实；metadata JSON SHA匹配。 top1 signer含非法base58字符0；固定raw[4:36]和tail字节搜索不证明签名者/调用，3600s为理论。原batch HTTP bytes未保存；旧8signer/0DEX/0tip/strict0不采；8tests通过不证SCALE解码。 |

| 2026-10-11T00:30:26.834034+00:00 | N015-WAX T066 | QUOTA_RESUME：flash-medium同档45min | nevm/n015-wax | QUEUED_NOT_RUNNING 04:01:31Z | medium rc3；无RESULT/DELIVERY，缓存0文件；日志429给出恢复04:00:31Z。 RESOURCE_EXHAUSTED不算实现失败，不升级/换身份/付费绕配额。 |

| 2026-10-11T00:30:26.834034+00:00 | N015-ICON T066 | QUOTA_RESUME：flash-medium同档45min | nevm/n015-icon | QUEUED_NOT_RUNNING 04:01:31Z | medium rc3；无RESULT/DELIVERY；170缓存文件87661bytes；3块响应SHA与JSON结构已核。 仅缓存完整性检查，不证明tx/fee/DEX；共享429不升级。 |

| 2026-10-11T00:30:26.834034+00:00 | N015-NULS T066 | QUOTA_RESUME：flash-medium同档45min | nevm/n015-nuls | QUEUED_NOT_RUNNING 04:01:31Z | medium rc3；无RESULT/DELIVERY；缓存0文件。 共享429不算实现失败，不升级/换身份/付费绕配额。 |

| 2026-10-11T01:41:39.050345+00:00 | N015-WAX T067 | codex gpt-6-luna medium一次45min | nevm/n015-wax | RUNNING截止2026-10-11T02:25:33.364317+00:00 executor76842 | 一级01:45Z共享额度期直接授权；429不计失败；本线最多2并发 |

| 2026-10-11T01:41:39.050345+00:00 | N015-ICON T067 | codex gpt-6-luna medium一次45min | nevm/n015-icon | RUNNING截止2026-10-11T02:25:33.368043+00:00 executor76843 | 一级01:45Z共享额度期直接授权；429不计失败；本线最多2并发 |

| 2026-10-11T01:41:39.050345+00:00 | N015 NULS/THORChain/Polkadot | luna medium待空位或恢复后agy | 原自有分支 | QUEUED_NO_AUTOSTART | 旧五项04:01调度停用；<=2luna新裁决优先；整点probe PID77681 |

| 2026-10-11T01:56:57.688149+00:00 | N015-WAX T068有限接受 | codex luna medium+二级raw>=3抽查 | source47a541ba | LIMITED_RAW_LEDGER_ACCEPTED | 常量检测/完整owner/全链费用净利不采，UNKNOWN不日化，低成本待命研究建议 |

| 2026-10-11T01:56:57.688149+00:00 | N015-ICON T068有限接受 | codex luna medium+二级raw>=3抽查 | source5cc9008f | LIMITED_RAW_LEDGER_ACCEPTED | 常量检测/完整owner/全链费用净利不采，UNKNOWN不日化，低成本待命研究建议 |

| 2026-10-11T01:56:57.688149+00:00 | N015-NULS T068接续 | codex gpt-6-luna medium一次45min | nevm/n015-nuls | RUNNING截止2026-10-11T02:40:24.365261+00:00 executor83971 | 01:45Z额度期授权；NULS未交付/THORChain冻结修正，<=2并发，429不计失败 |

| 2026-10-11T01:56:57.688149+00:00 | N015-THORCHAIN T068接续 | codex gpt-6-luna medium一次45min | nevm/n015-thorchain | RUNNING截止2026-10-11T02:40:24.367167+00:00 executor83972 | 01:45Z额度期授权；NULS未交付/THORChain冻结修正，<=2并发，429不计失败 |

| 2026-10-11T02:04:45.438506+00:00 | N015-THORCHAIN T069有限接受 | luna medium+二级raw核验 | sourcefb215a9d | LIMITED_RAW_EVIDENCE_ACCEPTED | 两轮后原始转账账本有限接受；全链经济UNKNOWN，不完美返修/不第三审 |

| 2026-10-11T02:04:45.438506+00:00 | N015-NULS T069有限接受 | luna medium+二级raw核验 | source06b8da97 | LIMITED_RAW_EVIDENCE_ACCEPTED | 端点探测文件有限接受，0链上样本；全链经济UNKNOWN，不完美返修/不第三审 |

| 2026-10-11T02:04:45.438506+00:00 | N015-POLKADOT T069有限接受 | luna medium+二级raw核验 | source8cdf9aed | LIMITED_RAW_EVIDENCE_ACCEPTED | 两轮后冻结解析hex/metadata账本有限接受；全链经济UNKNOWN，不完美返修/不第三审 |

| 2026-10-11T02:04:45.438506+00:00 | N015-CKB T069新链 | codex gpt-6-luna medium一次45min | nevm/n015-ckb | RUNNING截止2026-10-11T02:47:35.148029+00:00 executor85775 | 01:45Z额度期直接授权，未触达native cell/token-covenant模型，<=2并发免费只读 |

| 2026-10-11T02:04:45.438506+00:00 | N015-ECASH T069新链 | codex gpt-6-luna medium一次45min | nevm/n015-ecash | RUNNING截止2026-10-11T02:48:49.456762+00:00 executor86292 | 01:45Z额度期直接授权，未触达native cell/token-covenant模型，<=2并发免费只读 |

| 2026-10-11T02:15:00.864139+00:00 | N015-ECASH T070有限GET接受 | luna medium+二级7body SHA | source53171936 | LIMITED_PUBLIC_GET_PROBE_ACCEPTED_NO_CHAIN_DATA | 2 HTTP200/5路径404，0真实tx；结果原缓存已归档，API/schema/全链经济UNKNOWN，不判全局不可达 |

| 2026-10-11T02:15:00.864139+00:00 | N015-SECRET未触达接续 | codex gpt-6-luna medium一次45min | nevm/n015-secret | RUNNING截止2026-10-11T02:59:17.941132+00:00 executor88555 | 一级额度期授权，公开fee/加密执行证据边界；禁止viewing key/permit/钱包，<=2并发 |

| 2026-10-11T02:23:26.960071+00:00 | N015-SECRET T071有限接受 | luna medium+二级21SHA/3raw/protobuf | source6038a0ff | LIMITED_PUBLIC_TX_AUTH_FEE_LEDGER_ACCEPTED | 39code0/992303uscrt费用声明，19exec消息不当DEX，owner/实付/闭环经济UNKNOWN，官方endpoint身份未证 |

| 2026-10-11T02:23:26.960071+00:00 | N015-QTUM未触达接续 | codex gpt-6-luna medium一次45min | nevm/n015-qtum | RUNNING截止2026-10-11T03:06:58.363151+00:00 executor90385 | 用户广覆盖+额度期直接授权，native UTXO/合约sender和gas退款边界，区别gen纯EVM，<=2并发 |

| 2026-10-11T02:26:36.990778+00:00 | N015-QTUM T072 spec时间歧义同档唯一重派 | codex gpt-6-luna medium；不升级/不算失败 | nevm/n015-qtum | RUNNING截止2026-10-11T03:06:58.363151+00:00 executor91433 | 01:45授权误当截止，绝对截止澄清；原剩余预算无新增45min；9cache SHA/8manifest核实，经济UNKNOWN |

| 2026-10-11T02:32:36.656279+00:00 | N015-CKB T073有限接受 | luna medium+17SHA/5request/13synthetic tests | source668a6234 | LIMITED_DOCUMENTATION_TIP_HEADER_ACCEPTED | 0tx/prevout，经济UNKNOWN，无全链0 |

| 2026-10-11T02:32:36.656279+00:00 | N015-ARCHWAY未触达接续 | codex gpt-6-luna medium首次45min | nevm/n015-archway | RUNNING截止2026-10-11T03:17:02.362157+00:00 executor92625 | 额度期授权；native rewards/feegrant/gas rebate独立会计，<=2并发 |

| 2026-10-11T02:36:59.256091+00:00 | N016筛选+NEAR/Tron/Injective离线经济 | agy恢复则flash-medium，否则codex luna medium首次45min | nevm/n016-economic | QUEUED scheduler93522/watcher93523，待2并发空位 | N016停止长尾；排名已核；同一闭环函数覆盖三条，实际STARTED后notify |

| 2026-10-11T03:10:03.062771+00:00 | N015-QTUM T075最终有限归档 | 同档时间澄清剩余预算，rc124 | source407a4e34 | LIMITED_SCHEMA_ENDPOINT_PROBE_ACCEPTED；STOP_N016 | 19SHA/20rawmap/0tx；DELIVERY滞后计数纠正，经济UNKNOWN，不重派 |

| 2026-10-11T03:10:03.062771+00:00 | N016三链经济实际启动核实 | codex gpt-6-luna medium45min首次 | nevm/n016-economic | RUNNING executor99981，截止2026-10-11T03:52:26.624819+00:00 | 03:00 agy仍429；与Archway共2luna；只离线共用闭环函数 |

| 2026-10-11T03:19:43.626826+00:00 | N016经济首轮FAIL→high一次 | codex gpt-6-luna high45min；medium反例失败证据T2-AUDIT-T076 | nevm/n016-economic | RUNNING executor3164 截止2026-10-11T04:04:00.914599+00:00 | 9raw核实，固定owner/A/strict0拒用、重复外部fill反例true；只离线修复，最多二轮 |

| 2026-10-11T03:19:43.626826+00:00 | N015-ARCHWAY T076有限归档 | luna medium+736SHA/5raw tests | sourcec7c8744c | LIMITED_PUBLIC_BLOCK_TX_FEEGRANT_LEDGER_ACCEPTED | 1IBC feegrant交易，经济UNKNOWN；N016不重派 |

| 2026-10-11T03:33:50.120805+00:00 | N016 T077两轮部分接受 | luna high45min rc0+15合成tests/9raw；两轮到限 | sourceadbc0e93 | PARTIAL_RAW_LEDGER_ACCEPTED_ECONOMIC_CLOSURE_UNPROVEN | duplicate fill已修；Tron顶层fee剩余缺陷实证，2014fee总2606867100SUN独立修正；经济UNKNOWN、不第三轮 |

| 2026-10-11T04:11:19.995461+00:00 | N016 APTOS Move经济新任务 | codex gpt-6-luna medium首次45min | nevm/n016-aptos-economic | RUNNING executor14303 截止2026-10-11T04:55:52.156902+00:00 | 用户04:10常设授权；04:00agy未恢复，日均6.11M；只冻结raw，新adapter非前三份第三轮审 |

| 2026-10-11T04:30:36.160993+00:00 | N016 APTOS T079原档小返修一次 | luna medium原预算；不升级 | source9839c46a / nevm/n016-aptos-economic | RUNNING executor33749 截止仍2026-10-11T04:55:52.156902+00:00 | 57fee+3raw已核；未知17FA仍strictTrue/final净反例、缺DELIVERY；仅修guard与文档 |

| 2026-10-11T04:39:15.565462+00:00 | N016 APTOS T080两轮有限接受 | medium+原预算小返修rc0/7checks实际PASS | base9839c46a+scriptSHAfbcc1ad3a291，source dirty diff存档 | LIMITED_FROZEN_MOVE_ACTOR_LEDGER_ACCEPTED | 57fee/3raw；2pattern非strict，119FA未知；完整净/日化UNKNOWN，不第三轮 |

| 2026-10-11T05:02:29.373101+00:00 | T081整点agy恢复登记 | gemini-3.8-flash-medium最小调用 | 05:00 probe rc0/OK/8.013421s | DEFAULT_NEW_TASK_AGY_FLASH_MEDIUM | 实际记录SHA核实；无实际模型研究任务，四链两轮封存不重审 |

| 2026-10-11T05:59:54.531977+00:00 | T082 N015长尾/N016 STOP；N-C/N-D新方向 | codex gpt-6-luna medium各首次45min，05:25Z明确指定 | nevm/nc-census + nevm/nd-hl-passive | RUNNING NC 79601/ND 79602 截止2026-10-11T06:44:25.594535+00:00 | shell watchers已核；长周期collector NOT_STARTED待本线验收启动；每线2并发 |

| 2026-10-11T06:23:56.472708+00:00 | T083 N-D medium FAIL→high一次 | codex gpt-6-luna high45min；ND/T2_AUDIT_T083.json实际反例 | nevm/nd-hl-passive sourcea0e94637 | RUNNING 85117 截止2026-10-11T07:08:28.914506+00:00 | 283SHA/13tests有限证据已核；live net固定UNKNOWN、持续/actor未接、无池不启动7天；NC继续 |

| 2026-10-11T06:27:52.704861+00:00 | T084 NC medium FAIL→high一次 | gpt-6-luna high45min；NC/T2_AUDIT_T084.json失败证据 | nevm/nc-census | RUNNING 86358 截止2026-10-11T07:12:25.016778+00:00 | 12tests/3T2c raw已核；M10失败费未进trim与小时判据/汇总缺口；ND high并行、长采暂不起 |

| 2026-10-11T06:47:24.283029+00:00 | T085 N-D high最终有限接受→7day shell实跑 | high rc0/20tests+361raw+root35s smoke；不第三轮 | source58963466 + T2小修SHA5b07e21c1786 | COLLECTOR_RUNNING 94496/watcher94497 截止2026-10-18T06:46:29.952712+00:00 | 部分测量/经济UNKNOWN；NC high继续，模型不监督 |

| 2026-10-11T06:51:14.716001+00:00 | T086 NC high最终部分接受→3链shell实跑 | high rc0/21tests含3真实raw；两轮到限 | sourceeeae4ebe+T2小修16966fcf990e | COLLECTOR_RUNNING 97719/runner-watcher97716 截止2026-10-12T06:50:21.650437+00:00 | 79窗/≤300000请求/8GiB，公共历史价；经济PENDING，ND7天继续，无模型监督 |

| 2026-10-11T07:29:15.292218+00:00 | T087 家庭RH历史节点通知登记 | 无新执行器 | INBOX07:30Z末节本线分配已核 | ACK_NO_NEVM_NODE_TASK | 家庭节点仅RH；NC/ND照既有公共端点计划，由脚本通知；无节点负载 |

| 2026-10-11T08:08:43.630940+00:00 | T088 用户08:15六小时执行器切换 | 新派/返修luna medium→high每档1次；≤2 | INBOX末节实读 | LUNA_ONLY_TO_APPROX1415Z_THEN_CONFIRMED_RECOVERY | 无新研究；NC/ND既定脚本不变；恢复scheduler27143最早15:00Z/≤6最小整点调用 |

| 2026-10-11T09:13:51.904250+00:00 | T089 家庭RH节点追平规则登记 | 无新执行器 | INBOX09:14末节实读 | ACK_NEVM_NOT_APPLICABLE | 历史≤16并发/batch100/logs10000；≥5s实时差≤20块；本线不接RH节点，NC/ND原计划 |

| 2026-10-11T09:43:11.503489+00:00 | T090 N-E一次性读数 | codex gpt-6-luna medium首次，09:45明确与08:15临时规则 | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-ne-hip4-volume | RUNNING 53706/watcher53701 截止2026-10-11T10:27:25.682224+00:00 | NE HIP4四周量；NF三协议30d清算；只读/免费/原始SHA，无常驻模型 |

| 2026-10-11T09:43:11.503489+00:00 | T090 N-F一次性读数 | codex gpt-6-luna medium首次，09:45明确与08:15临时规则 | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-nf-liquidation | RUNNING 53707/watcher53703 截止2026-10-11T10:42:25.682224+00:00 | NE HIP4四周量；NF三协议30d清算；只读/免费/原始SHA，无常驻模型 |

| 2026-10-11T09:57:47.031915+00:00 | T091 NE medium有限验收→high一次 | codex gpt-6-luna high，v2第二档 | fcc837ac；5raw SHA/6tests；历史ID未枚举/四周UNKNOWN | RUNNING 56753/watcher56751 截止2026-10-11T10:39:32.241660+00:00 | 不按缺数据放弃；完整周/镜像去重/归档查询；第二轮后部分接受 |

| 2026-10-11T10:03:16.302655+00:00 | T092 NE代理新裁决 | 无新增模型；现有probe小适配/三次有界watcher | high bde4f13c 09:59rc0；3raw SHA/6tests/当前代理40059.63USD | PROXY_INITIAL_ABANDON；watcher62104 | 10/12..14每天07Z≤3请求，mean×7终判；历史UNKNOWN不再追 |

| 2026-10-11T10:03:50.494137+00:00 | T093 luna并发新授权 | 无新执行器 | INBOX10:10末节实读 | ACK_NO_PER_LINE_LUNA_CAP | 独立题TASKS+PID守护并行；不重复同题；合计端点限速不变，现无名额积压 |

| 2026-10-11T10:19:01.423617+00:00 | T094 NG1 Sui清算经济 | codex gpt-6-luna medium首次，INBOX10:20 | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-ng1-sui-economic，base327403e2；NF三raw SHA核 | RUNNING 70951/watcher70947 截止2026-10-11T11:18:16.798042+00:00 | 逐笔奖励/gas/trim日净/延迟/oracle/flashloan；共享GraphQL合计0.8rps |

| 2026-10-11T10:19:01.423617+00:00 | T094 NG2 Sui清算经济 | codex gpt-6-luna medium首次，INBOX10:20 | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-ng2-sui-economic，base327403e2；NF三raw SHA核 | RUNNING 71143/watcher71141 截止2026-10-11T11:18:16.798042+00:00 | 逐笔奖励/gas/trim日净/延迟/oracle/flashloan；共享GraphQL合计0.8rps |

| 2026-10-11T10:33:15.861378+00:00 | T095 NG2 NAVI medium有限接受→high一次 | codex gpt-6-luna high第二档 | 3ad47627；16SHA/5tests/3gas实核；无历史价/全净额缺交 | RUNNING 77828/watcher77825 截止2026-10-11T11:32:36.356978+00:00 | 补奖励/gas/price/trim日净，第二轮后partial不第三轮 |

| 2026-10-11T11:10:37.263484+00:00 | T096 NG2 high验收+11:10明示续作 | codex gpt-6-luna high同档续作非第三审 | 8622f41c；336SHA/8tests/2236gas；796日窗错误；doc删除硬线已报 | RUNNING 90241/watcher90239 原截止2026-10-11T11:32:36.356978+00:00 | 旧账本partial，补32–34/bonus-price拆分/flashfee/actor分布；不延预算 |

| 2026-10-11T11:25:51.604284+00:00 | T097 NH_SCALLOP 11:25独立普查 | codex gpt-6-luna medium | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-nh-scallop | RUNNING 97173/watcher97169 截止2026-10-11T12:23:28.735056+00:00 | 原始证据/分页/口径；请求合计限速；不重复旧题 |

| 2026-10-11T11:25:51.604284+00:00 | T097 NH_BUCKET 11:25独立普查 | codex gpt-6-luna medium | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-nh-bucket | RUNNING 97362/watcher97358 截止2026-10-11T12:23:28.735056+00:00 | 原始证据/分页/口径；请求合计限速；不重复旧题 |

| 2026-10-11T11:25:51.604284+00:00 | T097 NH_ALPHAFI 11:25独立普查 | codex gpt-6-luna medium | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-nh-alphafi | RUNNING 97545/watcher97541 截止2026-10-11T12:23:28.735056+00:00 | 原始证据/分页/口径；请求合计限速；不重复旧题 |

| 2026-10-11T11:25:51.604284+00:00 | T097 NI_ECHELON 11:25独立普查 | codex gpt-6-luna medium | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-ni-echelon | RUNNING 97733/watcher97729 截止2026-10-11T12:23:28.735056+00:00 | 原始证据/分页/口径；请求合计限速；不重复旧题 |

| 2026-10-11T11:25:51.604284+00:00 | T097 NI_THALA 11:25独立普查 | codex gpt-6-luna medium | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-ni-thala | RUNNING 97918/watcher97916 截止2026-10-11T12:23:28.735056+00:00 | 原始证据/分页/口径；请求合计限速；不重复旧题 |

| 2026-10-11T11:25:51.604284+00:00 | T097 NG2 11:35同档口径澄清一次 | codex gpt-6-luna high | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-ng2-sui-economic | RUNNING 99762/watcher99760 截止2026-10-11T11:54:59.905954+00:00 | 原始证据/分页/口径；请求合计限速；不重复旧题 |

| 2026-10-11T11:31:10.924302+00:00 | T098 NG_GAS Sui闸门补充 | codex gpt-6-luna medium | 11:40/11:50独立新题首次medium | RUNNING 3691/watcher3689 截止2026-10-11T12:28:05.491279+00:00 | 不重复经济/竞价/HF查询；共享GraphQL合计≤1rps；不启动影子 |

| 2026-10-11T11:31:10.924302+00:00 | T098 NG_GATE Sui闸门补充 | codex gpt-6-luna medium | 11:40/11:50独立新题首次medium | RUNNING 7062/watcher7060 截止2026-10-11T12:30:15.630024+00:00 | 不重复经济/竞价/HF查询；共享GraphQL合计≤1rps；不启动影子 |

| 2026-10-11T11:31:10.924302+00:00 | T098 NG1 Sui闸门补充 | codex gpt-6-luna high | 7852f268；7tests/4SHA；净额缺交 high首次 | RUNNING 6870/watcher6866 截止2026-10-11T12:30:15.630024+00:00 | 不重复经济/竞价/HF查询；共享GraphQL合计≤1rps；不启动影子 |

| 2026-10-11T11:33:48.204500+00:00 | T099 NI_ECHELON medium有限核→high一次 | codex gpt-6-luna high第二档 | fedeb5e2；8SHA/7helper asserts，0真实tx，缺关键数反例ABANDON | RUNNING 9500/watcher9498 截止2026-10-11T12:33:05.909981+00:00 | 官方SDK免费event入口；30d全指标UNKNOWN，不假0/第三轮 |

| 2026-10-11T11:44:10.459062+00:00 | T100 NH_SCALLOP canonical type缺证high一次 | codex gpt-6-luna high | T2_AUDIT_T100；Scallop21SHA/7tests；Gate3SHA/3tests | RUNNING 15156/watcher15151 截止2026-10-11T12:43:19.377498+00:00 | 原scope0拒推全链；feed/package/时序真证；共享预算不增 |

| 2026-10-11T11:44:10.459062+00:00 | T100 NG_GATE INBOX11:42价格更新间隔改spec同medium | codex gpt-6-luna medium | T2_AUDIT_T100；Scallop21SHA/7tests；Gate3SHA/3tests | RUNNING 15157/watcher15153 截止2026-10-11T12:30:15.630024+00:00 | 原scope0拒推全链；feed/package/时序真证；共享预算不增 |

| 2026-10-11T11:50:46.881352+00:00 | T101 NI_ECHELON high 两轮收口 | codex gpt-6-luna high | 83be6ae3；13SHA/7tests/3raw；missing-metric反例仍存 | PARTIAL_ACCEPTED DATA_BLOCKED_PARTIAL | count/actor/top1/经济UNKNOWN；不合入坏判据；不第三轮 |

| 2026-10-11T11:58:42.701316+00:00 | T102 NG1/NG2 economic close | luna high 两档及授权澄清已止 | NG1 10tests/60SHA；NG2 3tests/4SHA/2242公式 | NG1 ABANDON_TRIGGER；NG2 SCENARIO_CANDIDATE_FULL_NET_UNKNOWN | >2000USD/day重启Suilend；NAVI不自动影子/第三轮 |

| 2026-10-11T12:02:02.533627+00:00 | T103 NH_ALPHAFI | codex gpt-6-luna high | 首轮coverage/单位缺证第二档一次 | RUNNING 24071/watcher24066 deadline2026-10-11T13:01:31.146996+00:00 | 独立题共享端点总限速；top10与净额真证；不自动影子 |

| 2026-10-11T12:02:02.533627+00:00 | T103 NG3 | codex gpt-6-luna high | 一级12:05明确high实现口径新题 | RUNNING 24072/watcher24068 deadline2026-10-11T13:01:31.146996+00:00 | 独立题共享端点总限速；top10与净额真证；不自动影子 |

| 2026-10-11T12:05:01.832204+00:00 | T104 NG3 12:25 entity spec clarification | codex gpt-6-luna high 同档一次 | 用户明确新口径，旧24072保partial后停止，不计失败 | RUNNING 26444/watcher26442 deadline13:01:31Z不延长 | sender+非协议收款全币净变动；10/08及剔除日；旧notify superseded |

| 2026-10-11T12:09:21.043065+00:00 | T105 NH_SCALLOP high两轮收口 | codex gpt-6-luna high | b346d4e6；38SHA/7tests/3raw；956/405/23/top1 69.87% | PARTIAL_ACCEPTED SCREEN_FAIL_OBSERVED | 29内部checkpoint边界覆盖未证，完整经济UNKNOWN；不第三轮/经济深挖 |

| 2026-10-11T12:23:34.736041+00:00 | T106 N-C U26D迁移准备 | codex gpt-6-luna medium 首次 | 用户12:25新题；SSH真实U26D/9.8GB/31GB | RUNNING 35839/watcher35837 deadline2026-10-11T13:07:57.006195+00:00 | 当前window不硬杀，manifest续ledger/原deadline；迁移未完成 |

| 2026-10-11T12:28:34.628918+00:00 | T107 NG3/GAS验收及12:30日拆分 | luna high/medium已退出 | 224+461SHA/NGGas7tests/3+3raw/CSV复算 | PARTIAL_ACCEPTED NG3_NET_UNKNOWN；Gas接受 | 10/08 median138.88x vs rest1.01x，不启动影子/新增模型 |

| 2026-10-11T12:33:34.629111+00:00 | T108 Sui closeout | 一级12:35裁决 | NG1/NG2/NG3/NG_GAS | ABANDON_WITH_TRIGGER_PENDING | 事件>200或bonus>2000每日一次至11/10；未部署不称已挂 |

| 2026-10-11T12:33:34.629111+00:00 | T108 SUI_TRIGGER_T108 | codex gpt-6-luna medium | 新触发器编码/Thala首轮源缺交第二档一次 | RUNNING 43676/watcher43671 deadline2026-10-11T13:07:26.804680+00:00 | 只U26D公共API、Mac编码；longrun二级验后起 |

| 2026-10-11T12:33:34.629111+00:00 | T108 NI_THALA | codex gpt-6-luna high | 新触发器编码/Thala首轮源缺交第二档一次 | RUNNING 43677/watcher43673 deadline2026-10-11T13:17:26.804680+00:00 | 只U26D公共API、Mac编码；longrun二级验后起 |

| 2026-10-11T12:40:05.748163+00:00 | T109 SUI_TRIGGER验收/修复 | codex gpt-6-luna high 第二档一次 | medium 8d96abfd：3SHA/3tests通过但无live adapter/notify坏/host大小写 | RUNNING 46167/watcher46165 deadline2026-10-11T13:14:34.568100+00:00 | 首轮拒收；小写u26d真实exit0；验后起，不部署空脚手架 |

| 2026-10-11T12:43:23.818229+00:00 | T110 NH_ALPHAFI high收口 | codex gpt-6-luna high两轮结束 | cf6d22ef；53SHA/3raw/2helper tests | PARTIAL_ACCEPTED_ARCHIVED | 122事件/105非零/10sender/top1 39.05%；净额UNKNOWN，按Sui放弃不续派 |

| 2026-10-11T12:47:24.554149+00:00 | T111 NI_THALA high两轮收口 | codex gpt-6-luna high | 57ecb339；11SHA/3ABI-error raw/2logic spot PASS | PARTIAL_ACCEPTED DATA_BLOCKED | 22模块；429→408；0取得真实tx不等于0清算，事件/净额UNKNOWN，不第三轮 |

| 2026-10-11T12:58:55.070747+00:00 | T112 Sui count触发器两轮验收+小修部署 | luna high结束；二级必要小修 | 13旧+12新SHA/3NAVI raw/3逻辑spot；36而非旧0 | COUNT_ONLY_RUNNING 53201/watch53202 | 首读10/12 07Z前日，末11/10；bonus门槛不可用UNKNOWN，不重派 |

| 2026-10-11T12:59:39.138387+00:00 | T112通知路由修正 | 二级小修 | t2-notify源码已核tag/name规则 | COUNT_ONLY_RUNNING 53542/watch53543 | 替换尚未读数的旧53201/53202；新PID为准，首末日不变 |

| 2026-10-11T13:10:31.835778+00:00 | T113 NC迁移medium验收与high返修 | codex gpt-6-luna high 第二档一次 | 7ca84877；3raw SHA/2pytest通过；handover僵尸等待及无恢复trap拒收 | RUNNING 55441/watch55439 deadline2026-10-11T13:55:01.014941+00:00 | NC旧窗口继续，不硬杀；prepare safe-boundary/finalsync/原ledger/deadline，由二级验后起 |

| 2026-10-11T13:32:23.913689+00:00 | T114 NC迁移high两轮验收+控制实启 | luna high退出；二级必要CLI小修 | 9source SHA/3raw SHA/2control tests | HANDOVER_CONTROLLER_RUNNING 59342 | 等新child最多15min，安全Z后final sync/原ledger/deadline续；尚未迁移，不再派模型 |

| 2026-10-11T13:55:24.677309+00:00 | T115 amd-mi50负载规则 | 二级只读核实 | 4runtime配置家庭节点引用0 | ACK_NOT_APPLICABLE_CURRENT_ROUTE | 本线U26D/Mac轻量；未来amd nice10/≤16线程/落后>50自动暂停，未访问节点 |

| 2026-10-11T14:11:50.051837+00:00 | T116 NC停止源断点续迁+14:30节点规则 | 二级有限控制/小修 | Mac9完成70待/27355requests；2源安全check | FINAL_SYNC_RUNNING 94956/runner94955 | 误判launcherZ非真实复用，旧PID已退出；skip信号/原deadline续；amd新鲜度false+≤10s，不访问节点 |

| 2026-10-11T14:43:07.848455+00:00 | T117 HANDOFF-C2收尾 | 二级一次只读对账/交接，无新执行器 | PID实际输出/日志SHA；模型0 | HANDED_OFF_TO_C2 | NC续迁未完成及ND/NE/Sui/额度有限脚本交出；原截止/预算不变 |
