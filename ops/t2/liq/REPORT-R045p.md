[DONE] R045p 两轮部分接受43601758：12创建→可观察Sync快照形状，部署/收益UNKNOWN。
1. exit0 04:01:30Z；根14passed(0.07s)，生产缓存run含payload不可借成功、乱序、失败swap/身份/removed/缺口/创建冲突/pin停止反例。
2. 根真实全量重跑，除明确修正的creation_to_snapshot_censored字段外summary相同；原worker输入/产物SHA核过，3实际链条共9创建/Sync/swap原始日志及行SHA逐字核。
3. 根一行修复：截断标记从过期循环c改当前creation，4候选true→false；新包SHA独立生成，没覆盖原包。
4. 12成功receipt-backed创建→Sync观察；V2 Sync是first_observed_reserves快照，不是Initialize。11首可观察swap同tx顺序，不对第三方提前可达；1首swapUNKNOWN。
5. 5/12窗口有完整批次证据，其余仅观察下界，window交易/方向/参与数None不填确定0；participants是事件sender/recipient，非receipt.from/to，不接受执行地址数。
6. 3104原始batch序列/knownstatus/blockHash/conflict检查；getLogs256/258数组成功只观察，不证明receipt成功或完整链。
7. V3 Initialize2/V4 Initialize49只EVENT_SHAPE_ONLY；RH主工厂/chainId/部署primary未证，未确认为12官方新池机会。
8. 局限：malformed事件被丢后可能未使窗口全局失效，不接受公开first/initialstate/reachable结论；事件地址非实际受益账户；ABI仅本地layout。
9. balance/税/trace/资本/decimals/美元净利UNKNOWN；无第三审，不全链外推。
10. 证据T001/R045p-ROOT-ACCEPTANCE.json、out/r045p/repair-data/root_manifest.json；原包外置R045p-luna-medium-small-repair/repair-20261011，根包R045p-root-review/。
11. 0RPC/网络/SSH/钱包/密钥/真钱；F仍NOT_REPLAYABLE，无在线。04Z agy probe9.011s timeout，未证额度恢复。
