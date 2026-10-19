# 一级验收：已部署 Base 清算合约的退出路由能力（2026-10-19）

**验收结论：PASS。顾问条件 (b) 满足——处理长尾抵押品无需重新部署。**

## 一级独立核验

源码 `tools/base_liq/contracts/MorphoLiquidator.sol`（ART 提交 `731d6705a`），我自行 grep 确认：
- 第 82–83 行：只有两个 immutable —— `owner` 与 `morpho`。
- 第 117 行：`constructor(address owner_, address morpho_)`，构造函数不固化任何池、代币或路由器。
- 第 19、26–27 行：`struct RouteHop` 与 `struct Route { RouteHop[] hops; }`，路由由调用参数传入。
- 第 128 行：`liquidate(MarketParams calldata mp, address borrower, uint256 seizedAssets, …, route)` —— 市场参数与路由都来自 calldata，可指定任意 `collateralToken` / `loanToken`。
- 第 131 行：`route.hops.length == 0 || route.hops.length > 3` —— 限制 1 至 3 跳。
- 第 124 行：`msg.sender != owner` —— 仅 owner 可发起。
- 第 80 行注释原文："Owner is immutable; the owner must supply only pools from its offchain route whitelist." 即**白名单在链下由调用方负责，链上没有池或代币白名单，也没有任何 setter**。
- 第 62–72 行：同时支持 V3 式池接口（`swap(recipient, zeroForOne, amountSpecified, …)`）与 V2 / Aerodrome 式池接口（`getAmountOut` + `swap(amount0Out, amount1Out, to, data)`）。

链上独立核验（Base 主网，公共 RPC，只读 3 次调用）：
- `0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF` 有 7,828 字节代码；
- `owner()` → `0xa66a5ff884cd651145dd0297cf61d77024c38fa3`；
- `morpho()` → `0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb`（Base 上的 Morpho Blue），与报告一致。

## 含义
如果退出流动性（`BASE_EXIT/`）与 30 天基率（`BASE_30D/`）也过关，处理 cbXRP / cbDOGE / cbADA 这些长尾抵押品**不需要新合约、不需要 owner 调用任何 setter**，用现有部署即可，白名单换成链下配置。这把 Base 线的上线时间线从"重新部署加审计"缩短到"改链下配置"。

## 遗留依赖
合约只覆盖 V3 式与 V2/Aerodrome 式两类池接口。若 cbXRP 等的实际流动性集中在其他类型的场所（例如 Curve 式或某种自定义 AMM），则该类场所不在覆盖范围内。这一点由 `BASE_EXIT/` 的池普查回答，在那之前标为待确认。
