# T-001/T-002/T-003 派发与验收约定

授权：本 tmux 用户传达一级 2026-10-08T16:04Z 指令，完成 T-000 后立即并行执行现有 INBOX 三任务，覆盖此前等待要求。执行器均显式 `spawn_agent(model="gpt-6-luna", reasoning_effort="medium", fork_turns="none")`。每个子代理已收到 INBOX 目标、章程/协议/角色卡读取要求与安全硬线；不得再派代理或升级模型。

| 任务 | task_name | 分支 | 独立工作树 | 交付 |
|---|---|---|---|---|
| T-001 | t001_entry | research/base/t001-entry | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T001 | 入口矩阵、官方 PoolTogether 地址/ABI manifest、REPORT-T001、调用台账 |
| T-002 | t002_rpc | research/base/t002-rpc | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T002 | 只读 RPC 客户端、mock 测试、实测能力表、REPORT-T002、调用台账 |
| T-003 | t003_census | research/base/t003-census | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T003 | 可续跑历史普查、真实数据与覆盖 manifest、mock 测试、普查报告与 REPORT-T003、调用台账 |

T-003 立即开发独立框架，正式抓数等待 T-001 官方地址、ABI 与链上核验；T-001 地址优先发 T-003。T-002 接口就绪时通知，未就绪不阻塞独立框架。

RPC 仅安全解析用户维护 env 文件的非空 `RPC_BASE_ALCHEMY_HTTP` / `RPC_OP_ALCHEMY_HTTP` 与公共 Base/OP 端点，其余空变量跳过。禁止输出凭据、含 key URL、原始异常；每端点起始 0.5 RPS，三个任务总计同一 Alchemy 端点最多 1.5 RPS。T-001/T-002 初始各 3000 次调用，T-003 5000 次；每任务计方法与服务商，独立台账防共享文件冲突，由二级汇总。额度未知必须标未知，不杜撰百分比；核实免费额度，80% 降速告警。

日志数据分别放外置盘 `base-research-data/T-001/`、`T-002/`、`T-003/`。单任务 <5 GB，全线 ≤20 GB；临时/构建缓存仅外置盘。子代理不能修改主树 TASKS、状态板、RPC_USAGE，不能修改其他子代理工作树。

验收：实际 SHA、git status、文件存在、关键 diff、1–2 个关键测试抽跑；研究核实官方来源、链上采样、截止区块、缺口与可达性。单 factory 不自动代表全部历史；缺失数据不能填零，当前价格不能代替同块历史价，短样本不能外推收益。能力测试记录已测上下界，有限探测不能称绝对上限。完整交付才标完成；缺口如实写证据不足及续跑步骤。两次有效失败按协议升级一级，不自行换模型。

本次二级只统筹与验收，不亲自编写研究代码或批量抓数。通过后仅合并至 research/base-line，不合并 main、不推其他分支。
