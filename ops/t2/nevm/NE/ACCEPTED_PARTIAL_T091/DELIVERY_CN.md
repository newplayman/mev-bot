# 交付：NE HIP-4 BTC 日度二元市场成交量

结论来自本轮实际主网响应：当前 BTC 日度二元 outcome 身份可验证，但最近四周历史 ID/已结算归档覆盖未建立，故四个滚动周的完整 USD 成交量均为 UNKNOWN。**负结论可接受，甚至是预期结果，不做粉饰。** 这不是“成交为零”，也不能用部分观测值低于 $3M 判定放弃。

## 文件与证据

- `RESULT.json`：冻结快照 `2026-10-11T09:43:20Z`、四个窗口、判据、API 请求、字段覆盖、真实响应 SHA 和未知项；两侧 candle 响应晚于终点且整根 candle 超过请求 `endTime`，只作原始观察，不计入冻结下界。
- 原始缓存：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ne/20261011T094225Z/`；共 5 个最终响应，合计远低于 1 GiB，最大响应 96,806 bytes（≤8 MiB）。探测阶段实际请求总数 8（首轮 3，含 candles 的定稿轮 5），每秒不超过 1 次；状态均 HTTP 200。API 错误文本仍保留原响应，不据 HTTP 200 推断无市场。
- 至少三份独立真实响应核验：`outcomeMeta` SHA-256 `c59dec96d9b73f163ea76b1325a2c510440a5f109f6d8311059cf56ceefae5dc`；`spotMeta` `a84545ef4addc99185c5124f216902af6375ea43e8c64637bb546e3738863fc5`；`metaAndAssetCtxs` `ac66430c60e58537d1951440e5ad137ee142e40bb0147894f2e31c481940475c`。candle 两侧的 SHA 及逐请求 payload/status 在 RESULT。
- 覆盖清单：主网当前 outcome identity、spot/perp 元数据用于排除混淆、BTC outcome 两侧各 1 根 1d candle、四个滚动周范围、当前字段的 close×base-volume 近似值、成交双计与阈值边界测试。**未覆盖**四周每日已结算合约清单、全量交易页/游标、独立 USDC/USD 稳定报价、完整周成交。
- B3 Q5 指出 HIP-4 是短锁定候选且活跃度待核；历史 `$1.2M/9月28日` 未用作当前数据。官方文档称 `outcomeMeta` testnet-only，而主网本轮实测返回有效 metadata；两者冲突不消除归档缺口。

## 判据与触发

完整周 `<$3,000,000` 才放弃；完整周 `≥$3,000,000` 候选交一级。不完整周只有可证下界 `≥$3,000,000` 才可列部分候选；本次 USD 下界 UNKNOWN，因此不触发任一正向结论。若后续完整最近周达到门槛，再另行提交 14 天、5 分钟基差观察 SPEC；本轮不启动观察。

## 验收

- 测试命令：`python3 -m unittest tools.onchain_research.test_ne_hip4_volume -v`；实际输出 6 tests passed。覆盖阈值翻转、部分周边界、缺页不当零、成交 tid 去重、close×base-volume 计算。
- 运行命令：`python3 tools/onchain_research/ne_hip4_volume.py '/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ne/20261011T094225Z' '2026-10-11T09:43:20Z'`；输出 request_count=5、5/5 状态 200、两侧 candle 各一行。
- 源 commit：`8cd42cc57c12fd3f423a554a70f18915993cac53`。角色卡与 INBOX 在本工作树缺失；以用户本轮任务约束执行。
