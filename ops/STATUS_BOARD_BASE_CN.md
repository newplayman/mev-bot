# Base 研究线状态板

| 线 | 更新 UTC | 状态 | 进行中 | 阻塞/待批 |
|---|---|---|---|---|
| t2-base | 2026-10-08 | 立项，待 t2-base 启动 | — | 用户提供免费 RPC key（`~/.config/mev-research/base_rpc.env`） |
| t2-base | 2026-10-08T16:02:13Z | [DONE] T-000 接手对账完成 | 按用户指令等待 INBOX；T-001/T-002/T-003 已登记未启动 | 无待批；RPC 配置存在且权限 600，端点有效性待探测 |
| t2-base | 2026-10-08T16:04:00Z（指令时间） | T-001/T-002/T-003 已并行派发 | luna-medium：t001_entry / t002_rpc / t003_census，各独立工作树 | T-003 正式抓数依赖 T-001 地址核验；仅两个 Alchemy HTTP 值非空 |
| t2-base | 2026-10-08T16:24:59Z | T-001 首轮证据与 T-002 客户端已验收合并 | T-003 首轮收尾；Base 当前 factory 91/91 pair 与 1 笔真实清算 | OP 配置返回 Base chainId；历史覆盖与同块 USD 利润证据不足；T-002 跨日用量缺陷已修复 |
