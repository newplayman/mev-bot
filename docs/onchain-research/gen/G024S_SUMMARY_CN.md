# G024S 三链普查汇总

- 普查目标与范围：Astar / Fuse / Shiden 的真实时间戳冻结输出窗口；严格使用无 key 公共免费端点，无账户/无私钥/无交易发送。
- 快照 Freshness：Astar 与 Fuse 最新块时间与观测 UTC 滞后均在几秒内（FRESH），无 STALE_ENDPOINT_SNAPSHOT；Shiden 因网关超时未获得快照，当前 identity 与 window 保持 UNKNOWN。
- Astar（chainId 592）：3600 秒输出窗口（544 块），返回 0 条受支持 Swap 日志，qualified 候选 tx 0 笔；候选 0 仅支持 topic 特征，不证明机会不存在、真实闭环 0、bot 0 或 ABANDON；logs cobertura UNKNOWN。
- Fuse（chainId 122）：3600 秒输出窗口（721 块），返回 8 条受支持 Swap 日志（8 笔单跳交易），qualified 候选 tx 0 笔；候选 0 仅支持 topic 特征，不证明机会不存在、真实闭环 0、bot 0 或 ABANDON；logs cobertura UNKNOWN。
- Shiden（chainId 预期 336）：主端点返回 HTTP 504 Gateway Timeout（仅实证该端点不可达，不证明全链或所有免费端点不可用）；备选端点实测声明因无 ledger/raw body 证明撤回为 UNKNOWN，不硬编 SSL/403 原因；identity、window、candidate 均保持 UNKNOWN，不以 0 充填。
- 闭环与经济诊断：三链抽样候选量均为 0；未向公共 `tools/onchain_research/cycle_closure.analyze` 输入候选；closed_loop 保持 UNKNOWN，不称真实闭环 0；observed token cycle 计数 0 仅供诊断；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED；资产符号/decimals 未实证不充 ETH；路线、净利润、bot 数量与 infra 成本均 UNKNOWN；证据待齐不做 G015 定档。
- 费用追溯：Astar（20/544 块）与 Fuse（20/721 块）完成确定性采样；因两链候选均为 0，top3 to 为空，匹配 0 笔目标交易；未扫块费用与全窗失败总费用均保持 UNKNOWN，不把样本零失败当全窗 0。
- 审计核数与预算状态：已跟踪请求共 164 笔（Astar 84 笔、Fuse 78 笔、Shiden 2 笔）；163 笔有效 response body SHA-256 全量核验通过，1 笔超时无 body 异常（astar-000033）另计不冒充 SHA 通过；全任务总请求因存在未入账探针标记为 UNKNOWN（已跟踪 164 笔已证）；预算覆盖状态定为 UNKNOWN_UNLOGGED_PROBES，不声称全任务请求完整或已证明预算遵守；离线核对证据外置于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024s/repair-offline`。
- 离线验证：offline 单元测试包含 missing-probe 预算状态 UNKNOWN 校验，全部通过；纯离线交付，零新增网络调用，原件 SHA 前后一致。


## 二级最终验收附注
- 部分接受已跟踪164请求/163原响应与最后冻结窗口；全任务请求数及预算遵守 UNKNOWN_UNLOGGED_PROBES。备用端点实测与SSL/403声明撤回，Shiden仅两次所试端点504有证。
- sourcesha的189项中186项一致；exit.json、launch.json、high.log在执行器收尾时改变，排除动态控制文件，不声称189原件全部不变。
- Astar/Fuse分别初采46/39与增量38/39请求，不拼成连续采集。候选0只限标准Swap筛选；全路线、净利、基础设施成本与G015三档证据待齐。
