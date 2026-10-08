# [DONE] T-006 BNKR / Aerodrome venue 只读核验

候选：历史 UniswapX BNKR 订单要求至少 309,556.903 BNKR，maker 输入 100 USDC；该历史订单已从最新 open feed 消失，当前终态 unknown。
Aerodrome Base volatile 池实测储备仅 117,019.671 BNKR / 37.270345 USDC，fee 0.30%；静态池单独无法满足最低输出。
用恒定乘积公式粗算 100 USDC 买入约得 85,178.009 BNKR，低于订单最低输出约 224,378.894 BNKR；这是状态估算，不是执行报价或利润证明。
结论只适用于单一 Aerodrome BNKR/USDC 池；其他 venue、填单库存、组合路线、gas/callback 与净利润均未知。
下一步：仅在出现仍 open 的 BNKR 或主流代币订单时再按其当前条款核对其他已批准 venue；不复用此历史单的可执行假设。

## 订单与方法

T003b 提供的原始订单行：`0xdffd6fffd2a5f60eb1a29e9eb491dc4c7f47b4eca830a5ec2f02a754bb57d03d`，maker input 为 100 USDC（100,000,000 raw），BNKR output start 为 311,112.464995555921228785，minimum 为 309,556.902670578141622641 BNKR，decayStartBlock 为 52347202。原始订单采样行在外置 `T-006/meta/orders.jsonl`，原始 feed 响应哈希以 T003b 记录为准。之后最新 feed `orders_count=0`；该单不是当前 open，是否已填单未知。

依据 Aerodrome 官方 [PoolFactory 合约](https://github.com/aerodrome-finance/contracts/blob/main/contracts/factories/PoolFactory.sol)，通过只读 `getPool(tokenA, tokenB, stable)` 查询池，并通过 factory `getFee(pool, stable)` 读取 fee。官方 [Pool 合约](https://github.com/aerodrome-finance/contracts/blob/main/contracts/Pool.sol)暴露 `token0/token1/reserve0/reserve1/stable` 状态。官方 contracts 仓库列出 Base PoolFactory 部署地址 `0x420DD381b31aEf6683db6B902084cB0FFECe40Da`。

所有链调用经统一 `RpcPool` 指向 `base_publicnode`，未调用 Quoter/router，也没有订单 API 新请求。外置原始 RPC 响应及 request metadata：`/Volumes/My Passport/Local-Migrations/base-research-data/T-006/venue-check/aerodrome_reads.json`。8 个成功 eth_call 的 request IDs：

- factory volatile `getPool`: `e32b730a03c34f63b963718fbfc0d8b4`
- pool `token0`: `1f687efc176f4916b40386bcfc476352`
- pool `token1`: `bbcfc6fac0bd41de8b1e2211baa2dd75`
- pool `reserve0`: `d88e61031ebd4707accd6c0809e1190d`
- pool `reserve1`: `a3ba4a59d37d401285bfcbb5c987b3d6`
- pool `stable`: `0bb6f25d12094217b4ae07309b948ed7`
- factory volatile `getFee`: `8320691ab2354b4eb783e89b8c9a85e1`
- factory stable `getPool`: `f128789ced334158915c9e4f3da54a5a`，返回零地址。

## 池状态与粗估

volatile pool 为 `0xbd583f38ea4a388e938e7cc5aa993cccb91a704e`；`token0` 是 BNKR `0x22aF33FE49fD1Fa80c7149773dDe5890D3c76F3b`，`token1` 是 USDC `0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913`。读得 reserve0=`117019.671327087943744201` BNKR，reserve1=`37.270345` USDC，`stable=false`，fee=`30` 即 0.30%。BNKR/USDC stable pool 返回零地址。

按读取储备与 30bp fee，用 volatile 恒定乘积公式粗算：`amountOut = reserveBNKR × (100 × 0.997) / (reserveUSDC + 100 × 0.997)`，约为 85,178.009 BNKR。相对最低 output 短缺约 224,378.894 BNKR。粗估没有考虑跨区块变化、精确合约取整或任何执行成本；因为当前订单已不 open，它只描述所读池状态对该历史条款的覆盖能力，不是当前交易机会或净收益结论。

真实探测通过 RpcPool 的 `eth_call`；每池 getter 按默认 0.5 RPS 调用。一次早期 probe 在本地 selector 处理处报错，之后只对同一目标完成上述读取；未改造工具、未调用 Alchemy、未触发 OP 请求。链上 getter 为若干顺序 `latest` 读取，非同一原子区块快照。
