[DONE] T-004-R015-PATH：WETH/WETH 清算存在无需借入 WETH 本金的机制候选；新回执验证了同资产先收抵押品、后还偿还额。
条件是 market 的 loanToken 与 collateralToken 相同，且扣除实际执行路径损失后可用抵押品足以偿还；差额不等于净利润。
区块 52356126 的交易确为 WETH/WETH，Morpho 先向 caller 转入 0.001903890577488954 WETH，随后收到 0.001490001321513096 WETH 偿还。
实际交易仍走了外部路由；前块 USDC 余额读取仅有带合成 head guard 的暂定结果，不能当作已证库存；receipt gas/L1 fee 非零。
本核验只用既有官方源码引用与本地 receipt/状态快照，没有网络请求；额外库存用途、recipient 归属、可复制性与净收益仍未知。

## 官方执行顺序与候选条件

仓库既有 T-004 官方源码核验记录引用 Morpho [官方 `Morpho.sol`](https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol)：`liquidate` 计算清算结果后把抵押品转给 caller，在非空 callback data 时调用可选 `onMorphoLiquidate`，再从 caller 拉取 loan token 的 `repaidAssets`。这条顺序让 callback 可使用刚收到的抵押品来准备偿还资产。

若 `loanToken == collateralToken`，资产单位相同，理论直接偿还条件是 `seizedAssets >= repaidAssets`。在不需要额外交换/费用且 caller 可同步完成转账的最简路径里，清算抵押品本身可提供偿还本金，因此不必预存或借入该 ERC-20 作为本金。实际执行仍需付出 native ETH gas（含 L1 data fee）；若清算回调、执行合约或转账路径有额外消耗，条件也必须相应收紧。这个判断是合约机制候选，不是任意 WETH/WETH market 都有可清算头寸、可被同一执行器取得或能产生稳定剩余的证明。

## 本地交易核对

交易 `0xcc5953dfdd0ba1e8f6bfa7fa5fd62cce7ff5f8ac5fb8309ac3a6eba2046b9bbe` 在 Base 区块 52356126 成功。已有 pre-block `idToMarketParams` 原始返回 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R015/new_liquidation/preblock_market_params.json` 解码显示 loanToken 与 collateralToken 都是 WETH `0x4200000000000000000000000000000000000006`；receipt 获取 request ID `ac6829a8e6524306b062baf454402bef`，交易详情 request ID `9602bcc77c3942838ab40ba8b2d82a15`。原始文件为 `.../T-004/R015/new_liquidation/receipt.json` 与 `transaction.json`。

| 回执日志序号 | WETH 流 | 数量（wei） | 观察 |
|---:|---|---:|---|
| 129 | Morpho `Liquidate` event | repaid 1,490,001,321,513,096；seized 1,903,890,577,488,954 | 二者均为 WETH 计价的 raw amount |
| 130 | Morpho → caller `0xaf1674…af182` | 1,903,890,577,488,954 | 与 event seizedAssets 完全相等，先收到清算抵押品 |
| 133 | caller → route 地址 `0xb4cb…00e5` | 1,903,890,577,488,954 | 实际交易没有走最简直接归还路径 |
| 135 | route → caller | 1,903,509,375,710,000 | 比转入少 381,201,778,954 wei WETH |
| 140 | caller → Morpho | 1,490,001,321,513,096 | 与 event repaidAssets 完全相等，偿还发生在抵押品到账之后 |
| 141 | caller → `0x79cc…dc72` | 413,508,054,196,904 | 去向与受益人身份未知，不把它计为 caller/发起者利润 |

单看 event，`seizedAssets - repaidAssets = 413,889,255,975,858 wei` 是路由成本前的同币毛差；实际 route 返回金额扣偿还后留下 413,508,054,196,904 wei，并有 381,201,778,954 wei WETH 净留在 route 地址（用途/归属未知）。receipt 只证明流量与回执顺序，不证明未知 recipient 归属或其他隐藏现金流，也不证明这项差额属于最终执行者。

此前块的 WETH caller balance 文件记录为 0（`pre_liquidator_WETH_balance_confirmed.json`）。同一 `prebalance_metadata.json` 另记名为 `helper_USDC` 的结果为 259,787,627,206 raw，即按 USDC 6 位小数换算约 259,787.627206 USDC；但该值来自有合成 head 路由状态的历史 guard 暂定读取，且记录没有 holder 地址字段，所以它不是已证明的该交易执行合约余额，更不能据此断言本笔使用或持有了这笔 USDC。这个观察只能说明“原实现零资产库存”没有被现有证据证实，不能反向当作确定的库存事实。receipt 的 `tx.from` 是 `0xac72c49f1e847decfe3715e5e11d062abb75bb7e`，`to` 是 caller 合约 `0xaf1674ef4bb68bc3b6c3f765d9b42bc9a04af182`；receipt 有非零 `gasUsed`、`effectiveGasPrice` 与 `l1Fee`，gas 仍需由交易发送方承担。receipt 中还出现 4.710580 USDC 的 route 周边转账，不能仅凭它判断既有 helper 库存是否被动用。

## 结论边界

这笔样本支持的窄结论是：同币 WETH/WETH 清算可以由新得 WETH 覆盖 Morpho 的 WETH 偿还额，无需以 WETH ERC-20 本金预垫；最低数学条件 `seizedAssets >= repaidAssets` 在该笔 event 上成立。它不证明最简路径实际运行过、不证明 0.000413889255975858 WETH 毛差可归执行者、不证明 0.000000381201778954 WETH route 留存可避免，也不覆盖 native gas、执行器部署/库存、市场健康跨线延迟、oracle 状态异常的复现概率或长期机会频率。实际净利润和日收益均 unknown。
