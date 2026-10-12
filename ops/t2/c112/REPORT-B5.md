[DONE] B5 合约与发送端修复完成，等待 c2 mock+fork 复跑及一级抽审

## 修复

- 每跳 `RouteHop.minOut` 替代未使用的 `tickSpacingOrFee`；sender ABI 与签名 selector 同步更新，要求所有路由 hop 提供正数 `min_out`，并将按机会传入的链上 `minProfit` 纳入 calldata。
- 合约拒绝 `minProfit == 0`；发送端按配置的 `ETH/USD`、`ETH/loan token`、loan token decimals、gas limit、max fee、可选 L1 fee 与 revert probability 计算 loan token 基础单位门槛：`max(3 × 预期 gas 成本 × (1 + revert 概率), $5 等值)`。revert 概率缺省 0.5。
- 回调结束时校验抵押品余额不低于调用前余额，最多允许 1 个最小单位残留，并将残留写入 `Liquidated` 事件。
- 增加 `int256` 转换上界、token/pool code length 检查；Aero V2 输出量改为合约实际余额差。NatSpec 说明 owner 不可轮换，以及 owner 提供的路由池需由链下白名单约束。
- fork harness 与 B2 fork 测试的 ABI tuple 已更新。harness 为结构兼容仅给 `min_out=1`，c2 复跑时应使用真实机会报价确认交易；这不是生产报价值。

## 验证

- `tools/base_liq/sender`: `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v test_sender.py`：11/11 PASS；其中 minProfit 覆盖 gas 变化、风险概率、$5 等值下限以及 calldata 正数校验。机会发送 mock 测量 0.116 ms。
- `tools/base_liq`: `forge test --out /Volumes/My Passport/Local-Migrations/codex-t2/tmp/c112/foundry-out --cache-path /Volumes/My Passport/Local-Migrations/codex-t2/tmp/c112/foundry-cache -vv`：16 mock PASS，0 FAIL；3 个 fork 用例因未设置 `BASE_FORK_URL` 而跳过。
- `git diff --check` 通过；Python sender/fork harness/test AST 与语法检查通过。
- 真实 Slipstream 池的 callback 名称仍待 c2 的 fork 环境实测；当前未声称该链上验证已完成。c2 请复跑 mock+fork，并将 fork 结果交一级抽审。
- 未连接主网、未 SSH、未使用 key2 或真实私钥，未广播真实交易。
