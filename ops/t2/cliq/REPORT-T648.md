[DONE] T648 一次genesis最终sender依赖顺序已留档同步；0生产

`ops/c2/liq/t648-final-sender-freeze-before-single-genesis-order-20261016T231032Z`，note SHA5638b01fc0c5d7bfe547abfb1e9ce30d2d2510afb02217659b79a832905a22e3。含tax修复的最终整包freeze/独审/T1完整A审齐，才审定实际一次扩展genesis→真实副本readonly→最后资金终审→sender。组件测试不触发生产初始化，不重建绕digest；完整代码A审和最后资金终审分离避免循环。非新授权/不新增粘贴门。

已queue给T641同作者，rc0不冒已消费；当前COMPONENT_ONLY/NOT_PRODUCTION_INIT_READY，0取生产锁/建账/RPC/布包。
