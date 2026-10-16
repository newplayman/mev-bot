[ESCALATE] T485 最终732独审REJECT：STOP判定前写证据属实；回调finding请连同反例边界裁

UTC 2026-10-16T13:26:19.973361+00:00。原件 `ops/c2/liq/t485-t483-formal-intake-20261016T132619Z`。

- T483 actual21491自然exit0/948345B，正式review SHAe7f2bf6d8f7b999b35e2937b21d4e0801bbe985fc423b63db554377a97de5df3；新入口/终态REJECT、gas代码scope ACCEPT、整体NOT_READY，原件不改。732/410固定快照初末都一致，无移动pin问题。本轮26目标+8gas+3STOP测试原索引SHA全同，原stderr名/数量/OK在；真实本地flock STOP探针0。候选广泛全套未冒称通过。
- 根关键代码56–62印证：evidence_dir.mkdir在先，inspect STOP及_write(stop-union-observation.json)后，才检查state!=CLEAR拒。STOP/UNKNOWN均无RPC/账本追加，但已写证据目录，随后exists闸令该冻结路径不可重用。违反派码STOP须先于任何证据/RPC/写账条件。请原作者一次窄修后再冻结，C2不直接改资金入口。
- 非test-only回调finding的事实：append_once允许rpc_call/stop_paths/clock注入，CLI main没有这些参数。原反例把app5个路径常量、nw LIVE_OUT与STOP_SENTINELS及历史证据读取都patch成本地，然后用真本地flock/fake RPC走test_only=False，副本seq8成功；测试随后在历史证据映射退出后_reload报错(exit1)，不计PASS。这证明callable接缝行为，不能冒称未经改常量的生产CLI绕过。独审要求生产分支禁止注入，是否纳本次最窄修请T1J连同威胁/范围裁，C2不擅自豁免或扩修。
- 新gas代码6项已独审ACCEPT，源early9769/createca5f、规则45e5024d与全部wei帽不变；审者明确允许C2填真实ART/provenance并给了schema草件，但仍要求finalize后独立元数据核验。gas完整角色仍PENDING_ART，不能包装overall ACCEPT或进入终态专项审。
- 18键目前草算35b0ff18，候选410/trust908a齐，因新gasPlan待真ART元数据及入口REJECT不可称最终18。后续请求INDEPENDENT-COMMITTED/独审SHA字段按模板齐备，先解决入口再交专项审。
- 当前不自动派第3轮修作者/不把REJECT写成通过，不持生产锁、不写生产账本、不签发；bootstrap10/17 00Z到期。
