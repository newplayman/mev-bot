# G024AP WorldChain 冻结样本 Token Flow

- 状态：输入 G024AE 标为待验；本产物只报告独立绑定审计结果，不宣称上游已接受。
- 范围：chainId 480；独立窗口 36169974–36171774，时间戳跨度 3600 秒；窗口覆盖/端点完整性仍 UNKNOWN。
- 分母分开：本窗口 384 个候选；确定性冻结样本 50 对；50/50 receipt status=1。旧 G024C 范围不并入此成功窗。
- 累计恢复分开：账本 640 事件、320 个唯一 request_id；319 complete、1 recovered_error，原始 body 319 个。此为累计采集账本，不是 50 样本分母。
- 账本 SHA256：`1e4df9cd27dff90653cb15dec4bf2a0c2842d698c47d636899f6f3d340589d0c`；逐 complete body 实算 SHA 并核对响应 id 与 ledger request_id。
- 50 份 copied tx/receipt 均逐对象与原 RPC body 的 result 精确相等；重复一致观察可绑定，冲突或缺失拒绝；不以 getLogs 充 receipt、不自算替代 ledger SHA。
- 逐成功 Transfer 按 actor+emitter 累计原始整数 in/out/net；from=to actor 去重但保留等额 in/out；真实 logIndex、txhash、receipt body SHA 可追溯。
- 输出 17 行累计 actor-token 汇总及逐 receipt actor-token delta CSV；token 地址仅 candidate，identity/decimals UNKNOWN。异常或重复 Transfer log 显式列 UNKNOWN；本样本未检出。
- `cycle_closure.analyze(tx, receipt)` 每样本原样调用；不复刻闭环逻辑。成功样本 50、失败样本 0，失败状态不产生 tokenflow。
- tx.value 单列 native raw；gasUsed×effectiveGasPrice 作为实际执行费归 tx.from。L1 fee、native USD、基础设施费、净利、bot/route、G015 全部 UNKNOWN。
- 真实重算：逐样本 fee 字段均由原始值计算；测试对两笔实际 receipt 独立复算 token in/out/net 与 gas fee 乘法、收费 actor。跨 token 原始单位不求和为 profit。
- 测试：真实输入重放、账本/body SHA 与缺 body fail-closed、复制 tx value/from/to 和 receipt from/to/data 篡改拒绝、严格 Transfer shape、自转与失败 status。
- 外置产物：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ap/out/`（CSV、JSON、provenance、actualstdout）。
- 不定 G015；无可执行报价、路线、bot 或净利结论。
