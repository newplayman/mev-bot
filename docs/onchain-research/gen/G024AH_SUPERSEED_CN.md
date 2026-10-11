# G024AH Superseed 主网

- 原窗口：block 32748256–32750056；timestamp 1791676195–1791679795，实际 3600 秒。
- 首次 snapshot：chainId 5330；latest block 32750056；timestamp 领先观测约 1 秒，绝对时间差通过 120 秒 freshness 阈值；不证明同步。
- endpoint：`https://mainnet.superseed.xyz`；与 Optimism superchain registry 一致；实测 chainId 匹配。
- 窗口内 V2/V3 Swap topic log 数 0，合格候选总数 0，receipt 样本 0；RPC archive/pruning 完整性 UNKNOWN。
- V4 正确形状事件 0；hook 与其他非标事件 UNKNOWN。
- 因无候选，20 块 fee 采样未启动；覆盖分母 1801 块、采样数 0，任何全窗费用仍 UNKNOWN。
- 本次 29 请求；累计本链 29、全任务 53。ledger、raw body/SHA、manifest、actualstdout 在外置 `.../gen/g024ah/`。
- native symbol/decimals、USD、closed_loop、route、净利、infra、bot count、G015 tier UNKNOWN；闭环 fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- 结论：该小时公开日志查询未发现符合规则候选；不能据此推断无 swap 或无策略活动。
