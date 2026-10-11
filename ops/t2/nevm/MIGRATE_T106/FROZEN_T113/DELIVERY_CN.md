# MIGRATE_T106 交付

当前为 **PRE_SYNC_IN_PROGRESS**：已在 U26D 专属目录准备代码子集、去掉 Blockscout key 引用的公共 RPC 配置、T086 plan、manifest 路径映射辅助函数、dry-run 默认同步器和有界 handover 脚本。远端 `snapshot_pre_sync/data` 仍不完整，禁止作为续采目录；最终快照须待 Mac runner/launcher 正常退出后写入新目录。

已验证：U26D 初核及空目录/资源门槛通过；4 个 collector 模块、sanitized config 和 2 个 campaign plan 共 7 个 SHA 远端值与本地值相同；3 个真实 Gnosis raw 文件 SHA 逐项相同（64 字符哈希比较差异数 = 0）；路径映射和 ledger 续接测试 `2 passed`；映射 CLI `--help` 和远端 launcher/campaign `--help` 均成功。远端 helper SHA 与后续扩展的本地 CLI 版本不同，见 `RESULT.json`。三条 raw 交易样本及字段见 `RESULT.json`。

原 campaign 保持运行，最近观察的 runner/launcher/child 是 `97716/97719/37517`。handover dry-run 身份匹配；本轮未发送信号、未停止采集、未启动远端采集。

**门槛缺口：**请求账本当前只有累计 `requests_used`，且活跃写入时连续读取数值从 21919 变为 21920；没有逐请求 URL/query/status/error/bytes/SHA/time。此项不得声称已满足，二级启动远端前需按 `REMOTE_PLAN.json` 审查。真实结论为负是可接受、甚至预期的结果；不得粉饰。

新 Sui 任务路线：Mac 保留 Codex 编排；U26D 只跑限额公共 GraphQL adapter，跨任务聚合 RPS ≤1，使用最小 schema 与 task 私有 cache，raw 结果同步回外置盘并记录 URL/query/status/error/bytes/SHA/time。详见 `REMOTE_PLAN.json`。
