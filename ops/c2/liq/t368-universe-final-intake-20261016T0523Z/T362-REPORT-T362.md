[DONE] T362 独立审查完成；审查状态=AUDIT_COMPLETE；生产复用=BLOCKED_NO_REUSE
覆盖判定：complete=36，partial=52，missing=115，n=203；完整占比=17.73%，分母203。
缺失拆分：无 tx+day route 行=108；有 route 但支持腿数为0=7；实际 legs=184 supported/91 unsupported。
逐日 complete/partial/missing/n：2026-10-08:18/27/2/47; 2026-10-09:4/13/2/19; 2026-10-10:13/5/3/21; 2026-10-11:1/7/17/25; 2026-10-12:0/0/26/26; 2026-10-13:0/0/17/17; 2026-10-14:0/0/48/48。
退化判据：n<5；退化日=0；总判仅含非退化日，n=203。
负结果可接受且可能是预期结果；不得粉饰。
输入 SHA：manifest 8/8 匹配；6项AMD文件经SSH sha256sum，R5与static V2 fee表在本地按字节重读；V2本地读取=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-universe-quality-r2-20261016T035544Z/evidence-20261016T035544Z/v2_fee_table.toml。
候选 deliverable SHA：14/14 匹配；universe=8d837802f2539193a0dd3d8d74201d2cc145759752f65677f768ccea161e389e。
AMD原始来源（manifest路径）：exec_events=203，competition_rows=203，route_exec_rows=491；有legs route行=489。
203是exec_events文件人口；不等于完整七日K1人口。
原始案例与exec/route行SHA、每腿kind/address/pool_id/support/excluded_reason：coverage_case_samples.json；全部事件逐行见analysis_final.json。
独立req/resp：119批；请求SHA错=0，响应SHA错/缺=0，duplicate id=0，missing id=0。
三组抽核：seq1:req=1,resp=1,id=16/16; seq60:req=1,resp=1,id=16/16; seq119:req=1,resp=1,id=3/3；各样本含参数SHA/selector与结果SHA/解码值。
evidence_ref逐原字段重算：1728 exact，0 mismatch，0 missing；以target+field+seq+id+raw result/error构造记录哈希。
5池复解：V3 fixture fee=100 pips/tick=1；V3非fixture fee=3000 pips/tick=60。
V2 getter.factory绑定：fee0 factory=0xc802a440559cee8a66e2023403d34be9084a720e，table=0xc802a440559cee8a66e2023403d34be9084a720e，0/10000=0.0bps；fee25 factory=0xa95da9b9fcef09a07f99444fe9304457d6ecdcca，table=0xa95da9b9fcef09a07f99444fe9304457d6ecdcca，25/10000=25.0bps。
V2表verified=true为静态元数据字段；底层factory费率证明未在本审查重跑。V3 metadata不推出engine/tax兼容。
V4排除计数：missing_initialize_evidence=121，hook_nonzero=368，missing_pool_key=45；样例pool_id由V4 key重算并与route row匹配。
R2顶层keys=anchor_block,chain_id,excluded_pools,metrics,pool_manager,schema,supported_pools；legacy pools/excluded存在=False/False；loader联调未执行。
production_eligible：true=0，false=299/299；资金/生产放行未作出。
collector沿用既有BLOCKED_NO_REUSE（duplicate-id/gap为前置发现）；本次未重跑collector或加mock。
变异复跑：去掉已用池后complete 36→35；输入1字节变更SHA=5595032fe638→cfd5d6dd70ec，manifest比较=MISMATCH。
测试：4项在test-run-T362-v1实际复跑，rc=0；命令stdout/stderr/rc原件见commands.jsonl。
禁删静态扫描：候选Python=7，执行调用命中=0；词面命中=1（候选scan_forbidden_calls.py:17为扫描器词条）。
审查者PID=33537，模型=gpt-6-luna（来自任务dispatch.json）；作者PID=73255。
初版分析的support-leg数=0，修正后=184；analysis.json已被analysis_final.json取代。
非零真实命令记录=3：schema-probe=2, audit-main=1, summarize-analysis=1；原stdout/stderr/returncode保留在commands.jsonl。
完整输入/源/原输出SHA清单：sha256_manifest.json（自SHA清单文件本身不包含自身哈希）。
任务ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-universe-independent-luna-20261016T045436Z/evidence-20261016T045436Z
补记：sha-manifest-attempt1真实rc=1；失败为AMD路径本地不可读，修正版从已记录SSH sha256sum stdout取actual。
最终禁删扫描纳入task Python=17、candidate Python=7；执行调用命中=0，词面扫描器规则命中=1。
补记后commands.jsonl非零原始returncode记录=4：schema-probe=2, audit-main=1, summarize-analysis=1, sha-manifest-attempt1=1。
