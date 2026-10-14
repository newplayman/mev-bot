[ESCALATE] 原子最终读设计两轮部分接受；本页修正三级文档，未批准实现或 LIVE。

验收时间 2026-10-14T23:03Z。原件：onchain-research-data/gen/c2/c112/s1-atomic-final-read-r2-high-uek9ae_c；13418 exit0，abi_model.exit=0。六份官方原件 SHA 逐项匹配，Base 注册表 chainId=8453。注册表不是当前链上 codehash；三级 MANIFEST 中 CREATE2 字样未获证据支持，不采信。

建议的新证据类型为 ExecutionStateEvidence(N, T_N, BaseFee_N, L1FeeBound_N, ancestor_hash_H)，与完整 HeaderEvidence 分开。一次 eth_call(latest) 经 Multicall3 aggregate3 获取上述五项；祖先匹配只证明该提供商 EVM 上下文包含健康检查块 H，不证明全网最终性，也不能将 H 的 hash 填作 N 的 hash。

以下条件须同时满足，且由一级先裁定是否接受这种证据类型：

- 独立 EOA 健康 eth_call 在 H 完成，记录 H 的真实 hash；MC3 中只放五项 view，不能改变 onlyOwner 业务调用的 caller。所有 subcall allowFailure=false，失败、截断、长度/类型错误或非有限时间值均拒绝。
- 祖先证据要求 0 < N-H <=3 且 blockhash(H)==已录 H_hash。N==H 无法经 blockhash(current)证明自己的 hash，记 UNKNOWN 并拒；H-1 的 parent 不能替代同高 H 的身份。这是该证据方法的保守限制，用户原健康新鲜度上限仍为3块。
- 对真实 observer HB 的 cursor C 单独核 0<=N-C<=3；N、H、C 为严格整数且拒 bool。HB producer timestamp_utc 的年龄须在[0,30]秒，data_fresh 严格 true，当前失败状态不得未知；同步文件 mtime 和旧缓存 head 不作新鲜度证据。
- 读取真实 gap 账并核范围、状态、时间、计数和 SHA。历史已显式记账的 UNBACKFILLED/UNOBSERVED 缺口保留，不能宣称回填；未记账或账损坏/缺失拒绝。近期窗口的实际覆盖另核，不以历史 gap_count>0 一概拒绝。
- 返回 T_N 距校准墙钟在[0,6]秒；请求发出至返回、返回至签名前的年龄各有记录和闸，过期即拒。记录提供商/响应上下文，不能把聚合结果称为当前完整块头或全局 canonical 证明。
- unsigned tx 的 gas/maxFee/tip/nonce/calldata/大小必须冻结绑定；以返回 BaseFee_N 与同块 L1FeeBound_N 重核完整费用、余额、日/累计帽、最新有效 USD 和出价<=净利40%。超过冻结交易可支付边界拒绝，不能补造 frozen_max_base_fee 字段。minProfit、F-R1/F-R2、白名单及 STOP 等原闸不省略。

Multicall3 候选地址 0xcA11bde05977b3631167028862bE2a173976CA11；GPO 0x420000000000000000000000000000000000000F。实施前须核 MC3 的链上 runtime codehash 与官方部署交易可推导的候选 runtime、GPO/Fjord 实际支持。既有 GPO API 的 fastlz 注释为99.99% practical bound，不改成数学绝对保证，也不因此新增风险豁免。

离线实测：5-call calldata1092字节，hex2186字符；样例紧凑请求 JSON2312字节，返回 ABI864字节、样例 JSON1766字节。样例省略 value 默认零，未来显式 value=0 的完整请求须重新计大小；这些不是最终字节上限。HTTP/TLS、网络耗时与实际相位余量仍 UNKNOWN。脚本无删除调用；三例 SUBCALL_FALSE/TRUNCATED/CURRENT_H_HASH0 有原输出；长度翻转未打印单调用基线，不能列完整反例 PASS；模型 decoder 不是 sender 实现。

两轮设计收口 PARTIAL，不开第三同 spec。新机 observer 停、真实输入覆盖/权限/nonce/余额/费用/网络时序和新机全路径 dry-run 未过。R5仍209/300余91；文档HTTP不记链RPC。未来全部启动/重试/验证请求须先获明确预算，不能用91-1=90推定足够。

并行于一级裁决的独立下一项仅准备预期 codehash：agy medium20287/guard20286，从已存官方公开部署交易离线推导，不新HTTP/RPC、不读key、不部署、不签发。OUT s1-mc3-expected-codehash-prep-qvrwtv3v；候选 runtime 不等于当前链上证明。
