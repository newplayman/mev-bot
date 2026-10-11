# G024AT 原始报价 cell 索引

工具离线读取 G026 冻结 raw，只索引原 cell，不采集、不请求网络、不回填摘要数值。

运行：`python3 tools/onchain_research/gen_g024at_quote_intake.py --input <raw> --out <output>`

JSON 使用 RFC 6901 Pointer，根为 `""`；CSV 使用 1 基数据行号（表头为第 1 行）及 header→原值映射。每条记录保留原 cell、路径与文件 SHA256，字段值可从原文件复算。

`dex`、`pool`、`onchain` 等仅是 source marker。实际报价需要 endpoint、request intent、方向、输入/输出数量和资产/币种证据；缺项时 `actual_dex_quote=UNKNOWN`。reference/CEX 明确标为 false。

跨链候选只供诊断；相同 symbol、地址文本或 token 名不能证明资产同一，`crosschain_identity` 与 `actual_quote_pair` 默认 UNKNOWN。价格单位、FX 和净收益可达性未证均保持 UNKNOWN；无报价 fill 不能计净利。

event、block、collector receive、HTTP request 时间独立保存。数字时间不猜单位，naive ISO 不按本地时区解释；仅带 UTC offset 的 ISO 可计算限定 delta。时间戳相等只记观测，不能证明 same snapshot；仅有 UTC offset 的 ISO 归一化后时差明确大于零，才记 temporal eligibility=false；数字单位未知则保持 UNKNOWN。

G026 原始 cell 抽样：`req_0031_200_bbb6a1098bb4.raw`，SHA256 `bbb6a1098bb4c9af303dad0802d06aa95b381876c26b772fa78ed348b21777d7`。Pointer `/coins/arbitrum:0xaf88d065e77c8cc2239327c5edb3a432268e5831` 的 price 原值为 `0.9997200228926814`、timestamp 原值 `1791582956`；`/coins/arbitrum:0xff970a61a04b1ca14834a43f5de4533ebddb5cc8` 的 price 为 `0.9997029528249101`、timestamp 为 `1791582783`。时间单位/语义、币种单位、HTTP request UTC 和 DEX quote 证据均 UNKNOWN。

输出 `quote_cells.json`、`quote_cells.csv`、`candidate_pairs.json` 与逐输入/输出 `sha256_manifest.json`。原 raw 只读；两个时间点不证明持续性，未有报价 fill 不计算净利。

父归档修订产物位于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024at/repair-offline/`；配对原路径与 SHA 保留，索引不构成原 G026 最终验收。
