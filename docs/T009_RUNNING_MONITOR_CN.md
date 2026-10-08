# T009 采集器运行监控与小报告拉回规范及实测对账 (Attempt 2)

## 1. 监控设计与铁律
- **只读连接**: 仅通过 SSH (`-i /Users/bendu/.ssh/aws-rh.pem`) 对指定运行目录 `/data/census_work/T009_nodeactivate_luna_v6_20261008T1702Z/run` 进行只读巡检，严禁任何代码构建、部署或写操作。
- **严格传输合同 (<= 32KB)**:
  - 任何拉回的单份 state 文件通过 `head -c 32768` 截断，且内存校验 $\le 32\text{KB}$。
  - 日志文件只读取最近 100 行且截字节 $\le 32\text{KB}$（`tail -n 100 | head -c 32768`）。
  - 严禁对增长中的 raw 文件（`runtime_evidence.jsonl`, `evaluations.jsonl`, `api_poll_evidence.jsonl`）执行整搬或 `cat`。
  - `commands.stdout.log` 执行截断保护，禁止把大段 raw 内容灌入日志。
- **节点端流式小摘要 (Node Streaming Summarizer)**:
  - 在节点以 `nice -n 19 python3 -c '...'` 标准库单遍流式统计，仅输出 $\le 32\text{KB}$ 结构化 JSON。
  - 明确统计：`scanend_epoch`、当前文件字节数、未换行残缺行（partial line）计数、块号连续性、延迟分布、API 轮询与去重统计、评估统计。
  - 代码内嵌于 Mac 端监控工具中，执行前输出 SHA256 审计。
- **解耦预飞检查**:
  - `date -u`、`df -h /`、`test -f /data/census_work/P4_WINDOW`、`ps -p ...` 独立执行并单独保存 exit code 与 bytes。
  - 严禁使用 `|| true` 吞掉错误，未知状态明确标记为 `Unknown`，不假充 `ABSENT` 或健康。
- **无死结论句**: 所有结论句必须由判据变量拼装，能随数据正负翻转；结论为负不粉饰。
- **计算替代形容词**: 任何统计指标紧跟具体数值与差值，不使用模糊形容词。
- **判据退化显式报告**: 样本容量不足时显式标记 `DEGENERATE`，排除出全天或小时级年化外推。

## 2. 真实采样终态核查事实
- **首个完整 Canonical Block**: 块号 83474631，哈希 `0x237f14cdebcccef4d058ee3ab2d174137f888a5bafdbaa164b9173a98fce07ad`，Footer Epoch 1791479009.374492。
- **尾部完整 Canonical Block**: 块号 83477511，哈希 `0x1975f390cedd4663bffcd0020aa22669aa0d254c3d94a58b2ca47ac113058421`，Footer Epoch 1791479304.0775778。
- **连续采样时长**: 294.703 秒（目标 11100.000 秒，差值 -10805.297 秒，完成率 2.65%）。
- **停机归因**: 块号 83477512 处测得消费延迟 `consumer_lag_s = 2.078044s`，超过 `2.000s` 安全保护上限（差值: +0.078044s），采集器触发 fail-closed 记录 SAMPLING_GAP 并 exit 0；owner 安全停机并标记 `STOPPED`。
- **块号连贯性**: 83474631 至 83477511 间 2881 个完整块完全连续，无断号。
- **订单与收益**: 295 次轮询得到 4 笔唯一订单；53 笔评估记录毛利均为负（-376396892 最小单位），且 exactcall 回调 gas 未测算（GAS_UNMEASURED），净利确证次数为 0，净费用记为 Unknown。
- **退化标记**: 样本容量 n=53 < 100，标记为 `DEGENERATE`。
