[DONE] S1-DEPLOY-RUN2：仅部署交易成功并核验；sender 未启动，prelaunch 为 PASS_WITH_SKIPS（历史模拟跳过）。

## 版本与准备

- 新机 `ip-172-31-17-139` 上用 bundle 检出 commit `f161a40a300f477952d069dc3e682cb7b780ce42`；远端 B5 ancestor 检查通过，`deploy_s1.py` SHA-256=`ec4be9eb67e42c69f2629da6d3f473946955e57e08fcf544bade97b9ecb199b5`。
- Mac Forge 1.7.1 / Solc 0.8.24 编译成功；pins 与 `P3_FORK_REHEARSAL_PASS.json` 一致：源码 `53123de8e511dd43a8e2feab66eb75e84876699738a415651c8f47f2ea02aaa4`，创建 `5a09e654ffa25f5210e229937831b44d0734d843e2832b487b488301546d4629`，运行时 `f27ad9ff1a5a546b954258434dd23aca48752744ed22665f852b12cc89cc0532`。
- 配置副本保持 `LIVE=false`、host=`ip-172-31-17-139`，设置 gas limit 4,000,000、priority fee 1,000,000 wei。部署器 signer 闸门派生地址与授权 owner 一致。广播前只读估算 gas 1,762,379，费用估算约 $0.0268；4,000,000 gas 的 max-fee exposure 约 $0.1117。

## 主网部署证据

- 部署交易：`0xbc26fa6d6d8337ca5ef5162220e5d02167ebcf681a25e4f2bca95d808bff7374`，区块 `52512453`，receipt status=1，nonce=0。
- 合约：`0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF`；`owner()`=`0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3`；`morpho()` 为 Morpho Blue；运行时代码 7,828 bytes，immutable 屏蔽后的 SHA-256 与 runtime pin 完全一致。
- receipt gasUsed=1,747,344，effectiveGasPrice=6,000,000 wei，费用 `10,484,064,000,000 wei`（按配置 ETH/USD 约 $0.0266）。合约 ETH 与白名单代币余额均为 0。
- 首次部署器进程在广播并收到 status=1 回执后，owner 回读报 mismatch 并退出 1；该错误输出中的 `broadcast:false` 与实际链上结果不符。未重发。随后只读查得 nonce 0 创建交易及回执，并确认 owner、Morpho、runtime hash 均正确。

## prelaunch_check

- 新机未安装 Forge；依照授权将 Mac 编译的 artifact 拷至 checkout。检查器原先无条件调用 Forge，且未屏蔽 Solidity immutable，导致不能使用预编译产物并产生字节码假失败。已将 `prelaunch_check.py` 改为 artifact 已存在时直接核验，并在比对两侧屏蔽 immutable slots；将此只读检查器副本用于新机复核。
- 新机指定 venv 执行结果：A bytecode PASS（source SHA 匹配，双方 7,775 bytes）；B owner PASS；C allowance/balance PASS（45 项 allowance 全零，ETH/代币余额全零）；D stop-file PASS（停止、不签名）。E 历史 stateOverride 模拟为 `SKIPPED_ENDPOINT`（RPC 返回 code 3 `execution reverted`）；整体 `PASS_WITH_SKIPS`，checker exit 2 / `overall_pass=false`，故不报告完整 prelaunch PASS。
- 未启动 sender，未发清算交易。除一次授权部署外，所有链上核查均为只读 RPC / eth_call。
