[DONE] N016 Aptos 离线经济核算（有限样本）

- RESULT：冻结 N015 Aptos cache 100 笔；版本窗内 sender 57 笔（51 成功/6 失败）。SHA256 `b84308d16b971b56be99282fadbc2d0eeea3f70170f91467adff94e5cd46c629`。指定 N016 raw cache 目录为空。
- Move adapter 解标准 FA/Coin 事件、metadata/TypeTag、write_set ObjectCore.owner；DEX 需两次成功事件和可连接首尾资产路径。观察 31 Swap 事件，2 笔 strict、1 actor；n=1 DEGENERATE 并排除总体判。
- 缺字段：119 FA event 行无同笔 ObjectCore.owner，未纳入 owner gross vectors；strict 2 是缓存内可证明下界，向量为部分账。
- 手续费按 gas_used×gas_unit_price：成功 3,848,880 octas，失败 1,619,280 octas。`fa:0xa` 采样 gross net +2,337,516 octas，减成功/失败 fee 5,468,160 后已知部分净额 -3,130,644 octas；因119条owner缺失仍为 partial。fee payer=单签 sender；APT fee 与 gross vector 同资产标识后只扣一次。
- USD 净额/设施成本/成本覆盖率 UNKNOWN；结论 LOW_COST_STANDBY，不外推全链或日收益。
- 证据：`RESULT.json`、`PROPOSED_ROW.json`、`TEST_RESULT.json`，交付说明 [N016_APTOS_CN.md](../../../../../docs/onchain-research/nevm/N016_APTOS_CN.md)。原始缓存只读。
- 实际命令输出：`python3 -B tools/onchain_research/n016_aptos_economic.py --selftest --audit-samples` → `txs=100 actor_rows=57; success=51 failed=6 strict=2 fees_success_octa=3848880 fees_failed_octa=1619280; actual_swap_events=31 tx_ge2_swap_events=2; raw-based checks 8/8 PASS`。独立直读 JSON 复算的3笔费用分别155820/197820/198030 octas，见 raw 审计输出和 RESULT rows。
- 来源 closure：`ops/t2/nevm/N016/HIGH_SOURCE_n016_economic.py` SHA256 `8470a21b6d60a3cf968258aefe6098852aaab481b632b01f5ac37b3901496587`，`imported_unchanged=true`。
- 实现交付 commit SHA：`3173ca13f726bb8357197fbed1fd4394a22de30d`；分支 `nevm/n016-aptos-economic`，未推送。报告元数据随后单独提交。
- `git status --short --branch` 在实现提交后输出：`## nevm/n016-aptos-economic`（干净）；报告元数据提交后再次核验并在最终 TUI 回报列出。工具运行 `git diff --check`，未新增网络或安装动作。
- 结论为负是可接受、甚至预期的结果，不要粉饰。
