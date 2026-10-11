# G024AH Zircuit 主网

- 原窗口：UNKNOWN；两次均未取得真实起始边界时间戳，不能声称完成约 1 小时覆盖。
- 首次 snapshot：chainId 48900；block 35871775；timestamp 1791679765；freshness UNKNOWN（首次尝试未记录年龄字段）。
- 第二次 snapshot：block 35871811；timestamp 1791679837；观测时 timestamp 领先 0.41 秒，绝对时间差在 120 秒阈值内；不证明同步。
- endpoint：`https://mainnet.zircuit.com`；identity 依据 Zircuit RPC 文档；实测 chainId 匹配。
- 候选总数、V2/V3 log 覆盖、receipt 样本：UNKNOWN；不是零。
- endpoint 在边界块 timestamp RPC 两次 TLS EOF；每次 15 请求，累计 30（全任务累计 68），未切端点。
- 原始 request ledger/raw body SHA/manifest/actualstdout：外置 `.../gen/g024ah/`；失败无响应 body，SHA UNKNOWN。
- fee、native identity、USD、closed_loop、route、net、infra、bot count、G015 tier：UNKNOWN；闭环 fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- 结论：公共端点可识别主网，但时间边界不可得；不据此推断活动或策略等级。
