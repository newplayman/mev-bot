[BLOCKED] B2 三个 fork 用例已编写并编译；当前沙箱无法运行 fork，需 c2 本机执行。

- 用例：`test/MorphoLiquidatorFork.t.sol` 读取 `BASE_FORK_URL`（不打印 URL），并按规格 fork 到 idx128 block 50293053、idx824 block 51357174、idx94 block 50191666。
- idx128：从 Morpho `idToMarketParams` 读取市场参数，按指定两池构建方向路由，清算后断言 USDC 利润在 6.4k ±30%。
- idx824：指定市场/借款人/抵押数量和路由，用高 `minProfit` 验证亏损保护 revert。
- idx94：按 cbBTC/WETH 代币从 Base UniV3 工厂费率档查询池，选最高 `liquidity()` 池，再验证清算有 loan-token 收益。
- 本轮遵照指令只编译并跑 mock，没有尝试 fork。环境检查结果：`BASE_FORK_URL is absent`；`127.0.0.1:18545 unavailable`。三个 fork 测试因此 skip，等待 c2 在本机运行。
- 验收命令：`cd tools/base_liq && forge test --out '/Volumes/My Passport/Local-Migrations/codex-t2/tmp/c112/foundry-out' --cache-path '/Volumes/My Passport/Local-Migrations/codex-t2/tmp/c112/foundry-cache' -vv`。Solc 0.8.24 编译成功；10 mock tests PASS，3 fork tests SKIP，0 failures。
- 回测差异 / fork 利润：UNKNOWN，尚未执行 fork。
- SHA256：B2 测试 `9be4a9dc1c344fb4ed7cf1f258bdb38c26313bd2145e85f2e0e8cde1095120a7`；合约 `88e02e9b64cdf50433b8b96defff0d29692509b11ca508e8528ac97732dd12b2`。
