# T-005 暖状态诊断原型：未完成有效 swap 微基准

只读离线，不接 engine、不联网。仅接受 T-004 tx_index=0 且无 stateOverrides 的 prestate。严格数据库拒绝未知账户、字段、槽和块哈希；不能借用 post 或后续状态。

**此源码不能用于生产或证明正确模拟。** 当前事务类型/chain ID、OSAKA、块上下文等包含假设或默认值，尚未从原件闭合；prevrandao=None 导致所有 643 个候选在任何 opcode 前被 Header(PrevrandaoNotSet) 拒绝。实际读集合与有效执行耗时均未测得。父级关闭 gas 差值“匹配”代理，calltracer_matched=false；benchmark=null。自动 DELIVERY/reachability_report 的“所有候选因未知读失败”“负向裁决”文字不成立，应以父级 parent-reconciliation.json 和 REPORT-T005.md 为准。

独立原件核验另显示 64 个标准 router selector 候选中的 49 个入口账户未在 diff.pre 中；不能将缺失账户或省略 code 字段擅自当成空合约。EOA 字段省略语义尚未验证。不因诊断程序早退宣称 Rust 进程内路线证伪。

复跑：`CARGO_BUILD_JOBS=1 cargo test --offline --locked`；`cargo build --offline --locked --release`；用环境变量 CAPTURE_PATH 指向 T-004 原件、OUT_DIR 指向外置盘目录运行 binary。release 运行 exit0 只表示诊断结束，不表示有效模拟完成。
