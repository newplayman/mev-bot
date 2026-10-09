[DONE] R-002已核对：owner+executor白名单，executor无资金管理权限
- 2026-10-09 12:08Z读取INBOX R-002；现有冻结合约已采用该方案，无需改变通过C1的runtime。
- owner专属setExecutor/sweep/transferOwnership；liquidate受onlyExecutor限制，构造器初始executor数量1–3。
- 利润保留合约，由owner sweep转给当前owner；executor不能sweep、修改白名单或转移owner。无任意call/delegatecall入口。
- 父实际抽查：在wt-liq-l1-contract运行forge test --root liq-foundry --match-test 'testNonExecutorCannotLiquidate|testExecutorCannotSweepSetExecutorOrTransferOwnership|testOwnerSweepTransfersOnlyToCurrentOwner|testCallbackSplitsV4AndTaxedV2AndRepaysMorpho' -vv。
- 命令输出：4 passed; 0 failed; 0 skipped；未重新编译。覆盖未授权调用、executor管理权限拒绝、清算收益保留合约及owner专属提款。
- artifact SHA256 a33792c06602d0c53558125a107a5db9a41b0a1fe0f91c76af906dcfa085ddaa；runtime SHA256 3241ceb81bca02c006f73a94b5977600e69103bb8b08143d5654de2417bbbf8f，与C1冻结pins相符。
- C1已通过；C2六小时最早16:37:16Z且需≥3真实事件；C3离线已交、最终READY UTC UNKNOWN。最早用户部署条件估计16:50Z后，实际UNKNOWN；未真钱放行。
