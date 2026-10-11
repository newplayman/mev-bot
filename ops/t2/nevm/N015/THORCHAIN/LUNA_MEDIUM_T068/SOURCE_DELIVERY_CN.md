# N015-THORCHAIN 研究交付记录

## 1. 范围与数据源
- 冻结时间窗口：`2026-10-10T23:17:14.441982149Z` 至 `2026-10-11T00:17:17.15144928Z`（跨度 `3602.71s`）
- 区块高度范围：`28189706` .. `28190287`，总块数 `582`
- 窗口内全网总交易数：`N=3462`，本次抽样拉取 `n=1662` 笔（覆盖率 `48.0%`）
- 冻结缓存探测记录：12项，完整URL/method/status/latency/bytes/SHA/UTC见 RESULT.json source_probes；提供方官方身份未由本缓存独立证实
- 缓存唯一路径：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/THORCHAIN/20261011T001337Z`

## 2. 核心判据与退化审计
- 退化状态：`True`
- 退化原因：`DEGENERATE_CANDIDATE_SET: Zero strict cycle candidates observed in sample (candidates=0 in window sample n=1662 of N=3462)`
- 严格循环定义：同owner、同资产A gross付出又回收且净正、中间资产近0、>=2次真实DEX成交
- 内部机制排除：THORChain跨池swap底层经由RUNE中转（RUNE hop）为协议内撮合路径，非同owner套利，严格排除
- 跨链异步排除：原生外部链inbound/outbound涉及外部共识与TSS多签出站，属异步未闭合线索，严格排除

## 3. 会计核算与费用事实
- 网络费与失败费：UNKNOWN；coin_spent 中含收款人不明的普通转账，未据此记作手续费。原始 coin_spent/coin_received/transfer 逐事件保存在 RESULT.json
- USD定价折算：无法折算，原因是缺少链上受信任的无假定原子USD成交对账汇率，保留RUNE原生单位与raw-only会计；不猜测stablecoin=1 USD
- 执行成本与覆盖比：UNKNOWN；净利分子未证，不计算日化/覆盖比。覆盖率公式 n/N，抽样分页非全量

## 4. 样本实核（3笔真实链上交易）
1. 966179243EC702345964B1534421E5BB1D95860305BFC264F212363B61759275 height=28190260 raw=tx_search_page_35.json SHA256=91f3f7274ed92439006838a7c121efea84f7390a86c42fe83768161f6dd6652e verdict=UNKNOWN reason=missing linked owner/gross/fee/inventory/DEX evidence
2. D4F5051535A372D67F19921A921542FF30138F1723C47E85E3D77FAE6F59801C height=28189706 raw=tx_search_page_1.json SHA256=11382067d1372d178403c2dcdc4b1cb7cd8fc416bf5194f43457e6fe9b7a487e verdict=UNKNOWN reason=missing linked owner/gross/fee/inventory/DEX evidence
3. 04D7B1870A4BD625F0D1FF09E68C15ED5F901A02E3D3857900F8E7B0A33150D9 height=28189706 raw=tx_search_page_1.json SHA256=11382067d1372d178403c2dcdc4b1cb7cd8fc416bf5194f43457e6fe9b7a487e verdict=EXCLUDED reason=validator oracle action

## 5. 建议结论
- 严格闭环数：`UNKNOWN (not proven zero; zero candidate in sampled=1662/3462 (48.0%) sample)`
- 可达日净利：`UNKNOWN: 缺少正样本，无法折算，原因是缺少闭环候选交易与受信任的无假定原子USD成交汇率`
- 研究建议档位：`待命研究复核（proven_candidates=0, unknown_records=755）`

## 6. 判据公式与实跑证据
- 覆盖率 = 抽样交易 n / 窗口交易 N = 1662 / 3462 = 0.4801；覆盖不全，零候选不推导全网为零。
- 有效闭环需同 owner、同资产 gross A 回流、扣除已证费用后净正、中间库存近0、>=2真实DEX成交，且 action/outbound 哈希关联；不满足证据字段记 UNKNOWN。
- 限价样本 966179… raw SHA256=91f3f7274ed92439006838a7c121efea84f7390a86c42fe83768161f6dd6652e：coin_spent 2,000,000 rune 与 503,313,250,766 rune，分别转至不同 recipient；fee归属 UNKNOWN。细节见 RESULT.json sample_transfer_crosscheck。
- 公共探测 source URL/method/status/latency/bytes/SHA/UTC 在 RESULT.json source_probes；是否官方来源无法由冻结响应独立确认。缓存 15 MB，唯一路径见上。
- 命令实际输出：`python3 tools/onchain_research/n015_thorchain_test.py` → Ran 10 tests; OK；`python3 tools/onchain_research/n015_thorchain_analyzer.py` → 4项产物写出，文档 17 行；`python3 -m py_compile ...` → exit 0；`git diff --check` → exit 0。
- commitSHA 与 git status 记录于本线 REPORT-T001.md；source raw SHA 清单见 RESULT.json。
