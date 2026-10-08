[DONE] T-006 独占字段核验：Dutch V3 的 `exclusivityOverrideBps` 确实编码在 `encodedOrder` ABI 中；本订单解码值为 25 bps。
API 的 `cosignerData` JSON 未暴露该字段，但 `encodedOrder` 离线 ABI 解码包含它；这与独占开始前由非 exclusive filler 填单相容。
官方 Dutch V3 执行逻辑在独占期对非独占 filler 增加订单输出量 25 bps，输出取整向上；无法仅凭本次字段核验断言实际支付量或净收益。
下一步由已有成交证据核对 filler、fill block 与实际输出；本任务未访问链或 API。

## 检查范围与证据

对象为外置 T-006 原始响应 `db42df7627da474cfc0acc489eae7b6ec292a14372274d9f945c6a899b006da9.json`，订单 hash `0x91d8d91284a2e204e95eeed0f60f508879e694016c5745d7730d94f9b5afdbfb`。这是一份本地已有的订单样本；本任务未发链上请求、API 请求或交易。

官方 [UniswapX `V3DutchOrderLib.sol`](https://github.com/Uniswap/UniswapX/blob/main/src/lib/V3DutchOrderLib.sol) 将 `CosignerData` ABI 按以下字段定义：`decayStartBlock, exclusiveFiller, exclusivityOverrideBps, inputAmount, outputAmounts`。同一官方库的 `V3DutchOrder` 把它作为订单结构的一部分。官方 [V3DutchOrderReactor.sol](https://github.com/Uniswap/UniswapX/blob/main/src/reactors/V3DutchOrderReactor.sol) 在解析订单后调用 `handleExclusiveOverrideBlock`，传入该字段值。官方 [ExclusivityLib.sol](https://github.com/Uniswap/UniswapX/blob/main/src/lib/ExclusivityLib.sol) 明确：当填单者不具备独占权且 override 非零时，按 `(10000 + exclusivityOverrideBps) / 10000` 向上缩放各输出；为零时则抛 `NoExclusiveOverride`。官方 [Dutch V3 填单指南](https://developers.uniswap.org/docs/liquidity/uniswapx/filling/dutch-v3-chains/filling-on-dutch-v3-chains)也说明，软独占允许非独占 filler 在独占期内通过额外交付输出 token 来成交。

离线使用已安装的 `eth_abi 6.0.0b1`，依据上述 Solidity struct field order 对 `encodedOrder` 解码。关键输出：

- `cosignerData = (52348462, 0x28aCF04FB5bcc5704AA4e2D8533a467a1A54461a, 25, 0, (2468171195283112681527,))`
- `decayStartBlock = 52348462`
- `exclusiveFiller = 0x28aCF04FB5bcc5704AA4e2D8533a467a1A54461a`
- `exclusivityOverrideBps = 25`，即 0.25%
- `inputAmount = 0`；该字段表示使用基础输入金额，不影响软独占判定。

## 对观察到的早期成交的解释

给定的成交记录称填单发生在 `decayStartBlock` 前 2 个区块，且 `Fill.filler` 与 `exclusiveFiller` 不同。若该 fill 使用此 `encodedOrder`，协议允许这种情况：Dutch V3 reactor 会检查独占窗口，随后通过 ExclusivityLib 将订单的每个输出金额向上乘以 `1.0025`。所以独占并非绝对禁止其他地址填单；它附带了非独占覆盖溢价。

API 展示对象的 `cosignerData` 只有 `decayStartBlock`、`exclusiveFiller`、`inputOverride`、`outputOverrides`，没有 `exclusivityOverrideBps`。但该字段在真实订单 ABI 中存在且离线解码为 25。这里是公开 JSON 投影缺字段，而不是 serialized order ABI 缺字段。

本核验没有使用 fill receipt 来反算成交输出，也没有将 25 bps 当成 filler 的真实毛利或净收益。填单者可能另外承担成交路径成本；这些不是本报告的检查范围。若需要最终判断，应从原有 receipt/Fill 与 transfer 证据核对实际的每个输出是否达到软覆盖后的数量，并另算费用，不需要再次获取报价或尝试填单。
