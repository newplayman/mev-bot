# N015 MultiversX v2-luna 交付说明

- 分支：`nevm/n015-multiversx-luna`；本轮只读冻结 high cache，网络请求 0；未改旧采集器、旧验证器或原缓存。
- 冻结输入：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/MULTIVERSX/20261010T212614Z-high`；本轮独立输出：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/MULTIVERSX/20261010T212614Z-high-luna`。缓存小于25MB，输出远低于2GB。
- 缓存窗口 UTC 2026-10-10 20:29:52–21:29:52，3600秒；round 36497547–36497935，epoch 2259。复核对象仅先前挑出的3笔例，不是概率样本，覆盖率UNKNOWN。
- 实现：`tools/onchain_research/n015_multiversx_luna.py`。缺SCR树闭合证明时三态判据返回UNKNOWN；验证 expected result hashes 与原交易hash父链，不接受missing flag替代实际schema。swap身份要求执行、pool、输入/输出资产及金额，按完整身份去重；只见方法/事件字符串返回UNKNOWN。规范化owner ledger正例单独标记为合成测试。
- 实际验收命令：`python3 tools/onchain_research/n015_multiversx_luna.py --self-test --audit`，退出码0；实际输出保存在 `.../20261010T212614Z-high-luna/audit.log`。6项断言：规范化正例strict=true；相同事件折叠；跨shard空/缺SCR证明UNKNOWN；结果hash未闭合UNKNOWN；错owner false；库存归属缺失UNKNOWN。
- 独立金额/签名者复核：逐条将冻结原始 operations 的 sender/receiver 与顶层 tx sender 比对，金额与资产原样列入 RESULT.json；tx1 有一条 owner收款未带 token identifier，保留UNKNOWN；失败tx3的同量转出/转入不当作已实现资产流。- 实际候选摘要：tx1成功 nonce12785 shard0→1，gas25299184、fee687106840000000 atto、results9，strict UNKNOWN，缓存SHA `b9eb1501ec4cfacdd4272ab0d10598ddf96fead4b2b056f91017a6dec34762f2`；tx2成功 nonce10 shard1→1，gas14841823、fee407303230000000 atto、results4，strict UNKNOWN，SHA `056f73b0e77283790b7fd784f976d191a2397da526de23f5e57f674d345fb7cb`；tx3失败 nonce12784 shard0→1，gas20000000、fee429185000000000 atto、results1，排除，SHA `77d656aeb160846e6e5c6b7570bbb91ea1dbde3676289b02303274dc5e1c9f31`。金额/签名者/浏览器URL逐笔见 RESULT.json。
- 本批样例：严格证明0、UNKNOWN 2、失败排除1；n=3非概率样例，DEGENERATE，不能推出总体0。成功样例fee合计1094410070000000 atto；失败fee429185000000000 atto另列。gross A出入/毛利/USD净额/tips/rent与资源抵扣/失败同actor费用/设施可达净额都UNKNOWN，未定价3笔。
- 日化公式 `known_net / (window_seconds / 86400) / sampling_rate`；本轮known_net和sampling_rate均UNKNOWN，不计算数值。用户要求的拟N003行在 PROPOSED_ROW.json，待一级合并/裁决。
- 官方/浏览器来源URL：`https://docs.multiversx.com/developers/developer-reference/transactions/`、`https://docs.multiversx.com/developers/developer-reference/smart-contract-calls/`、`https://api.multiversx.com/`、`https://explorer.multiversx.com/`；链接沿用冻结首批来源，本轮不联网。
- 建议总体UNKNOWN待一级裁决；链上结论为负可以接受，不粉饰。没有用全网空检测集宣称0，也未因100 USD/day阈值关闭。
- 包含实现、owner-operation 断言及结果的内容 commit SHA：`80479369dd85c21cfd7a6bdfe3fc0f38600c1cba`。本说明记录该SHA；其后仅更新此说明中的提交记录。基线提交后 `git status --short --branch` 实际输出为 `## nevm/n015-multiversx-luna`。
