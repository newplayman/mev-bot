[DONE] C3 持续 runner 模块冻结与交叉复核完成；不等同生产就绪
- 独立分支 liq/l1-runner，base b685ee375a158d724a44bb37f9e491f8a2cd396f，最终 cb8355393003e22cf3f815c3d6e1836f3f845321；已合入 C3 f093d798。
- 模块按严格 event ID 连接 T8 eligible_events 与 adapter calls；复验市场、借款人、原始数量、min-profit、chain/contract、固定 PID、心跳及区块来源。
- 经济摘要不含正常变化的区块时间/hash；每轮及发送前仍校验来源。数量变化取消确定未发送预约，不重复签名。
- 提前85s异步只读预检，25s窗口内消费一次性、60s有效快照；共享journal管理最多三个EOA，批准plan按0/1/2s偏移，UNKNOWN不重发。
- canonical FAIL及确定准备失败更新连续失败计数；canonical SUCCESS重置；UNKNOWN/SKIP不伪装成功。重启从journal回放恢复，心跳记录最新LEARNED时钟证明。
- 实际模块测试12 passed，py_compile/diff-check通过。最终cb835增量由另一代理交叉核对；详见 f093d798-anvil-runner-REVIEW-REPORT.md。
- 边界：这些是离线模块/接线证据，不证明当前T8来源覆盖、六小时真实事件条件或生产授权。
