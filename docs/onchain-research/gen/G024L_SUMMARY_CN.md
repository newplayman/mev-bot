二级验收附注：仅接受有界诊断；66候选样本真实闭环UNKNOWN，不称零闭环。Ronin/Kaia同to抽样13/1笔均成功，只该样本无失败，全窗失败费/完整费用/net/路线/G015证据待齐。链上3600秒窗与实际采集时长分别报告，不外推。

# G024L 三链普查汇总

- 普查目标：Ronin、Chiliz、Kaia 的近一小时真实 timestamp 边界锚定 Swap 候选交易；只读公共免费端点，不使用 key/账户/私有节点。
- 窗口与陈旧校验：三链端点 latest block lag 均 ≤ 1.0s，均判定为 CURRENT 快照（未触发 STALE_ENDPOINT_SNAPSHOT）；窗口按实际边界块 timestamps 精确锁定 3600 秒。
- 候选提取与抽样：Ronin 643 logs/101候选/抽样50对真实 tx+receipt；Chiliz 12 logs/0候选/抽样0；Kaia 111 logs/16候选/抽样16对真实 tx+receipt。
- 闭环诊断：全部抽样 receipt 均交由公共 `tools/onchain_research/cycle_closure.analyze`；Ronin50笔/Kaia16笔 `closed_loop` 均为None（UNKNOWN/未验证）；Chiliz无候选未测。`observed_token_cycle` 真值计数0只诊断。
- 状态留白：closed fixture 标 NOT_TESTED，WETH/native 标 NOT_VALIDATED；route、净利、bot 数、基础设施成本及币种/USD 费用均标 UNKNOWN；不做 G015 定档。
- 同 to 失败费用追溯：每链确定性抽样 20 个 full block，top3 to 分别匹配 13 笔（Ronin）、0 笔（Chiliz）、1 笔（Kaia）真实 status0/1 receipt，样本内失败数均为 0；未扫块费用、全窗失败总成本明列为 UNKNOWN，不将样本零失败误推为全窗 0。
- 请求预算与限速：每链 ≤1 rps、全局 ≤3 rps；总计发起 298 次唯一 RPC 请求（Ronin 173、Chiliz 44、Kaia 81），远低于每链 1500、总 4500 上限；无 429 速率限制触发。
- 数据外置可审：逐笔 request/response ledger（共596事件）、raw body、manifest、csv/jsonl 均保存在外置 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024l`；raw SHA256 全部校验一致；代码仅落地于本 worktree，单元测试全部通过。
