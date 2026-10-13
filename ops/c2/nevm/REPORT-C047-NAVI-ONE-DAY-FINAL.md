[DONE] C047 NAVI唯一一天只读任务PARTIAL收口/待命；HF延迟UNKNOWN
时间：2026-10-13T17:10Z；agy medium31429/31733已退出，U26D2847310/2784700与ND3769684实测ps无行。
- 本阶段新增7calls seq16..22，数字文件calls_made_this_run=4仅末次运行，不是整个阶段；不重置累计账。
- 全22 RESERVED/COMPLETED序号与全部request/response SHA实核；累计22/600，最小reserve间隔10.005509s，HTTP全部200。
- ledger SHA62a3423559c167b3cc8f8b2efa1bc1a77c15dc10148f9d14eaa4736ea13c9df4；seq18含GraphQL字段验证错误，已计费归档，不作指标通过。
- 实测Query.object支持version/rootVersion/atCheckpoint；历史storage8202844与oracle8202835均返回非空对象。
- 历史storage为空初始状态、当前storage.user_info.size999634；查了父storage五个dynamicFields，未查特定借款人历史Table轨迹。
- 因此拒绝原报告“公开接口不支持点位历史/被pruned/必须无界扫约百万项”断言；schema含dynamicField(name)与历史参数，不能推不可行。
- numbers.justification称历史返回null/pruned与raw/自身historical_storage_found=true矛盾；原件保留，父级C2_FINAL_NUMBERS为最终口径。
- HF首次<1→实际清算延迟分布UNKNOWN：未联合重建借款人抵押/债务/风险参数/价格轨迹、未证首次穿越，不造0ms或oracle替代。
- 10/12已知5sender完整筛选56tx，10明确FAILURE，其中5含exact NAVI incentive_v3::liquidation_v2，已逐raw复核。
- “5失败PTB”指含该调用的失败交易，不证明执行到该指令或失败发生在该函数；全网总数UNKNOWN。
- 当前测量交付PARTIAL；按用户仅一天然后待命收口，未达HF量化目标，不以研究窗口未满追加新作业/新线。
- NAVI新派活禁止；旧月跑94294/T10853542/53543已停。本任务无常驻collector，保留账本与原始数据。
- AVAX/N-R/NRF及ND-F已停止；本线剩唯一NE10/14 07Z终裁，watcher62104实测存活，读数到齐后按链年化成本vs全部策略年均收益收口，不加延伸。
- 证据NAVI_HF_PATH/{raw_verified,C2_FINAL_NUMBERS.json,REPORT.md,numbers.json,RUN_OUTPUT}及C045/C046。
