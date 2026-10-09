# G-008 Robinhood Chain UniswapX 开放订单采集研究规范 (Phase 2)

## 1. 定位与边界 (Bounded Mechanics Only)
- **当前定位**：仅为 Robinhood Chain (chainId 4663) UniswapX Dutch_V3 公开 Orders API 的受控采集机制；无私钥、无交易、无长跑。
- **两组独立实测证据 (Probe Evidence)**：已由上级完成两组离线探测：探测 1 (`orderStatus=open`) 返空 `{"orders":[]}`；探测 2 (无状态过滤) 返 3 笔 filled 订单，且均满足 `fillBlock < decayStartBlock`（属独占期成交，排除在公开竞争分母外）。不假定 API 支持分页。
- **原始响应落盘与事件关联**：所有 HTTP 响应原文逐字节落盘至外部 `raw/` 目录，生成唯一时间戳、状态与哈希，并在 JSONL 事件中严格关联引用。杜绝仓内落盘。
- **速率与退避规范**：发现请求 `<= 1.0 rps`（不硬编码 open 状态），已知订单哈希轮询 `<= 2.0 rps`，总上限 `<= 4.0 rps` (burst=1.0)；遇 429 立即停轮询冷却。
- **有效覆盖率核算 (Valid Coverage)**：以真实连续 wall-clock 观察区间核算有效时长，引入可配置 `max_observation_gap_s`；单次成功为瞬时点 (0s)，超过最大间隔、429 冷却与错误显式切分并记入不可用区间；支持 UTC 截止时间 fail-closed 预检，正常截止仅计至最后一次成功观察点。
- **下游 Luna 模块与 RPC 池边界**：通过 typed Protocol (`LunaIntegrationHook`) 提供解耦接口，不捏造任何报价或虚假 PnL；使用共享 `RhRpcPool(pacing_db=..., opt_in_alchemy=False)` 仅通过标准 `request("eth_blockNumber")` 查询链头高度比对；绝不修改 RPC 池或配置。
- **运行就绪状态 (NOT READY)**：AMM 报价与链上对账由 Luna 模块与上级后续推进，当前 >=12h 长跑采集**未就绪 (NOT READY)**，严禁私自启动。

## 2. 官方来源链接与合约基准
- 官方部署：`https://developers.uniswap.org/docs/liquidity/uniswapx/deployments#robinhood-chain`
- 官方 Filler FAQ：`https://developers.uniswap.org/docs/liquidity/uniswapx/filling/faq`
- 官方 Dutch V3 指南：`https://developers.uniswap.org/docs/liquidity/uniswapx/filling/dutch-v3-chains/filling-on-dutch-v3-chains`
- `V3DutchOrderReactor`: `0x000000007A1C8e570011EeDF86A2A35593013cBA`
- `OrderQuoter` (仅用于订单验证/解析，非 AMM 报价): `0x00000000a3db63Df9078cBF3dF88B4CAdD5a7F58`
- `Permit2`: `0x000000000022D473030F116dDEE9F6B43aC78BA3`

## 3. 核心字段与状态更新规则
- **多输出腿无损隔离**：按输出腿独立保留 Token、数量与接收者，严禁跨币种混同求和。
- **动态字段全量刷新**：已知订单按哈希轮询更新时，全量刷新 status、input、outputs、cosigner、tx/fill 字段，严格保留首次发现时间戳与标识，并递增观察计数。
