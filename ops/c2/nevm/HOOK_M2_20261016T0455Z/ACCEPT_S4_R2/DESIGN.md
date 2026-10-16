# HOOK-M2④ 合约最小改动设计稿 (UNDEPLOYED_RESEARCH_ONLY)

## 1. 最小改动差异表与源码比对
- 基准合约: ArbExecutorV3.sol (SHA256: 1244a476794bc4023e38b4abc2f66e9ea0ad2d24fa0acf4243364b56c2d8114e)
- M1变体: ArbExecutorV3HookVariant.sol (L147注释掉准入检查，放行全部hook，仅作测量，非生产方案)
- 原型合约: ArbExecutorV3HookGatePrototype.sol (SHA256: 8d80b72eb08a7caeabfc947f698de69388ebd1207a39c98712741bf9077939e2)
- 改动范围: 严格局限在顶部警示、常量区定义、_validate中替换1处hook检查及新增2个私有pure/view门控辅助函数。
- 保护函数一致性: onMorphoFlashLoan(含借贷额校验/WETH拆解/ONLY_MORPHO/override)、_execute、_runLeg、withdraw等21个函数逐字SHA与基准100%一致。

## 2. 链上最小安全门与准入矩阵
- 零Hook兼容分支: key.hooks == address(0) 直接放行，保持既有原生V4无Hook套利通道完备。
- 未知Nonzero Hook: 默认 fail-closed，必须具备代码(hook.code.length > 0)且校验精确绑定的expectedHash，否则revert UNMODELED_HOOK。
- Top5候选状态 (S2/S3): 5个候选Hook均缺少动态fee/returnDelta/真实opcode trace闭环，当前全设为 DISABLED (返回 bytes32(0))，直接拒绝。
- C018历史地址: 当前无 S3 独立可追溯的 runtime codehash 证据，拒绝冒借其他Hook的hash，明确置为 disabled placeholder，一律拒绝。
- 防逃逸底线: 严禁仅凭低14位flag或无ReturnDelta自动准入；hash漂移、代码缺失、未建模Hook均强行revert。

## 3. 链上安全门与链下模型边界与局限
- 链上门控职责: 提供最紧凑的地址+Codehash身份绑定，防止未建模合约调用或字节码漂移。
- Codehash局限性: Codehash仅绑定运行时字节，无法证明代理实现槽不变、无法感知链下未建模的动态手续费、存储治理变更及访问控制黑名单。
- 链下必补依赖: 必须在链下完成逐Hook精确仿真引擎、动态fee捕获、ReturnDelta账本结算，不宣称仅靠链上Codehash即具备生产安全性。

## 4. 存储布局、ABI兼容性与零部署原则
- 存储布局: 保持原 slots 0..7 (11个变量) 完全不变，新增 helper 为纯计算/只读，零新增存储，与原合约100%布局兼容。
- ABI与权限: 零新增外部/公共接口，不增删任何 approval、提款、owner 变更或升级逻辑。
- 只读原则: 0 RPC / 0 部署 / 0 签名 / 0 密钥，严禁升级既有合约或申请主网部署。

## 5. 编译与验证实证
- 编译输入: solc_prototype_input.json (Solidity 0.8.26 / viaIR / cancun / 200 runs)。
- 实际编译状态: PARTIAL_ENV_BLOCKED (AMD环境缺solc命令，exit code 127实测留存，不伪造编译输出)。
- 离线验证: verify_protection_integrity_offline.py 实测 21/21 保护函数逐字一致，7类门控测试全部通过。
