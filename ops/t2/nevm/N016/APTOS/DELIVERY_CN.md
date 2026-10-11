# N016 Aptos 交付

- 原执行器档位：gpt-6-luna medium；仅做 Aptos wrapper/guard 小返修。source commit / 当前 HEAD `9839c46a5c3fb0aada2519a1378caad69935bc22`（原始 clean 基线，本轮未提交）。`git status --short --branch`：`## nevm/n016-aptos-economic`；M `docs/onchain-research/nevm/N016_APTOS_CN.md`、`ops/t2/nevm/N016/APTOS/PROPOSED_ROW.json`、`ops/t2/nevm/N016/APTOS/RESULT.json`、`ops/t2/nevm/N016/APTOS/TEST_RESULT.json`、`tools/onchain_research/n016_aptos_economic.py`；?? `ops/t2/nevm/N016/APTOS/DELIVERY_CN.md`、`ops/t2/nevm/REPORT-T078.md`。wrapper SHA256 `fbcc1ad3a291e12701eb359384815f37df57c73ca3cfdfe39134eff3152f3c2a`；shared closure SHA256 `8470a21b6d60a3cf968258aefe6098852aaab481b632b01f5ac37b3901496587` 且未修改。
- 输入 raw：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/APTOS/20261010T204320Z/incumbent_raw_txs.json`，SHA256 `b84308d16b971b56be99282fadbc2d0eeea3f70170f91467adff94e5cd46c629`。该外置 N015 cache 只读；无网络、RPC、采集、安装或密钥动作。
- 范围证据：manifest 有 15 项、每项 20，合计声明 300；此 cache 目录仅发现 manifest 和 incumbent raw 等汇总文件，无 15 项 batch raw 文件。raw 中 100 笔、窗内 57 笔。版本端点差 `7561326546-7560854944=471602`，含端点为 471603，不沿用旧 47,602 文案。单 actor cache 不支持全链人数/top1/日化。
- 保留二级核过的 57 笔、成功51/失败6；成功费 3,848,880、失败费 1,619,280 octas。原始 raw SHA 与三样本如下：

| Tx | version | FA unresolved | 已知 gross/fee 摘要 | pattern/potential/strict | final |
|---|---:|---:|---|---|---|
| `0x8423fb6ea0b1a4a5c52e50230864cc729dab76d062cfd06e10b08feb3bebe78b` | 7561092136 | 13 | FA `0xbae207…`: gross out 61,425,464 / in 61,428,961 / net +3,497；fee 198,030 | true / true / false | null |
| `0x069dd7bf8220dd2b5f9f4102688f0ebfa0d9ebf105c51447d773eda47bf085a1` | 7561230772 | 17 | `fa:0xa`: out 3,376,039,730 / in 3,376,093,817 / gross +54,087；fee 236,250 | true / true / false | null |
| `0x03eb0ab667295b98e4ce0b3993c589b0895387f857b082d12bfa8aae7aa52fe7` | 7560910505 | 12 | `fa:0xa`: out 3,178,100,390 / in 3,178,627,223 / gross +526,833；fee 155,820 | false / false / false | null |

表内费用单位均为 octas；gross 与费用是已知子账本数字，不等于完整盈亏。首两笔 unresolved owner 令闭环 UNKNOWN。
- selftest：`python3 -B tools/onchain_research/n016_aptos_economic.py --selftest --audit-samples`，7/7 PASS。真实两笔候选只断言 pattern/potential、owner unresolved、strict false、final null。完整 positive control 为显式合成输入；另外验证失败状态、重复 fill、未知 FA 阻断严格判据/净额。
- 输出与报告一致：patterns=2、potential=2、strict=0、strict actor n=0（DEGENERATE 排除总判）；`fa:0xa` 已知 gross net +2,337,516，减已知成功/失败 fee 5,468,160 得部分子账本算术 -3,130,644，完整净额 UNKNOWN。无日化结论。
- 价格/USD 与设施 quote 未知；不使用窗口外快照、不将资产按 1 USD 估值。
