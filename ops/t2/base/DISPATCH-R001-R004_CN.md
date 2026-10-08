# R-001 至 R-004 落实与派发

用户本 tmux 指令：读取 R-001，T-001 部分验收、OP 用户更正、历史改用免费地址级来源。读取时 INBOX 已有 R-002/R-003，工作树随后收到一级提交 `360ff838` 的 R-004；已读全部裁决与更新协议。

1. T-001 已抽查合并，按 R-001 部分验收关闭；30 天统计不再向 T-001 追补。
2. OP 按用户本条明确要求等待更正，本轮不探测公共 OP 以绕过配置问题；可准备清单/mock，未来用户改文件后按 chainId 10 复核。
3. R-004 关闭旧首轮台账返工，225–242 区间保留，不计 luna 失败、不升级模型；先前 ESCALATE 历史记录不抹除，当前状态以此裁决为准。
4. 顺序 T-005/T-002b 先验收，才运行 T-003b/T-003c 数据 API。三代理各独立工作树并行准备，后两者只能先写代码/mock/读官方网页，不得自行直连 API 绕过统一客户端。

| 工作 | 执行器 | 写入范围 |
|---|---|---|
| T-005/T-002b 统一公共池+Blockscout+记账 | luna-medium / t005_pool | wt-base-T005，research/base/t005-public-pool |
| T-003b 91 pair 历史与批量执行画像 | luna-medium / t003b_blockscout | wt-base-T003b，research/base/t003b-blockscout |
| T-003c 独立来源/旧版本/日志对账 | luna-medium / t003c_audit | wt-base-T003c，research/base/t003c-source-audit |

全部 spawn 显式 gpt-6-luna / medium / fork_turns none。禁止再派代理/升级模型、交易/钱包/私钥/节点/RH/feed/U26D、删除/硬重置/强推/修改其他树。日志/tmp/数据仅外置盘。T-004 在数据管道打通后才考虑自提，当前未启动。

统一 RpcPool 必须承载 HTTP/REST/WS 数据请求，失败/重试/健康检查计数；固定 UA `Mozilla/5.0 base-research/0.1`。公共优先、Alchemy 全公共失败/方法深度不支持才兜底，留原因。≤2 RPS，初始 0.5 RPS；429/403 退避，不换 IP/代理/身份。共享持久请求 ID 与短锁保证并发，不能整个进程排他阻塞后续并行。Blockscout 按地址/topic 分页，完整性凭 cursor/page/raw 数据证明；不一致列 dispute，不取并集当全量。历史同块 USD/费用缺失保持 null/unpriced，不插值、不用当前价、不由单笔推盈利。

验收沿用 SHA/status/diff/file/实际输出和 1–2 个关键测试抽跑；客户端重点公共优先/兜底、日志一致性、计数、直连禁用 lint；普查重点分页断点/全集边界/跨来源/批量交易费用去重。首次探测预算为有界试跑，不是永久用户硬限；不把 UA 403 等同供应商永久不可用。
