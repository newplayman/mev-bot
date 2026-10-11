# N015-ECASH 部分交付

- 当前完成：只读探测器、官方线索记录、HTTP原文及hash证据、结构化 UNKNOWN 结果与候选行。
- 当前窗口：本地实际采集仅为7个GET探测；非1小时区块采样，不能推断链上总体活动。
- 可复核数据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/ECASH/20261011T020348Z/` 中 `http-manifest.json`、每条 `http-*.body`、`RESULT.json`、`PROPOSED_ROW.json`。
- `chronik.e.cash/` 返回200 HTML；6个路径探测中 `/xec/` API相关5项均404；未确认公开REST接口/主网。
- 合格实际样本数0；因接口/链网与窗口未确认，所有收益、费用归属、owner、Agora covenant fill、净额与分档为UNKNOWN。结论为负是可接受、甚至预期的结果，不要粉饰。
- 实际命令：`python3 -m py_compile tools/onchain_research/n015_ecash_probe.py`（exit 0）；`python3 tools/onchain_research/n015_ecash_probe.py`（exit 0，7条GET，2条200、5条404）。
- 边界：未注册/付费、未连接节点、未签名或广播；未造交易样本；缓存写入外置盘。
