[DONE] T001 合约资金路径只读审查
冻结版本：`8a43199b5ad0bc5ce9d999bad205b752d08d93a1`（父 `7c3b3c50495f326f6ff0a6ffa51473c91f94fb67`）；工作树 clean。审查快照 2026-10-09 08:56 UTC。
文件 SHA256：`contracts/LiqWsNet.sol` 5fa0cb1d796eccbbe37e80e09f51d86915f09d0a42c78100e538babb513dcbad；`contracts/liq-test/LiqWsNet.t.sol` 8deac5091ac210be933ce3a00c736c1580018b3e6660a7b85feea8367be1d6b5。
结论：冻结 SHA `8a43199b5ad0bc5ce9d999bad205b752d08d93a1` 的静态源码与所抽 mock 测试，代码审查通过此范围；未发现无权限提款或外部任意 calldata 驱动的调用。残余为 P2/P3 防御与释放证据项，均非 C1。链上部署地址/代币行为及原子资金路由仍未由 trace/fork 证明，mock 通过不等同资金路径验收。

- Morpho 健康度在 `contracts/LiqWsNet.sol:294-309` 用 elapsed Taylor 利息，只增 borrow assets；shares 转 assets 使用 `VIRTUAL_ASSETS=1`、`VIRTUAL_SHARES=1e6` 和向上取整，符合 Morpho Blue 计算口径。参数限于固定市场并核对 id（`:485-490`）。
- Executor 才能调用清算；owner 单独管理 executor/转权/扫余额（`:156-201,206,478-483`）。`liquidate` 有 nonReentrant；Morpho callback 核 msg.sender、active 位和数据哈希；V4 callback 也核固定 PoolManager、active 位、哈希和固定 key（`:166-171,248-264,359-361,397-400`）。失败在 Morpho 子调用内回滚并 catch，后续候选可继续。
- USDG 下限按调用前余额 + `repaidAssets` + `minProfitUSDG` 校验，再精确批准 Morpho（`:241-247,388-391`）；可保留的旧 USDG 不会被交易消费，残留资产可由 owner `sweep` 到当前 owner。该保证假设 USDG 的 `transferFrom` 遵循标准扣款语义；未验证其链上税费行为。
- V2 输入以 Pair 余额变化计算，能适配转入 Pair 时扣税；再按 0.3% fee 计算输出（`:437-451`）。V4 使用固定 62% 输入，其余含未消费部分走 V2（`:383-386`）；检查 delta 正负、settle 实付数并取得 USDG（`:404-424`）。V4 未显式要求 `amountToPay <= amountIn`；标准 exact-input PoolManager 应保证，建议加断言并用实际部署实现 replay 核验。
- [P3/低] SNET 批准 STAKING 后未清零（`:378-380`）。当前 `MockStaking.unstake` 只铸 NET、不消费 SNET（测试 `:67-72`），因此这套 mock 路径会留下 allowance；实际 spender 固定，但建议 unstake 后清零并加 allowance 断言，避免固定 spender 留有余额提取权。
- 源码没有 `delegatecall`；低级调用仅固定 WSNET 的 unwrap selector（`:371`）和内部 ERC20 approve/transfer selector（`:468-475`）；扫任意 token 是 owner-only 且 nonReentrant。未发现任意目标+任意 calldata 的外部调用入口。
- 抽测命令 `forge test --root liq-foundry --match-test 'testMorphoVirtualSharesAndRoundUpSetHealthBoundary|testCallbackSplitsV4AndTaxedV2AndRepaysMorpho'`：2 passed、0 failed，编译跳过。冻结前完整 stdout `.../tmp/l1-contract-T001/final-forge-test-v2.stdout` 显示 12 passed、0 failed，SHA256 47455b5fde344dfccccb0f40fa18e65f58407e1c2e2d275736e19289f6c8b045。
- 测试以 etch mocks 替换 Morpho、V4、V2、token、staking；不能证明真实 ABI、价格/流动性、V4 key/delta、NET/USDG tax、同交易 unstake。未做 RPC/SSH/fork 或广播。

- 本审查完成后观察到工作树新增未提交一行防护 `contracts/LiqWsNet.sol:420`（`amountToPay > amountIn`）；其 SHA 为 8e940bd5677afd4a4858c61be373c92e6aec936a238dbb92b0db306aff37532c，不属于冻结 SHA 8a43199b 的审查范围，未对该 diff 运行测试。
