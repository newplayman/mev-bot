[ESCALATE] R9 两题待裁；代码/离线回归继续，真实 RPC=0，R5 仍73/300。
①白名单：冻结cbBTC registry(588bb46c) pausable=true，现有 exact地址/Coinbase白名单函数允许，但正式 smoke_validate_opportunity 无条件拒；选A：≤10行改正式验证复用既有函数+反例，选B：维持拒绝/R9阻断；建议A，不改registry/目标/新增豁免。
②预算：下一完整CLI签前最多60请求+内部82闸=142容量；字面再加外层82需余224，现余227仅容3次干跑，无法全路径；选A：明确余≥60+82=142并保守留164（不重复82），选B：坚持余224另批新预算；建议A，原300不抬不reset。
证据：ops/c2/gen/REPORT-T094.md、REPORT-T095.md；0RPC反例 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/r9-root-preflight-plan-6e36998237924c69815fe77a0a4de729/validator-counter.json；公式=预飞17+启动7+refresh34+边界2+内部82。
批准后仍须同最终SHA全回归/独立复核、新机真实全路径dryrun全部PASS并贴逐步raw/计数/真实余量，才出R9原文；失败不得冒PASS。
