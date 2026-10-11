# G024AH EDU Chain 主网

- 原窗口：block 76386722–76386724；实测 timestamp 1791676808–1791679228，实际仅 2420 秒，非完整约 1 小时。
- 首次 snapshot：chainId 41923；latest block 76386724；观测 timestamp 年龄约 9 分 16 秒，超过 120 秒 freshness 阈值；阈值不证明同步。
- endpoint：`https://rpc.educhain.xyz`；公开网络目录所列；实测 chainId 匹配。
- 本次可查询窗口的 V2/V3 Swap topic log 数 0，合格候选总数 0，receipt 样本 0；archive/pruning 完整性 UNKNOWN。
- V4 正确形状事件 0；hook 与其他非标事件 UNKNOWN；没有对未支持事件补零。
- 费用 full-block 样本未启动（无候选）；全窗费用、native symbol/decimals、USD 均 UNKNOWN。
- 本次 9 请求；累计本链 9、全任务 24。ledger 含 pre/post 与 raw SHA；窗口 manifest 和 actualstdout 外置 `.../gen/g024ah/`。
- closed_loop、路线、净利、infra、bot count、G015 tier UNKNOWN；闭环 fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- 结论：仅短且陈旧头部可得窗口无已识别候选；不可外推完整小时或策略不存在。
