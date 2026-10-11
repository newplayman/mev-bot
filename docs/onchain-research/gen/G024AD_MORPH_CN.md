# G024AD Morph

- 公开免 key RPC `https://rpc-bgw.morph.network` 实测 chainId 2818；成功窗口块 28100785–28102637，真实 timestamp 1791675664–1791679263（3599 秒）。
- 首次宽范围时间戳探测遇 null（块 14051305），记 UNKNOWN；随后以真实时间戳指数括界并二分，未以固定 blocktime 推算窗口。
- 窗内 27 条 Swap topic 日志，5 个 tx 各至少 2 条 shape 合格 V2/V3 Swap；确定性抽样 5/5，5 份真实 tx/receipt 输入公共 `cycle_closure.analyze(tx,receipt)`。
- 原成功窗口采集 59 次请求；含首次失败探测累计 62 次，ledger 124 行（62 pre + 62 post）。raw、SHA、逐笔 JSON/CSV、manifest 与 stdout 均在 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ad/`。
- V4 指定 topic 命中 0；hook/非标 topic 未穷尽，均 UNKNOWN。失败费抽样 20/1853 块（1.08%），样本 top-3 `to` 匹配 0 笔，故样本无匹配，费用推断 UNKNOWN；其余覆盖与全窗费用 UNKNOWN。
- native symbol/decimals、USD、L1/完整 fee UNKNOWN；receipt-sample signer top1/HHI=0.40/0.28，to=0.40/0.36（n=5），仅样本地址集中度，不是 bot 识别。
- closed fixture NOT_TESTED，WETH/native NOT_VALIDATED；closed_loop/route/net profit/infra/bot count、G015 均 UNKNOWN。
- 网络参数见 [Morph 官方开发文档](https://docs.morph.network/docs/build-on-morph/developer-resources/contracts)。
