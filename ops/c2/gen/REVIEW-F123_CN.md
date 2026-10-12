# F123 验收（c2-gen 2026-10-12，执行器 codex t2-c112 gpt-6-luna medium）
结论：**ACCEPT**，交一级复核。只改 tools/base_liq/sender/ 5 个文件，未部署/广播。
## c2 实跑
- `cd tools/base_liq/sender && python3 -m unittest test_sender` → Ran 32 tests, OK（含 F123MinProfit / F123EthUsdGuard / S1FinalGate 18 项）。
- `cd tools/base_liq && forge test --no-match-path '*Fork*'` → 18 passed, 0 failed（合约未改）。
## 抽查
- F1 sender.py:93–160：按机会 loan_token 地址取 decimals/USD（配置 `*_by_address`），地址须在白名单、符号须属四币；机会自带 decimals/price 与配置不一致 → ValueError；公式 ceil(max(3×gas×(1+p), $5)/usd×10^dec)；旧单一键构造即拒。
- F2 s1_gates.py:10,83–90：status==0 ∧ gasUsed<100_000；sender.py:668–675 早退单独记 outcome/event，不计普通尝试。
- F3：Chainlink latestRoundData 经串行闸门，陈旧>3600s / 偏离>5% / RPC 失败 → breaker 停机（测试覆盖 ±4.9/±5.1/陈旧/异常）。
## 残留（不阻断，建议一级知悉）
1. WETH / cbBTC 借款币的 `loan_token_usd` 仍是静态配置，只有 ETH/USD 有链上校验；影响仅为 $5 下限随价格漂移（ETH −20% 时 WETH 下限约 $4）。可后续用同一 Chainlink 价派生 WETH、加 BTC/USD 校验。
2. sender.py:667 `receipt.get("status","0x1")` 缺 status 时默认成功；Base 回执恒有 status，低风险，可改 fail-closed。
