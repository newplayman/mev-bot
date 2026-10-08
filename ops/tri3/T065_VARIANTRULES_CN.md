# T065 不支持V3变体源策略至元数据投影审查

真实配置 `unsupported_v3_variants.toml`（6220字节，SHA256 `a5c7178172e6391328f713df90ecb86ec84dead7f3167e8922077b84f0563168`）与冻结T051代码 `rh_quote/src/unsupported.rs`（2043字节，SHA256 `6cb31a969428edf978d9bdef39b9d0f5e6b618a0efe1616cb3f0a387bed503a5`，行10-67）已完成只读内存比对。清单抓取自主机 `u26d` 路径 `/home/u00/tri3/wt-engine/config/unsupported_v3_variants.toml`，但当前文件系统快照不构成历史运行二进制已静态包含该快照之证明（runtime_binary_binding=UNKNOWN）。

配置规范解析含且仅含键 `factories`（8个地址）与 `pools`（51个地址），未知键0个。若规则需要合约字节码哈希（codehash）或链上状态查询（getter data如slot0/globalState），因离线静态输入未提供EVM调用数据，对应判据评定显式记为 UNKNOWN（而非false）。

源码派发分支优先级严格按：`!is_v3 || is_v4` 拒绝进入变体判定（NOT_APPLICABLE_NON_V3）；工厂命中 `factories` 优先标记并生成 `UNSUPPORTED_V3_VARIANT:{side}:{factory}`；池地址命中 `pools` 回退标记为 `UNSUPPORTED_V3_VARIANT:{side}:{pool}`；均未命中为 SUPPORTED_OR_UNMATCHED_V3。Ramses工厂 `0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8`（88池）及池地址均未列入配置，不因venue命名标记为unsupported。

投影至Typed元数据并集3413池（formal3023 + focus1080 - 交集690 = 3413，差值0）：
- 变体命中总数：69池（占并集2.02%）；formal命中64池，focus命中47池，两集命中交集42池（64 + 47 - 42 = 69，差值0，全量守恒）。
- 暴露去重分布：同时命中工厂与池列表17池、仅命中工厂52池、仅命中池0池、非V3池2660池、受支持/未命中V3池684池。
- 命中工厂涉及5个：`0x16494a80`（51池）、`0x43b2bf9f`（6池）、`0xf03875b5`（6池）、`0x21fd9ab0`（3池）、`0x6fdf38f9`（3池）；其余3个配置工厂在3413元数据中为0池。
- 特殊交集：Native0交集0池（所有Native0均在V4），非零Hook交集0池（Hook仅在V4存在，V3未定义）。

当前静态策略规则原因对比真实链上ABI不兼容性为 UNKNOWN（无RPC/EVM）。严禁将静态排除标注为错失利润、漏洞利用或已确认的启动崩溃根本原因。当前原因账本印记（reason ledger footprint）仅作为后续ABI控制与准入过滤依据。
