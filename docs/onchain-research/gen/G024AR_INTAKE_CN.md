# G024AR 冻结证据索引

- 输入只读：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ae`；父归档结果位于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ar/repair-offline/`。
- 复跑：`python3 tools/onchain_research/gen_g024ar_intake.py --input-root /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ae --output-root "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ar/replay"`；脚本不发网络请求。
- 原累计 dispatch 为 350；348 个 body 有原 SHA，另有无 body/失败记录。计数只据冻结 ledger。
- VERIFIED 要求唯一 dispatch/post、原 SHA、JSON-RPC 对象格式，以及 dispatch 明载的请求 JSON-RPC id 与响应 id 一致。
- 冻结 ledger 未保存独立请求 JSON-RPC id 或请求 params；仅响应 id 与 ledger request_id 相同不能证明绑定，因此相关 body 为 UNKNOWN 并排除。
- 本次输出候选分母为 0 表示没有已绑定的 body 可据以重算，不表示实际事件为 0。
- 排除响应另列原 `result` 与唯一原 receipt/tx 副本的深等比较；该比较不提升 response binding 状态。
- 真实 `parent-review1/id-mutation.body` 的错误响应 id 即使重算 SHA 也会被生产入口排除。
- receipt 与 tx 仍须分别唯一且与原 RPC result 深等；缺原件、冲突副本或原 SHA 问题为 UNKNOWN。
- Swap 只按标准 V2/V3 topic、字段长度和唯一事件计数；损坏 shape 单列，重复事件去重。
- 区块窗用 ledger 的 block span 与 manifest 边界筛选；实际 request params 未记录，scope params 完整性标 UNKNOWN，不宣称完整窗口。
- 初始失败与恢复成功区块窗分开；账本 request/post 时间差只表示记录间隔，不代表 RPC 延迟。
- 源说明里的数字只作定位指针，不作为原始请求或结果证据。
- 费用样本输出已知失败执行费部分和完整性标记；任何 receipt、fee 或采样块缺失时 sample total 为 UNKNOWN。
- World Chain 原声明样本有 198 笔缺原 receipt；不补采、不用已知部分外推完整样本或窗口。
- 未能由绑定与范围记录证明的事实保持 UNKNOWN；本索引不写审批结论。
