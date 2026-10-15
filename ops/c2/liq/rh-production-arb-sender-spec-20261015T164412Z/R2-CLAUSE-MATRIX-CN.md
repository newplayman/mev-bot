# R2 条款—生产 sender 对照（审查稿）

R2：`ops/c2/liq/RH-LIVE-STANDING-USER-AUTH-DRAFT-R2-20261014.md`；完整SHA `5358cf6c87faa28f7efbd95b9a94798e3a2f609b34583438cbabed2ac53e933b`。行号依冻结原件，不改原R2。

| 原文行 | 条款 | 实现约束 | 必验 |
|---|---|---|---|
| 11 | 链/EOA/value0/168h | 固定4663/EOA，10/21T19:38:20Z截止；到期禁止新意图 | 错账户/链/过期拒绝 |
| 13 | 已部署code/owner/无额外移币 | runtime全SHA/唯一目标，不独立approve或充值 | 错code/owner/非0value拒绝 |
| 15 | estimate/maxFee/单路由 | ceil1.3含L1，maxFee≤3×签前baseFee/priority0/rh_official | 费用升降/预算/错route |
| 17 | 全程独占同inode | 同生产probe-wallet.lock，LOCK_NB，C006来源核 | 并发失败/换inode/来源未知 |
| 21 | 冒烟先结案 | 作为首次arb外部门槛，不能把部署当冒烟 | 缺canonical smoke不建signer |
| 23 | 正式四验/同SHA | 独审+真实golden+发送机CLI只读+一级，最终用户原文 | 缺角色/错版本拒绝 |
| 25 | 借还/2–4腿/身份 | 仅9条EXEC规范registry，WETH/Morpho固定，逐跳独核 | 错pool/未知hook/容量未知 |
| 27 | 真实触发/新鲜度 | RH L2 N，head−N≤1/age≤300ms/lag≤250ms，慢线slack≥2另证 | 陈旧/跨epoch/伪slack拒绝 |
| 29 | minProfit/气费 | max(gasLimit×3×bN+2e13,C+2e13)，无需USD | 最终calldata不一致/利润不足 |
| 31 | 日/信封/余额/单笔 | 日1e15/168h2e15/floor4e14；arb无额外固定单笔帽，取余额与剩余额度最紧，CREATE/SMOKE帽不挪用 | 累计不归零/继承70145101650000部署费/预算等号 |
| 33 | 单nonce/确认/熔断 | 并发1，null300ms/15s，canonical≥15；10revert或当日>390e12/UNKNOWN/净亏1次停 | 429/4xx零重试/9对10/等于对大于 |
| 35 | 逐资产/台账/只读收尾 | ETH+WETH原子净额/全部中间资产债务allowance；00:05日报，未结预留继承 | 残留/税/缺资产UNKNOWN，不冒0 |

STOP三路径按R8 native_wei.STOP_SENTINELS并集：control/PROBE_STOP、control/PROBE_LITE_STOP、control/RH_V2_LIVE_STOP；未知与任一存在均STOP，不删除哨兵。
新增业务与RPC预算不从CREATE/SMOKE偷用；真实录制/运行预算须先独立列单给一级。
依赖可复用不等于arb接口齐：native_wei两个拒绝点见SPEC，必须先裁窄改例外或维持NOT_READY。
