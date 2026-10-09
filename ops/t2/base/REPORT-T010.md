[DONE] T-010 PT/RLP 两个代表仓的 Morpho liquidation 调用均返回 64 字节；RLP 变现路径仍未知。
PT：seized `8.2343584847 PT`、repaid `8.025886 USDC`；同量 USR 的单个 V3 fee 500 quote 为 `0.655145 USDC`，扣偿还前差额 `−7.370741 USDC`（非精确美元）。
RLP：seized `14,632.2231195 RLP`、repaid `18,046.668096 USDC`；解包与 Base 同链赎回路径未验证。
判断：PT 该代表规模直售为负；单 fee tier 报价不代表全部 PT 市场/报价档；RLP 净收益及两者日均净利均 unknown（不是0）。
限制：独立 latest eth_call，不代表清算与赎回/售出原子闭合；完整 L2+L1 gas 未知。

| 市场 / 代表仓 | 历史执行 | 合约返回 | 变现与费前差额 |
|---|---|---|---|
| PT-USR-25SEP2025 / USDC；`0x0bD4…4530` | 90天2笔、2个 API 执行地址；30天0；延迟 n=0 | seized `8,234,358,484,719,378,740` PT；repaid `8,025,886` USDC | SY 持有 `84,273.757690787959337265` USR；同量 USR→USDC V3 fee 500 报价 `655,145` USDC raw；扣偿还前 `−7,370,741` raw USDC。该单档报价不代表所有 PT 档位/市场。 |
| RLP / USDC；`0xecAD…8048f` | 90天1笔、1个 API 执行地址；30天0；延迟 n=0 | seized `14,632,223,119,521,781,043,027` RLP；repaid `18,046,668,096` USDC | RLP 即时 Base 解包/兑付路径 unknown；T008 已有直池 quoter revert 记录；净额 unknown。 |

方法：真实 Base Morpho `0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb`（见 `tools/t009_chain_checks.py:19`）。USDC stateDiff 复用已验证合成 EOA `0x…c0de` 的 slot9 balance 与 slot10 allowance 叶子，未覆盖真实仓位、oracle、市场或 token code；Circle 布局证据见 [storageSlots.behavior.ts](https://github.com/circlefin/stablecoin-evm/blob/master/test/helpers/storageSlots.behavior.ts)。返回顺序依据官方 [Morpho.sol](https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol) `liquidate`。RLP 借款人、params 和 position 均来自 T009 冻结 `chain_checks.json` / `chain_rlp_usdc_largest_collateral_{params,position}.json`；仓位 shares/collateral 与 chain_checks 一致。

复现命令：`python3 tools/t010_pt_rlp_sim.py` 输出 PT `liquidate_return_bytes=64 seized=8234358484719378740 repaid=8025886`；`python3 tools/t010_pt_exit_probe.py` 输出 SY balance `84273757690787959337265`、fee500/3000/10000 direct pools 均非零及实际规模 fee500 quote `655145`；`python3 tools/t010_rlp_liquidate.py` 输出 `RLP_return_bytes=64 seized_raw=14632223119521781043027 repaid_USDC_raw=18046668096`。

用量：首次错误目标调用起 shared RpcPool `96 physical begin / 150`；`base_public`32、`base_publicnode`37、`base_developer_access`23、`base_tenderly`4；success 90、error 6、Alchemy fallback 0。早期错误目标 `0x9d53…1010` 的16次 begin/raw保留但排除。现余54次；RLP 为唯一新增 state-override eth_call，request `c42ecdd5bcbd4e2fb295c728ba001669`，provider `base_public`，raw SHA-256 `700b1bb84891d3b893db2892e99816590785427feddef9eee6fe26f3ba789792`；完整请求及 raw/meta 在外置 `base-research-data/T-010/R019/`。
