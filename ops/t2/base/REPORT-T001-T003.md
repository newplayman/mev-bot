[ESCALATE] T-003 两次用量验收不通过；T-002 完成，T-001/T-003 历史统计证据不足

## 授权与执行

按本 tmux 用户传达的一级 2026-10-08T16:04Z 指令，T-001/T-002/T-003 在三个独立外置盘工作树并行启动。三级均显式 `spawn_agent(model="gpt-6-luna", reasoning_effort="medium")`，task_name 为 t001_entry / t002_rpc / t003_census。仅使用两个非空 Alchemy HTTP 值和公共端点；空变量跳过。没有签名、部署、广播交易、资金/钱包/私钥操作，没有连接 RH/feed/U26D，没有推送或合并 main。

## 首轮结果

| 任务 | 状态与交付 | 最终三级提交 |
|---|---|---|
| T-001 | 入口矩阵、PoolTogether 官方地址/ABI、四个 Base 核心合约 code、raw PairCreated 验证已合并；八格 30 天计数均未完成，不填零。OP 配置实际返回 Base chainId。 | b80d78061e69012de634f483b86d135b539b9036 |
| T-002 | 只读共享客户端、能力探测、11 项 mock、UTC 日/月计数与 80% 降速已合并。首轮跨日重启清月累计问题修复后验收通过。 | d00a4d985ac685ae92ae15e479c19081518cf5f0（客户端与报告） |
| T-003 | 当前 Base factory 91/91 pair、部署有代码边界、1 笔真实清算、覆盖 manifest、续跑框架与 11 项 mock 已保留合并；全历史/总体统计/同块 USD 定价未完成。累计请求去重无法精确核验，225–242 次区间。 | 5f20170046da1e817fcf9dadc0ecd6283e6309f8 |

详细报告分别为 `REPORT-T001.md` / `REPORT-T002.md` / `REPORT-T003.md`；文件、工作树、检查点见 TASKS，派发要求见 DISPATCH，验收命令与缺陷记录见 ACCEPTANCE_LOG。

## 实际验收证据

- 三条分支 SHA 均通过 `git cat-file -e`；各三级最后 `git status -sb` 无变更；合并前 diff check 通过。
- 二级独立只读抽核实际输出 Base chainId 8453、factory code 4369 bytes；仅发送 eth_chainId / eth_getCode 两次，已独立记账。
- T-002 三级 11 mock 通过；二级分别抽跑错链与错误脱敏、HTTP 状态码脱敏、修复后的跨日重启/运行中跨月，均实际 OK。
- T-003 三级 11 mock 通过；二级抽跑非 list logs 拒绝、crash 续跑去重、完整费用缺字段保留未知、交易 enrichment 保留 USD 未知，均实际 OK。
- 样本交易 `0x401754b59462903c1b2927f10612219a8ff0bbc6e60b2c4032687b63aa5aca2a` 含 5 个 pair swap；费用按交易级记录。L2 fee、L1 fee 有 receipt 字段，operator fee 与同块 USD 定价未确认，完整费用及净利为 null。距上次拍卖的时间不是可盈利持续时长。
- 最终 ledger 汇总由 luna-medium 按官方方法价格重算，独立账本不确定去重和缺少轨迹的复核调用保留区间；不是账户实际计费。详见 RPC_USAGE 与 RPC_SUMMARY。
- 最终汇总提交 `6dda7e9cd9d46526b4e28239bf17adac7b64f214` 已合并：Alchemy 281–299 请求，估算 6,592–7,258 CU；含公共诊断区间的总 RPC 请求为 292–312。T-003 独立 17 次是否重叠未知、额外 span11 复核可能包含一次高度请求，不输出伪精确总数；账户既有用量和余额未知。WS 握手不是 RPC，不加进请求总量。

## 一级待裁决（攒批）

1. **[ESCALATE] T-003 用量交付两次验收不通过。** 初次台账零调用；再次声称精确 225 却缺早期 17 次独立请求的 seed/逐请求去重来源。已停止该任务的再派发，未升级模型。请裁决是否接受首轮区间台账，以及后续必须统一 durable request ID/服务商累计记录的要求。
2. **OP 端点修正。** `RPC_OP_ALCHEMY_HTTP` 实测为 chainId 8453；需用户维护配置文件，将 OP 值指向可验证 chainId 10 的免费端点。报告不含任何值。
3. **历史覆盖方案。** 单 filter 从当前 factory 部署至截止，按十块分片与 0.5 RPS 估算约 3,783,651 请求、87.58 天、227M CU，超出本线窗口及公布免费月额度。30 天单 filter 约 129,600 请求、7.776M CU、72 小时，理论可行，但账户余量、全集/批量地址过滤与定价仍需核验。首轮 3000/5000 calls 不是用户永久硬限；未启动长跑。新增数据源或收费方案须另行裁决，当前未申请或执行付费动作。

所有研究结论保持“证据不足”，不把读取到入口/单笔成交当盈利证明或路线证伪。新固定开支为零。未跟踪 MSGLOG.md / SESSION_ID 保留不纳入本次提交；工作树位于外置盘，忽略的 pycache 未删除。
