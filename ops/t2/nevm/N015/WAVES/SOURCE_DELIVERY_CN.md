# N015-WAVES 研究交付报告

- 目标与环境：Waves 主网原生 Ride / DEX / AMM 生态；45min 墙钟；工作区 nevm/n015-waves，缓存唯一落盘于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/WAVES/20261010T231506Z`（2.4MB <= 2GB）。
- 冻结窗口：区块高度 5439070 ~ 5439130（共 61 个完整区块，时间跨度 3753.54 秒，覆盖 2026-10-10T22:12:12Z ~ 2026-10-10T23:14:45Z）。
- 数据落盘：无 key 官方公开节点 `https://nodes.wavesnodes.com`（Waves v1.6.4-1-g2ef3164），限速 <=0.5 rps；保存全部区块原始 JSON 与 202 笔关键交易（200 笔 Type 16 InvokeScript，2 笔 Type 7 Exchange），记录完整 HTTP status/SHA256/latency/UTC 请求清单。
- 交易状态与费用：全窗口 530 笔交易 applicationStatus 均为 succeeded，失败交易数 = 0，失败费用 = 0；feeAssetId 全部为 null，全额由原生 WAVES 支付手续费，sponsored fee 代币支付数 = 0。
- 判据验证：运行 `PYTHONPATH=. python3 tools/onchain_research/n015_waves_test.py`。合成正例（gross_out=1000, gross_in=1100, net=+100, swaps=2）PASS；合成单 swap 与净亏损用例 REJECT；测试判据具备完全动态反转能力，无写死结论句。
- 严格循环审计：全量解析 202 笔关键交易 stateChanges/transfers/invokes 及 Type 7 匹配订单，严格单笔原子闭环候选数 = 0。状态判定为 `NO_CANDIDATE_OBSERVED_DEGENERATE`，判据退化状态为 `DEGENERATE`。
- 排除原因拆解：swap 次数不足 2 次排除 186 笔（含 180 笔无 swap、6 笔单 swap）；非同资产净正闭环排除 14 笔（含多跳单向 swap 与协议金库回购）；Matcher 撮合订单排除 2 笔（Type 7 属于双边订单撮合而非单主体原子循环）。
- 异步交易注意：检测到地址 `3P8auNWJkxxByyJtwErFXaxiXcGM45qQ1hA` 存在同时间戳跨交易的多笔 DEX 兑换（如 B6y4Kv7p 与 FR2WNP3uv 互为镜像反向交易），属于异步非原子套利，严禁与原子交易合并统计，已按规则排除。
- 美元与日化核算：真实循环毛利/净利/日化/可达覆盖比/总执行成本均标记为 UNKNOWN。无法折算，原因是 X：严格候选数为 0 且无经审计的主网即时币价源，空检测不可盲推全网 0。
- 建议评级：根据判据退化与样本限制，研究建议标记为 `WAIT_T1_RULING`（待 T1 裁决）；负结论可接受且无粉饰。
- 真实排除样本：已完成 3 笔真实样本审计与断言（Ho6S929pFbYE... Type 7 Matcher、4vnpD5WKWckr... Type 16 方向 Swap、E3zGRLCxzLzN... Type 16 合约回购），详见 RESULT.json。
- 交付产物：`ops/t2/nevm/N015/WAVES/RESULT.json`、`ops/t2/nevm/N015/WAVES/PROPOSED_ROW.json`、`ops/t2/nevm/N015/WAVES/DELIVERY_CN.md`、`docs/onchain-research/nevm/N015_WAVES_CN.md`。
