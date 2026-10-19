# 一级验收：粉尘导致的永久拒绝（DoS）修复（2026-10-19）

**验收结论：PASS。原有保护一条未放宽，新增闸门齐备，死锁已被实测解开。**

## 改动核验（一级逐项核）
- 新增 `sweep(address token)`，四道闸：
  1. `session != Session.Idle` → 拒绝（清算执行过程中不可调用）；
  2. `msg.sender != owner` → 拒绝；
  3. `block.chainid != CHAIN_ID` → 拒绝；
  4. token 不在 USDG / WWSNET / WSNET / NET 四者之内 → 拒绝。
- **资金只能转给 immutable 的 `owner`，收款地址不是参数**，不存在任意接收人风险。
- 原件未被修改，新版为独立文件 `RhMorphoWwsNetExecutorSweep.sol`。
- **保护未放宽的证明**：对比原版与新版的 revert 类型计数，差异恰好是 `InvalidParameters`、`InvalidSession`、`Unauthorized`、`WrongChain` 各 +1，即 sweep 自己的四道闸；其余 revert 类型数量完全一致，`execute()` 的零余额基线（`_requireZero` 四资产，调用前与调用后各一次）、会话回调校验、精确偿债、最低利润校验、固定 owner 到账核对均保留原样。

## 测试
- 离线/合成：**24 项通过、0 失败、0 跳过**。其中原有保护的测试一项未少（预存余额拒绝、伪造回调、重复回调、支付失败回滚、利润门槛回滚、转账税回滚、未偿债回滚、非 owner、错链）。
- 新增 sweep 测试 7 项全过：非 owner 拒绝、AwaitingCallback 期间拒绝、CallbackRunning 期间拒绝、错链拒绝、非预期代币拒绝、逐资产清扫并发事件、以及关键的 **`test_sweep_resolvesDustDosAndEnablesSubsequentExecution`**——证明粉尘先导致 `execute` 被拒、清扫后可正常执行，**死锁确实被解开**。
- 真实状态 fork：独立进程运行通过（含历史参考清算复现与时序诊断），退出码 0。

## 仍未做（按设计）
- **未部署**。本任务全程离线，零签名、零广播。部署需用户决定并提供 owner 收款钱包地址。
- 部署后需重新核 runtime codehash，并把新 codehash 钉进任何引用该合约身份的配置。
