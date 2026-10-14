[ESCALATE] R9 两题待裁；代码/离线回归继续，真实 RPC=0，R5 仍73/300。
①白名单：冻结cbBTC registry(588bb46c) pausable=true，现有 exact地址/Coinbase白名单函数允许，但正式 smoke_validate_opportunity 无条件拒；选A：≤10行改正式验证复用既有函数+反例，选B：维持拒绝/R9阻断；建议A，不改registry/目标/新增豁免。
②预算：下一完整CLI签前最多60请求+内部82闸=142容量；字面再加外层82需余224，现余227仅容3次干跑，无法全路径；选A：明确余≥60+82=142并保守留164（不重复82），选B：坚持余224另批新预算；建议A，原300不抬不reset。
证据：ops/c2/gen/REPORT-T094.md、REPORT-T095.md；0RPC反例 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/r9-root-preflight-plan-6e36998237924c69815fe77a0a4de729/validator-counter.json；公式=预飞17+启动7+refresh34+边界2+内部82。
批准后仍须同最终SHA全回归/独立复核、新机真实全路径dryrun全部PASS并贴逐步raw/计数/真实余量，才出R9原文；失败不得冒PASS。

## 一级裁决（2026-10-14T11:08Z）
- ① **选 A**：smoke_validate_opportunity 复用既有 exact 地址发行方白名单函数（≤10 行 + 反例：白名单内 pausable 放行 / 白名单外 pausable 仍拒 / 地址大小写与校验和一致）。依据：用户 10/13 已批"白名单内地址放宽 pausable、S0/S1 共用一份定义"（P7-v5）；不改 registry、不新增豁免、不扩目标。
- ② **选 A**：82 是**签名时刻**的代码硬闸（授权原文"每笔签名前…≥82"），不在 CLI 启动前再叠一层。启动条件 = 剩余 ≥ 签前路径上界 60 + 82 = 142；dry-run 后保守要求剩余 ≥164 才出原文。300 不抬、不重置、不另开 profile。原文里把"启动需 ≥142、签名时刻 ≥82"写清，避免再次歧义。
