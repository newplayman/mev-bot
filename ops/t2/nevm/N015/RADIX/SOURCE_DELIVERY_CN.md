# Radix Babylon (N015) 链上普查与直接套利核验交付报告

- **范围与冻结**：Radix Babylon 主网 1h 窗口 `2026-10-10T22:25:35.918Z` 至 `2026-10-10T23:25:39.909Z`（State Version `562278092`-`562288674`，跨度 10583 个版本）。
- **普查方法**：100% 全量普查（全网交易总量 $N=59$），无概率外推，判据状态 `NON_DEGENERATE`。
- **交易态势**：成功 28 笔 (47.46%)，失败 31 笔 (52.54%，均为 Worktop 级滑点/保护断言回滚)。
- **套利与 DEX 交换**：DEX Swap 交易 19 笔，$\ge 2$ 跳 11 笔，严格同 owner 同资产付出又回收且净正循环套利 8 笔；中间资产净留存均为 0（粉尘通过）。
- **代表性真实样本**：
  - 样本 1：State Version `562278394`，FOMO 付出 322.67 回收 338.93，毛利 +16.26 FOMO，费 1.44 XRD，SHA256: `9b68e94173db350a378904bfad34bdd048db46a509eddbfd5df07c05f251ec97`。
  - 样本 2：State Version `562278359`，XRD 付出 393.61 回收 399.61，毛利 +6.01 XRD，费 3.98 XRD，净利 +2.03 XRD，SHA256: `5cf338fb83c188cbf480030db4e4892f85bc40ac387bc951aec11f4215ee3045`。
  - 样本 3：State Version `562278242`，XRD 付出 158.31 回收 165.28，毛利 +6.97 XRD，费 0.81 XRD，净利 +6.16 XRD，SHA256: `b9fe2d1a13163ff0cbd1b782744e67c7f2b0e918415a68dcfdaa8aa4cd485fa0`。
- **角色与成本**：Top 1 Actor 占全网 27.12% (16/59)；全网总费 68.09 XRD（成功 32.80 XRD，失败 35.29 XRD）。
- **资产定价与建议**：CoinGecko 1 XRD = 0.00031504 USD（SHA256: `cfac61aebe3b835f0f917eb9a267b7c045f97b418621f0c852668a4afb0220b8`）；日化外推标记为 `UNKNOWN`（窗口非平稳，零网关费!=零运行成本）；建议档位 `STANDBY`。
- **自测试验证**：`tools/onchain_research/n015_radix_self_test.py` 运行全部 PASS（含污染粉尘与单跳反事实翻转断言）。
