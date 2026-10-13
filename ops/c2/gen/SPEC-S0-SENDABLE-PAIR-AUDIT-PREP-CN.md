unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
三级agy gemini-3.8-flash-medium（独立新范围默认），不是二级，不派下级。deadline2026-10-13T17:55Z。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s0-sendable-pair-audit-20261013
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-sendable-pair-audit-20261013
目标：10/17前S0>=3条可发送且逐对对上实际清算；先交纯离线/只读的增量采集与核验脚本及测试，二级审后运行。不能制造样本，不能把回放/fork/旧缺口期间数据混成新机恢复后的真实信号。
当前S0已按一级16:12预授权恢复：production3077954（17:20Z附近起），source ad164e38；observer新机2684789/c15806a9为主，U26D599177只备。S0 candidate0，旧offset130672=338行EOF。历史旧batch处理状态UNKNOWN，observer gap52526188–52551025共24838块UNBACKFILLED。S1未LIVE未交易，两次预飞与本任务分开。
只local源码/文件/mock，RSS<300MiB，产物/fixture/guard/TMP只外置。严禁SSH/联网/RPC/部署/生产启停/钱包/密钥/签名/广播/删除文件（含测试cleanup）/提交/改ART他人分支。不会读continuous_signed原始签名，也不改任何签名/nonce/发送代码。
输入主源：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/run_7d/{out,runtime}（Mac现已从新机每60s同步）；runtime cursor/heartbeat/gate、out gaps.jsonl/positions_liq.jsonl/liquidations.jsonl/morpho_events.jsonl。不能用U26D备目录填主源缺口。生产S0候选路径已知/home/ubuntu/base/c112/s0/candidates.jsonl（目前0；三级不SSH读取，脚本留--candidates文件参数，二级后取只读快照/同步）与registry只读本地WT tools/base_liq/research/fixtures或已冻DATA/s1-smoke-exec-r3-20261013/r2/stage-payload等，真实approved registry DATA旧目录registry未知可rg局部；用户批30个SHA588bb46c7e2753fb73f7804b497aa29460f18c0ec52deef4899fde15726c17c6。
只读相关源码 research/s0_candidate_loop.py template_to_candidate、opportunity_generator.py build_templates、schema_validation.py，sender/s1_gates.py约束只查明确常量/实际代码；必要proposal docs/onchain-research/PROPOSAL_C112_S1_LIVE_CN.md末修正节。不通读仓库，资金路径只能读，不改。
交付真正可翻转的ledger/summary：
1. 明确独立事件身份、数据来源host/源码SHA/输入SHA/字节行号/时间范围；epoch/秒/毫秒/Flashblock索引单位不混淆。重启、重复JSONL/rsync快照变化不双计，坏/半行保留证据、标UNKNOWN而非当0/跳过。输出原子持久，不删除；增量状态绑定源版本与offset，源变更/truncate/reorg需保留旧证据并阻断计数或作废。
2. 候选的schema/economics/真实发送输入完整性分开核验：默认to=0x...01/data=0x/nonce0等模板占位不可假叫实际发送就绪；若实际sender会由完整market_params/borrower/seized_assets/route/minProfit重建calldata，列出file:line依据与缺项，不读key、不模拟签名。默认UNKNOWN不计目标，不能为凑3放宽token/policy/price/depth/profit/fee/预算或时间因果性。
3. 逐对按market_id+borrower+真实B0/block+txHash/logIndex/blockHash等可证键，说明已核字段与未核字段。输出我方signal/最早落位、真实对手block/txindex/fbindex（缺fb UNKNOWN）、对手priority fee/L1 gas（只有actual receipt+block.baseFee/effectiveGasPrice才可算，gross/net_estimate不是实费）。不用匹配到任意同仓历史事件当逐对PASS。
4. actual只读主源位置338行含B0/hf/debt，没有tx hash；liquidations目前1行且多是估值/落位字段，没有实际fee；如需morpho_events join先实查schema，不能猜字段/用missing=0。费用/时序/清算事件独立验证不足须UNKNOWN/NEED_RPC_EVIDENCE清单，给最小免费只读取数方法与建议<=20请求/共享<=1rps/禁key2/429600s，三级不真的发RPC、不占S1剩125预算。
5. “平静日”须说明完整覆盖范围与P7 60s>3的判据（按现代码核，不用缺口下0记录认定平静）。只有已可证覆盖窗口里的事件可做calm-window统计；没有全日覆盖则整日UNKNOWN。分母0/不足3的通过线明确未达，未知不当失败/零利润。S0不发送、对手实清算是验证参照，不能把我的候选当我已成交。
6. 首轮local CLI输出应对当前真实主源给实际计数/缺口与UNKNOWN列表；无候选源时candidates UNKNOWN，明确production earlier快照0可作附注，不伪造本地实时0。可以离线construct小fixture测试符合条件3个独立pair与重复/旧缺口/错hash/缺receipt/晚到/placeholder/坏JSON的反例；fixtures标TEST，不混真实ledger，不写死PASS。
二级补核实际morpho_events当前9541行，schema为block/tx_hash/topic0/block_hash/gas_used/effective_gas_price/l1_fee/receipt_method/observed_at_utc；没有event_name/kind。按LIQUIDATE_TOPIC（只读crash_gate已审常量）筛，不因不存在event_name而断言0清算。actual fee字段若真实非None可txHash+blockHash join利用；block.baseFee/logIndex若缺则不能直接外推priority fee/逐log唯一身份。最新活文件继续增长，9541不是冻结全日总数。
交DATA/REPORT-S0-SENDABLE-PAIR-AUDIT-PREP.md<=40行、collector.py或WT research新独立文件、manifest SHA/blob、tests.stdout与exit、真实只读snapshot摘要、--help说明、二级之后运行/周期调用方案（只提供方案，不后台跑）。不要改S0生产流程，不写假的授权/开LIVE原文。
