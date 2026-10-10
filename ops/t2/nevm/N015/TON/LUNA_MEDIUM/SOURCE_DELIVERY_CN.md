# N015-TON 交付

- 分支：`nevm/n015-ton-luna`；基线 `c154c91b5fb0e14af41ff22d93c7c6114e7eb3e8`。仅提交本任务命名路径。
- 实现提交 SHA：`807aad189bf3461d9528ccd727a18eb75790a2dd`；该 SHA 已验证提交后工作树干净（仅本地提交，无推送）。
- 数据副本：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/TON/20261010T204320Z-high-luna/`，2.4 MB；旧 `20261010T204320Z-high` 未改动。无新网络请求。
- 改动：`tools/onchain_research/n015_ton_census.py` 按缓存重算并将严格数量/概率/外推保留 UNKNOWN；`n015_ton_verify.py` 实施可翻转判据、合成正反例与真实候选哈希/账户复核；简报、结果、拟议行按 UNKNOWN 修订。
- 运行命令：`python3 tools/onchain_research/n015_ton_census.py`
- 实际输出：`cached_blocks=14 cached_transactions=558 incomplete_blocks=0`; `strict_cycle_count=UNKNOWN; sampling_probability=UNKNOWN; extrapolation=UNKNOWN`; `fee_nanoton_sum=299463830; transaction_window_USD_net=UNKNOWN`。
- 运行命令：`python3 tools/onchain_research/n015_ton_verify.py`
- 实际输出：`synthetic criterion counterexamples: PASS positive=1 negative=4 unknown=0`; 真实候选 4/4 哈希、账户、缓存 SHA 断言通过；每条资产余额断言不可得，均 UNKNOWN。
- 采样限制：14 块是先前缓存中的锚定样本，不能证明由 seed=42 概率抽取；覆盖率/扩展因子不报数，原来 0 严格循环结论撤回。
- 会计限制：fee 合计仅缓存账面；成功/失败 signer 汇总、TON 窗口价格、tip、rent、资源抵扣、DEX 净额分布和我方执行净额不可得，均 UNKNOWN。跨账户异步交换不得计为单交易原子循环；严格可实现性 UNKNOWN。
- 实际原始字段复核断言：TON-CAND-01..04 的 tx 哈希和账户均匹配；block SHA 为 `42b3ed95b71e377869a6718b0a93a67690e24c81ee945c5b935457aa4f74a50f`（3 条）、`24b917930841995db4fb89716cfba9a76ca9bc9fa508fe9a679e8edb2afa5617`（1 条）。
- 文档 [N015_TON_CN.md](../../../../docs/onchain-research/nevm/N015_TON_CN.md) 目前不超过 40 行；定价/HTTP 耗时不作旧缓存之外的补写，缓存计时视为 UNKNOWN。
- 结果路径：`ops/t2/nevm/N015/TON/RESULT.json`、`PROPOSED_ROW.json`；终局分类待一级裁决。结论为负是可接受、甚至预期的结果，不粉饰未知证据。
