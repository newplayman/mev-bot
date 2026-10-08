# [DONE] T-006 两笔 UniswapX 终态查询结果

已通过 RpcPool 公开 `api.uniswap.org/v2/orders` fixed terminal 查询完成 2/2 请求；两个响应均与指定 orderHash、`orderStatus=filled`、`chainId=8453` 精确匹配。
BNKR 单：tx `0xfc568125686301dc79b66857fe37b0bc8503527cec6f1b71d63b7e3da91ee5de`，fillBlock 52347201，API fillTimestamp 为 2026-10-08 18:22:29 UTC。
WETH→EURC 单：tx `0x9f32f2caad163fbf23c87844e2bcb80268f8bc69257852dd0abb46fa8c35a129`，fillBlock 52347268，API fillTimestamp 为 2026-10-08 18:24:43 UTC。
settled amounts 与原始响应/request IDs/请求 UTC 时间已保存在外置 `T-006/terminal-lookups/`；API 记录尚待 T003b 以 Base receipt/log 复核执行者和链上时点。

## 查询记录

固定单 hash GET，过滤条件 `orderStatus=filled&chainId=8453&limit=1`，每 hash 恰好一次，无 retry。终态请求走独立 provider alias `uniswapx_base_terminal`，0.1 RPS，使用统一 RpcPool ledger 与固定 User-Agent；没有访问 Trading API，也未发交易、报价或链查询。本次两个请求属于独立终态诊断预算，不计入 800 条 open-feed polling 上限。

### BNKR / USDC

- orderHash：`0xdffd6fffd2a5f60eb1a29e9eb491dc4c7f47b4eca830a5ec2f02a754bb57d03d`
- RpcPool request / attempt：`dea851218aad4d51a7b47c60fe56c0b8` / `ea0e0ced71b14dadb608ea0e90854202`
- API 状态：`filled`，chainId `8453`
- txHash：`0xfc568125686301dc79b66857fe37b0bc8503527cec6f1b71d63b7e3da91ee5de`
- fillBlock：`52347201`
- fillTimestamp：`1791483749` = `2026-10-08T18:22:29Z`
- settledAmounts：USDC input `100000000` raw → BNKR output `311442434153245536926700` raw
- 完整响应与请求/响应 UTC 时间：`/Volumes/My Passport/Local-Migrations/base-research-data/T-006/terminal-lookups/bnkr_terminal.json`

### WETH / EURC

- orderHash：`0x0e982064830b26ba5dc7424216fe0c69ed8c6b7ef40efb9260d8ff15c649d8b8`
- RpcPool request / attempt：`ddf3171c668146cb98c2661371f58d7b` / `92e8811612e54c43b36f50bf4204ce40`
- API 状态：`filled`，chainId `8453`
- txHash：`0x9f32f2caad163fbf23c87844e2bcb80268f8bc69257852dd0abb46fa8c35a129`
- fillBlock：`52347268`
- fillTimestamp：`1791483883` = `2026-10-08T18:24:43Z`
- settledAmounts：WETH input `2314164893271264441` raw → EURC output `5032434753` raw
- 完整响应与请求/响应 UTC 时间：`/Volumes/My Passport/Local-Migrations/base-research-data/T-006/terminal-lookups/weth_eurc_terminal.json`

## 限制与后续

这些字段证明 UniswapX 服务返回了 exact-hash 的 filled 记录，但服务状态可能滞后链上。T003b 已收到两笔 txHash、block 和 request IDs，将分别通过 Base receipt/log 只读复核交易成交者、事件时间与 settled amount；在链上交叉核实前，执行者和最终链上时点仍标 unknown。本轮没有额外查询。
