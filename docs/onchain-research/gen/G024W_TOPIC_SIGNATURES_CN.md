# G024W Topic 签名复核（离线修订）

- Top8 覆盖冻结 G024V 的 290 条事件；逐条保存来源路径/body SHA、topic0、address、topics/data 长度、txHash、运行时 Keccak 与 shape 结果。
- 官方源码事件声明解析为签名证据；这不证明链上 emitter 或部署身份。所有实际 emitter/deployment 均为 UNKNOWN。
- Balancer `addresses/mainnet.json` 不构成 Fraxtal 部署绑定；撤回 CREATE2 Fraxtal 身份。
- Frax TWAMM 源码声明是十个 scalar `uint256`；撤回 Fraxtal 池身份。Frax factory 未绑定这十个地址。
- Fraxscan raw 为 NOTOK/deprecated V1 响应，不作为 ABI 证据。
- 原22个响应body及3项输入、5项输出 SHA 可审查；起止时间及前12个时间戳不能证明预写、请求完整或≤1rps。累计完整性与 rate compliance 均 UNKNOWN；撤回严格预算已遵守声明。
- 动态/control 文件不计入原件 SHA 总通过声明。新代码的 preflight ledger 只证明未来机制，不回证旧运行。
- 不声称 closed-loop、净利或 protocol 已证，不改变 G024V 分母。
- 离线矩阵、逐log表、stdout、manifest、SHA与撤回清单位于外置 `gen/g024w/repair-offline/`。

- 二级最终部分验收：9项测试、3输入/5原输出/22原bodySHA、290逐原receipt日志绑定通过；238候选签名/shape匹配、52未知。两官方声明只证事件签名，全部实际emitter身份UNKNOWN。修订status计数字段沿用旧classification未统计声明类，不能当协议/部署计数；不第三审。
