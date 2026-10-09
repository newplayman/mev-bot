# T4A 协议付费型/低资本链上任务目录（桌面调研）

日期 2026-10-09。方法：DefiLlama 免费 API + 少量网页检索。**深度有限**：多数“竞争证据”项为 UNKNOWN（未查区块浏览器/Dune），不得当作“无竞争”。
已证伪项（Base/OP 的 PoolTogether、Morpho 小额清算、Pendle PT、UniswapX）不再提。

## 一、数据来源（可复核）
- 协议/链 TVL：https://api.llama.fi/protocols 与 https://api.llama.fi/protocol/aave-v3 （2026-10-09 拉取，数字为 DefiLlama 当前值，含“borrowed/staking”口径混杂，仅作量级参考）
- Aave Monad 清算奖励：https://governance.aave.com/t/arfc-deploy-aave-protocol-on-monad/24943
- Beefy 调用费：https://docs.beefy.finance/developer-documentation/strategy-contract
- Curve PegKeeper：https://docs.curve.fi/crvUSD/pegkeepers/PegKeeperV1 、https://docs.curve.finance/crvUSD/pegkeepers/PegKeeperV2
- Inverse 清算补贴（以太坊，非长尾）：https://forum.inverse.finance/t/proposal-to-launch-liquidator-grant-program/465
- Monad 做市商借币（非 keeper 补贴）：https://www.altcoinbuzz.io/monad-reveals-market-makers-ahead-of-2-5b-launch

## 二、类别1：长尾链借贷清算（DefiLlama 链级 TVL，百万美元）
| 协议 / 链 | TVL | 机制/清算奖励 | 闪电贷 | 竞争证据 |
|---|---|---|---|---|
| Aave V3 / Plasma | 424.9 | Aave 标准清算 | Aave flashLoan 本身可用（UNKNOWN：该链是否启用，需读合约） | UNKNOWN |
| Aave V3 / Monad | 342.7 | 治理帖列出：多数资产 7.5%、wMON eMode 10%、USDe/sUSDe eMode 4% | 同上 | UNKNOWN |
| Euler V2 / Monad | 214.9 | EVault liquidate，折扣为动态（具体公式本次未核实） | EVault 有 flashLoan（见 wikidocs 摘要，次级来源） | UNKNOWN |
| Morpho Blue / Robinhood Chain 607.4、Arc 307.6、Monad 176.4、Pharos 67.8、Morph 64.6、Tempo 63.7、Flare 48.4、World Chain 38.8、Katana 30.4、Stable 28.6 | 见左 | Morpho 清算激励按 LLTV 固定公式；Base 上已证伪小额，长尾链未测 | Morpho 自带零费闪电贷 | UNKNOWN |
| HyperLend / Hyperliquid L1(HyperEVM) | 361.4 | Aave 系分叉 | UNKNOWN | UNKNOWN |
| Aave V3 / X Layer 110.0、Mantle 59.7、Gnosis(xDai) 55.5、Sonic 5.7、Linea 8.7、MegaETH 8.4 | 见左 | Aave 标准 | 同上 | UNKNOWN |
| Fluid / Plasma | 40.2 | Fluid 清算（文档 URL 404，机制未核实） | UNKNOWN | UNKNOWN |
| Tydro / Ink 133.0；Curvance / Monad 128.4；Kinetic、Mystic / Flare；Tectonic / Cronos 20.8；Sovryn Zero / RSK 20.5 | 见左 | 各自分叉，未核实 | UNKNOWN | UNKNOWN |
| Silo V2 | 6.1（链分布空） | 隔离市场 | UNKNOWN | UNKNOWN |
注：多数链为 2025-26 新链，DefiLlama 口径可能含激励存款，真实可清算借款量未知。

## 三、类别2：keeper 赏金
| 项 | 链 | 机制/规模 | 闪电贷 | 竞争 |
|---|---|---|---|---|
| Beefy harvest 调用费 | Monad(TVL 6.8M)、Fraxtal 5.4M、BSC 7.5M 等 | 任何人可调 harvest，调用者得总收益 0.05–0.5%（文档） | 不需要资金，gas 即可 | Beefy 有自营 Cowllector 机器人（beS 文档称至少每24h 自动 harvest，次级）；小池子单次收益多半<gas，UNKNOWN |
| crvUSD PegKeeper update() | 以太坊 | V1 调用者得利润 20%（文档，且有15分钟间隔）；V2 caller_share 可调，当前值 UNKNOWN | 否，gas 即可 | 以太坊，预期饱和，UNKNOWN |
| Liquity V2 清算/赎回 | 以太坊 | 清算：调用者得固定气体补偿+抵押品百分比（本次未取到数值）；赎回为套利 | 可 | UNKNOWN |
| Sky/Maker clip、Ajna、Reserve、Euler 拍卖 | 以太坊为主 | 荷兰拍卖，未核实具体参数；Ajna V2 DefiLlama TVL≈0；Reserve 35.9M(以太坊) | 部分 | UNKNOWN |
| Inverse 清算补贴（历史） | 以太坊 | 首次清算奖励最多 250 DOLA/500 DOLA（旧提案，现状 UNKNOWN） | — | — |

## 四、类别3：收益型代币 NAV vs DEX（仅 mint 方向可原子）
本次**未能**核实具体链/代币对的 NAV 与 DEX 价差；仅列待测候选：Plasma 上的稳定币收益 vault（sUSDe/USDe 在 Aave Monad eMode 出现，说明 Monad 有 USDe 系资产）、Monad/Plasma 上 ERC4626 vault。全部 UNKNOWN，需对每对用 `convertToAssets` vs 池价做只读采样。

## 五、类别4：付费项目
- 未发现任何针对“清算者/keeper/searcher”的 2026 基金会补贴或返利项目。Monad：仅有做市商借币（5家，非公开申请）与黑客松奖金（altcoinbuzz 及检索摘要）；Plasma：未见；MegaETH：Mega Mafia 加速器已于 2026-07 结束（https://www.theblock.co/post/408718/megaeth-sunsets-mega-mafia-accelerator-program-noting-most-successful-apps-left ）。
- 结论：该类为空白，应直接向协议/基金会私聊（需用户操作，不在本调研范围）。

## 六、Top 8 排序（均为待证伪假设，非结论）
1. **Morpho Blue / Robinhood Chain 与 Monad、Arc**（TVL 607/176/308M）——新链、协议自带免费闪电贷，bot 生态可能晚到；证伪：扫 Liquidate 事件，看清算与坏账区块差是否 >2 块。
2. **Aave V3 / Plasma**（425M，稳定币链）——大 TVL 但新链；证伪：浏览器看 LiquidationCall 的 tx 发送者是否仅 1-2 个地址。
3. **Euler V2 / Monad**（215M）——EVault 折扣动态，易有“折扣膨胀”窗口；证伪：对不健康账户在几个块内采样 liquidate 折扣与执行延迟。
4. **Aave V3 / Monad**（343M，奖励 7.5–10%）——奖励较高；证伪同 #2。
5. **HyperLend / HyperEVM**（361M）——HyperEVM 区块特殊，竞争格局不明；证伪：看清算 tx 延迟分布。
6. **Aave V3 / X Layer、Mantle、Gnosis**（110/60/56M）——中等 TVL、关注度低；证伪：近30天 LiquidationCall 数量，<5 次则不值得。
7. **Beefy harvest / Monad、Fraxtal、BSC 小池**——调用费 0.05–0.5%，无资本要求；证伪：对每个 vault 估算 harvestable×0.05% 是否 > gas（只读 `lastHarvest` + 待收奖励）。
8. **Morpho Blue / Pharos、Tempo、Stable、Katana、World Chain**——更小的长尾；证伪：同 #1，同时查预言机类型（可能硬编码价格→无清算）。

## 七、局限
- 无 Dune/浏览器核查，所有“竞争”均 UNKNOWN。
- TVL 为 DefiLlama 汇总，未区分激励/真实借款。
- 未验证各链闪电贷合约实际是否启用。
- 类别 3、4 基本无实证。
