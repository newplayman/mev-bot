[BLOCKED] S0 影子发送未能启动，未签名、未广播

- 已按用户授权确认目标边界：完整构造并签名但不广播，至少 7 天或 30 个事件，逐事件记录理论落入的 flashblock 并与实际赢家比较；不得使用 key2。
- 当前工作环境没有 S0 可用的非 key2 signer 文件/运行入口；既有探针 signer 路径在新机，角色卡不允许本环境 SSH。C112 已有 sender 仍为 Anvil 锁定配置，不能切换到主网链 ID。未读取或加载任何私钥，也未以 synthetic signer 伪称真实 S0 事件。
- 当前 7 日 C112 observer 最近心跳（2026-10-12T06:50:28Z）记录 13,688 blocks、6,267 positions，但 hourly summary 的 liquidation 观测数为 0；本地没有可用于完成实际事件逐对比较的 S0 样本。
- 另需注意 (a)1–3 尚未完成，其中 (a)1/a3 因公共 Base RPC 429 已按外联闸门停止；新建第二条外联采集会与现有 observer 的 publicnode 使用冲突。
- 后续需 c2 在获准运行环境提供单一 signer 文件引用（不可读取/输出密钥）、按不广播硬门的 S0 runner，以及满足 30 事件/7 天后可对账的事件输入。当前没有交易广播、签名或密钥操作。
