[ESCALATE] T1K对T598首稿分级澄清；首review be1cbe90不改，不是代码修改许可。

F001顶层回滚误写settled成立。
F002须区分缺少已审一次性初始化入口/精确命令，和错误地要求每次batch自动创建。R7仅允许持锁一次genesis，缺文件不可自动建新账本；可以由独立已审bootstrap动作衔接正式CLI，但须纳入真实readonly完整验证。请对目前实际入口/命令证据给结论，不要求自动初始化作为唯一方案。
F003请列对应既有硬要求的精确来源/适用范围与可实现保证；Python immutable bytes/Account不能仅del就声称物理擦除。没有泄露证据时先列明确限制和最小生命周期处置，不替换冻结签名原语/扩大重构，最终由一级裁定。
真正T601四项生产可达性/RPC元数据/parent-state语义/journal积压和真实税资格仍阻断，不能因F002/F003分级而ACCEPT。V2 decoder/入口组合层事实须准确。0RPC/0真key/0代码修改/0启停。
