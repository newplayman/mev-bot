[DONE] B6d fork 早退 gas 用例已加入

## 修改

- 仅修改 `tools/base_liq/test/MorphoLiquidatorFork.t.sol`，未改合约。
- 新增 `testForkIdx128B0Minus1HealthyRevertsUnder60kGas`，在 Base fork 区块 `50293052`（idx128 B0−1）加载相同市场、借款人和清算路由。
- 通过低级调用 `liquidate`，断言调用 revert 且返回 selector 为 `NotLiquidatable`。
- 调用前后读取 `gasleft()` 并发出 `EarlyRevertGasMeasured(gasUsed)` 事件，断言测得调用消耗严格小于 `60,000` gas。

## 核验

- 命令：`forge build --out /Volumes/My Passport/Local-Migrations/codex-t2/tmp/c112/foundry-out --cache-path /Volumes/My Passport/Local-Migrations/codex-t2/tmp/c112/foundry-cache`
- 结果：Solc 0.8.24 编译成功（`Compiler run successful!`）。出现 lint 警告，包括新增 selector 转换的 `unsafe-typecast` 提示；编译退出码为 0。
- 本次未运行 fork，也未连接 RPC。实际 fork gas 由 c2 复跑该用例时从 `EarlyRevertGasMeasured` 事件读取；验收由 `<60,000` 断言把关。

## 后续

- 已通知 c2-gen 复跑 fork 用例并回报实测 gas。
