[DONE] B8-3 route01 独立审核：保存的机械证据 ACCEPT；collector 复用性 REJECT；生产 SAFE/净日 UNKNOWN
审查对象：作者 commit `2b07d0364cd4b8c3f84187879222b4d6a0b7f578`；作者工作树分支正确且 `git status --porcelain` 为空。
Fixture `b8-selected4-r2.json` SHA `3a98dc85…16840965` 与 manifest 相同，route 为 `ROUTE-TRI-01-GME-V4DYN`；fixture 明示 state block 83350115、sample transaction block 83350118，前者是回放状态来源，不是本调用创造的块（fixture:1）。
独立 ABI 编码+Keccak 得 V4 key0 `6ba18d46…a5035d2`、key1 `bb15d6b6…f20ae11`，与源码常量及 fixture 相同；方向分别 WETH→USDG zeroForOne、USDG→GME oneForZero。第二池 hook 为 C018 `0x08e5…7a080`（B8Route01Executor.sol:32）。
990123 trace 实际调用该 C018 hook，返回动态费 500 pips；不是静态 fee fallback（repayment-trace/23_low_floor_repayment_trace.response.json:1）。
存档一致性：input 源码字节等于工作树源码，solc ABI 等于保存 ABI，所存 deployed runtime 5632 bytes 等于 runtime.hex；本单遵守禁编译要求，未独立重跑 solc，source→runtime 独立再现 UNKNOWN（solc-input.json:1；solc-output.json:1；runtime.hex:1）。990123 override 仅 dummy `b8e30101` code 且字节同 runtime，无其他 override；历史 dummy code/WETH余额及 slot0–2 分别为空/零（23_low_floor_repayment_trace.request.json:1；05_dummy_code.response.json:1；06_dummy_weth_balance.response.json:1；branch-probes/16_dummy_storage_slot_0.response.json:1）。
区块请求 `0x4f7d263`=83350115，目标块响应 hash `0x767c524e…a3728deb`；fixture 将交易块标为 83350118，来源与因果关系未混写（04_target_block.response.json:1；fixture:1）。
原件复核：请求 ID 990101–990123 连续共 23；响应合计 72,232 bytes、起点最小间隔 1.05s、HTTP 200；每个响应 SHA 与 source-manifest 匹配（requests.ndjson:1；requests-extra.ndjson:1；source-manifest.sha256:1）。
错误 calldata 原件 990107 及其 panic 响应仍保留；修正调用另存为 990121–990123，没有覆盖原件（07_route01_eth_call.request.json:1；07_route01_eth_call.response.json:1）。
成功路径 990123：Morpho 借 10,493,884,169,504,808 WETH wei → 两次 V4 unlock/swap/settle/take → C018 → 固定 V3 authenticated callback → approve → Morpho transferFrom 全额 10,493,884,169,504,808；无失败子调用。
V3 输出 10,507,623,279,951,265，回款后毛余 13,739,110,446,457 wei；minProfit=3、gas 输入=1 只是演练哨兵，不代表成本或净利（fixture:1；23_low_floor_repayment_trace.response.json:1）。
高 minProfit 调用 990122 完成三腿后因 `ProfitFloor()` 回滚；六项前置拒绝响应 selector 与编译 ABI/源码一致：BadAmount `749b5939`、GasUnknown `8cc62849`、ProfitFloor `f0a41e3e`、BadV3Callback `3d78a000`、BadMorpho `3773326e`、BadUnlock `78345138`，均无参数尾随字节（branch-probes/10_zero_amount.response.json:1 至 15_forged_v4_unlock.response.json:1；B8Route01Executor.sol:44）。
代码审查：固定协议地址与 callback 状态检查存在，V3 callback 限定池、付款额和单次调用（B8Route01Executor.sol:64；B8Route01Executor.sol:75；B8Route01Executor.sol:102）。`assets==0` 被拒，Solidity checked arithmetic 及 V4 delta 校验会回滚；但没有显式 `assets` 上限，通用重入防护也未建立（B8Route01Executor.sol:52；B8Route01Executor.sol:88；B8Route01Executor.sol:93）。
allowance 仅 approve 精确 assets，成功 trace 证实 Morpho 全额 pull；未做独立 allowance 残留/重入反例。`rhGasCostWethWei` 由任意 caller 提供，只拒绝 0 且按其值计算三倍门槛，可伪报 1 wei；故费用闸门 fail-closed=REJECT（B8Route01Executor.sol:50；B8Route01Executor.sol:54；B8Route01Executor.sol:55）。
不足额还款负例未构造：`out < assets + minProfit` 的回滚仅有代码路径依据，实证状态 UNKNOWN（B8Route01Executor.sol:71）。
collector 可复用性 REJECT：六个采集脚本写固定当前目录且直接 write_bytes/write_text 覆盖同名原件；响应解析未强制核对 id/result，未程序累计 24-request 上限。当前冻结证据完整不改变脚本复跑会覆写/误收响应的风险（`ops/c2/liq/tools/b8_route01_*_r1.py`；b8_route01_rpc_r1.py:73；b8_route01_corrected_exec_r1.py:11）。
裁定：本次保存的历史只读机械执行证据 ACCEPT；collector 复用性 REJECT；生产 SAFE、RH L1-inclusive gas 与净日额闸均 UNKNOWN。没有不足额还款反例，不建议部署或据此放行真钱。
