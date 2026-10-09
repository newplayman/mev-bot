[DONE] T-010 PT 代表仓验证完成；RLP 同链路线仍证据不足。
结果：Morpho 合约模拟 seized `8.2343584847 PT`、repaid `8.025886 USDC`；同量 PT→SY→USR 后 V3 报价 `0.655145 USDC`，gas 前已亏 `7.370741 USDC`。
虚拟清算者地址 baseline `balanceOf=0`、`allowance=0`、无 code；slot 9/10 两个 stateDiff marker 分别回读 `1e18`，随后真实 Morpho liquidate 返回64字节。
判断：PT 路线可模拟且直售为负；RLP-USDC 8仓/90天1笔/1执行地址，但即时 Base 解包入口未知，不判可达盈利。
限制：跨 eth_call 报价，不代表完整原子 redeem/卖出；L2+L1 gas 未知，不估日收入。

| 市场 / 仓位 | 历史执行 | Liquidate 返回 | 可达卖出 / 费前差额 |
|---|---|---|---|
| PT-USR-25SEP2025 / USDC；代表仓 `0x0bD4…4530` | 90天2笔、2个 API 执行地址；30天0；延迟 n=0 | seized `8,234,358,484,719,378,740` PT；repaid `8,025,886` USDC | SY 当前持有 `84,273.757690787959337265` USR；同量 USR→USDC V3 fee 500报价 `655,145` USDC raw；减偿还额为 `−7,370,741` raw USDC（−$7.370741），未扣 gas |
| RLP / USDC；T009快照8仓 | 90天1笔、1个 API 执行地址；30天0；延迟 n=0 | 未模拟 | 已知 V3 池此前 quoter revert；官方 Base 同链解包入口未知，费后额 unknown |

方法：真实 Morpho 地址 `0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb` 已由 `tools/t009_chain_checks.py:19` 指定；实际 eth_getCode 非空，PT `market(bytes32)` 返回非零状态。USDC state 布局采用 Circle 官方 [storageSlots.behavior.ts](https://github.com/circlefin/stablecoin-evm/blob/master/test/helpers/storageSlots.behavior.ts)：slot 9 `balanceAndBlacklistStates`，slot 10 `allowed[owner][spender]`。余额和授权只 override 合成 EOA `0x…c0de` 的 mapping 叶子，真实仓位/预言机/市场及 token code 未覆盖。returned tuple 按官方 [Morpho.sol](https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol) `liquidate` 返回顺序解码。

命令与原始输出：`python3 tools/t010_pt_rlp_sim.py` → `override_controls=PASS baseline_balance=0 baseline_allowance=0 balance_marker=1000000000000000000 allowance_marker=1000000000000000000`；`liquidate_return_bytes=64 seized=8234358484719378740 repaid=8025886`。`python3 tools/t010_pt_exit_probe.py` → `sy_actual_usr_balance_raw=84273757690787959337265`；V3 fee 500/3000/10000 pools 全存在；fee 500 的 actual/half/tenth size quote 为 `655145 / 329826 / 66330` USDC raw。报价与清算为不同 latest 调用，不声称一笔内完成完整 Pendle 路径。

用量：自 T010 首个错误调用起 shared RpcPool 记录 `92 physical begin / 150`，provider `base_public`28、`base_publicnode`37、`base_developer_access`23、`base_tenderly`4；success 86、error 6、Alchemy fallback 0。最初错目标 `0x9d53…1010` 的16次 begin/raw全部保留但排除；真实目标下最初欠余额重试的4个 public eth_call 均 `rpc_error_code_3`，之后把经过 balanceOf/allowance 唯一 marker 验证的模拟额度升至 `1e18`，清算成功。失败响应体未由 RpcPool 暴露，ledger 留物理 IDs；全部成功响应逐个有 raw/meta。

关键 request IDs：Morpho code `ad255d1357084f7ea70d35affd7d29ca`、USDC code `2c55c880cf3c4b46b481def513902a20`、PT market `44d6908a0d3a437a8e09a3084112d56f`、override balance/allowance `a32fb959ad6b492a8c276b2433acd7b2` / `2d2287d849e64fdd9c97a2a5ed051b87`、liquidate `122ab0a1a0b04087ad933b1f2ad61d10`、SY backing `f04a2bb30856483e9040f7a9566fdb51`、actual quote `44af28bcf30249ac8c2420b383a5abda`。成功 raw/meta 在外置 `base-research-data/T-010/R019/`。

Raw SHA-256：liquidate `7d9172b05b87f54823067a3953b58c16570900d1af3fd31e4685967b93732c77`；verified balance control `83044938edbdd4ba69d90d09e604abd669916d0ba592e680cdae4f47b2e6ba94`；verified allowance control `11a7dde7646b5048d0c2d7229e8d42022b3c191b65cfa99154ac83dce5a9581e`；SY backing `4b52d1ff1c251215af03ce206316c4b8c4f3cef5693cd9059df708bd877b6b07`；actual quote `339954a5dbf4e459e043ac6b2447982696af17c99a9820ba1a2e691304ceeab0`。
