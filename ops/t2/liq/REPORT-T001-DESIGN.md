[DONE] L1 权限歧义已由INBOX R-002裁决：owner+executor白名单，无forwarder。

- L1 SPEC A3要求仅owner可调用，B3又要求多个EOA轮换避免nonce串行。
- 当前合约immutable owner，发送器每slot随机signer；不同EOA无法全部满足同一个onlyOwner。
- 暂行：单owner、nonce_accounts=1；零发送临时signer与模拟runtime owner一致；不增加实盘权限、不动钱包。
- R-002：owner可setExecutor/sweep/转移owner，executor仅liquidate/早退，不能提资金或修改持久参数；利润仅owner；不允许任意call/delegatecall。
- 已通知合约/timer三级实施白名单；须新增非executor、executor禁止sweep/setExecutor/transferOwner及利润流向测试；初始1–3executor。
- mutable owner及executor mapping改变storageLayout，须重新导出runtime/ctor初始化与fork核验；C3仍NOT_RUN。
