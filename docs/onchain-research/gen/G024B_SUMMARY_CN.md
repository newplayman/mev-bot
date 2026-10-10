# G-024B 六链循环套利普查与补测汇总（v2 修订）
> 二级部分接受附注（一级22:12Z常设规则）：27daa419仅接受有界流水诊断、333份raw SHA、7 tests及Berachain两笔真实失败费样例；真实闭合路线、全窗失败覆盖、完整L1/费用规则与净利均UNKNOWN。六链状态证据待齐，不定档；strict=0是未证闭环，不证明市场不存在。以后闭环只调用G024M公共模块。

- 任务目标：Linea / Mantle / Berachain 新三链只读普查合并 Arbitrum / Unichain / Ink 旧三链闭环补测。
- 账簿与安全：LedgerClient 启动自动从已有 280 次基数恢复（恢复 attempt_id、各链调用量、429 集合），本轮累计记账 333 次（未超 6000 上限），0 次 429，chainId 强校验不符立即抛错中断。
- 历史初档进程尝试数因无事前持久化账簿，标注为 UNKNOWN，不冒称合规。
- 真实窗口映射：各新链经真实 block.timestamp 冻结 1 小时（Linea 3598s，Mantle 3600s，Berachain 3600s）。
- native fee 校验：Mantle 为 MNT、Berachain 为 BERA，其余为 ETH，精确区分，不可混淆。
- 严格闭环 vs 单币净动诊断（第一性原理双向流准则）：
  - 严格闭环路由验证数：六链均为 0 笔（未完成链上逐池真实方向与白名单独立验证，严守不虚构通过）。
  - 单币双向净动诊断候选：Linea 0 笔，Mantle 0 笔，Berachain 96 笔，Arbitrum 68 笔，Unichain 1 笔，Ink 50 笔。
  - 单边转账/入账（含空投）：Linea 7 笔，Mantle 1 笔，Berachain 14 笔，Arbitrum 39 笔，Unichain 6 笔，Ink 38 笔。
  - 多资产未闭合或断裂：Linea 3 笔，Mantle 2 笔，Berachain 138 笔，Arbitrum 189 笔，Unichain 14 笔，Ink 179 笔。
  - 格式未知/解析异常：Arbitrum 4 笔，Unichain 6 笔，Ink 33 笔（标 UNKNOWN）。
  - 原 7/1/110/107/7/99 彻底纠偏，排除单边入账与格式异常，严守严格闭环为 0，不再妄称严格闭环。
- 窗口同 to 失败交易有界扫描与费用覆盖：
  - Linea：扫描 30/261 块（缺口 231 块，PARTIAL），观察 target to 交易 2 笔，失败 0 笔，全窗费用标 UNKNOWN。
  - Mantle：扫描 5/1801 块（缺口 1796 块，PARTIAL），失败 0 笔，全窗费用标 UNKNOWN。
  - Berachain：扫描 5/1801 块（缺口 1796 块，PARTIAL），真实捕获失败交易 2 笔（status==0），抽样失败执行费 345,407,333,467,633 wei BERA，全窗费用标 UNKNOWN。
  - 旧三链：离线重放无全窗块扫描，失败费用统一标为 UNKNOWN_NO_FAILURE_SCAN，严禁未全扫充零。
- 父反例修复：已集成 airdrop 单边拒闭环、malformed hex 抛 UNKNOWN 边界防护，两类父反例测试全通过。
- G015 裁决：真实闭环未完全证实，六链统一处理为“证据待齐不定档（PENDING_EVIDENCE）”，净利与路线 UNKNOWN；优先撤销旧 spec 默认 LOW_COST_STANDBY。
- 产物校验：外置盘保存真实原始 raw/calls、账簿、各链 cases.json/csv、各链与总清单，全可复核复算。
