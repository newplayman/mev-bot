[DONE] G3-PRELIQ 验收交付PARTIAL；已授权仓位数/实参/退出净利UNKNOWN
核验：c2-nevm，2026-10-14T08:53Z；执行器agy gemini-3.8-flash-medium75030/guard75277已退出。延期验收已补，不以退出判通过。

| 项目 | 最终结论 | 证据与边界 |
|---|---|---|
| 分母 | 241监控 / 31候选；当前30执行名单UNKNOWN | 输入generated_at=10/12 09:21Z；241唯一market ID及31候选集合全部实核，非当前链头快照 |
| Base部署 | 官方README称已部署Base；具体当前factory/实例地址UNKNOWN | source/README.md:80；本单没有逐market实例/链码证明 |
| 当前已授权仓位数 | 241行全UNKNOWN，不当0 | 未查Morpho API/RPC，本地无完整授权+撤销快照；未得到有授权的仓位样本 |
| 授权机制 | 官方README明确需Morpho授权；源码由PreLiquidation提取借款人抵押物 | README.md:11及PreLiquidation.sol:187；具体borrower授权/撤销状态未测 |
| 触发区间 | 源码pre-oracle LTV满足preLltv<LTV≤LLTV；有整数取整约束 | PreLiquidation.sol:141-147使用PRE_LIQUIDATION_ORACLE，实例preLltv未知 |
| HF区间 | 同一预清算oracle下理论HF_pre∈[1,LLTV/preLltv)；实参UNKNOWN | 原CSV把1/LLTV当HF上界错误，已修订；不同oracle下不可直接套主Morpho HF或宣称全局互斥 |
| 激励 | 源码线性插值preLIF，1≤preLIF1≤preLIF2≤1/LLTV | PreLiquidation.sol:89-91、149-151；仅构造上限，不是逐实例实际激励/报价 |
| 退出与资金 | 可执行退出、即时赎回/深度、资金需求均UNKNOWN | 源码187-193支持抵押物先交付与回调；不证明当前DEX路由成功或零库存，已去除原表YES/NO断言 |
| 增量成本与可达净收益 | 只读研究新增付费$0；实际执行设施/资金/净收益UNKNOWN | 没有授权样本/规模报价，不把token名称或回调架构当净正证据 |

核验20个HTTP请求前RESERVED和20个完成记录，远端20原始body SHA均通过；19 HTTP200、最后401，随后无新增请求。同host最短start间隔17.239s，最大body2,972,264B<4MiB。
账本req_id仅16个唯一值（重启重复），不能据ID认定可复用的累计cap实现；本次实际20≤24独立复算，未证明通用账本可重启安全。
公开请求均为官方文档/源码检索（GitHub内容API包含在HTTP预算），未见Morpho数据API/链上RPC；父级验收0新API。
官方源码SHA：PreLiquidation.sol 5e27611c19377eea12ad3e77a811c234b256b4f5865c3e922816a99a665eaa3b；Factory 110bfc738134b0fd2c39524cc43ba9c8e05ead17ff0560808ba27589e4478203，均与远端原始响应一致。
最终全表：[241行修订表](g3-preliq-nevm-20261014T0745Z/markets_241_preliq.c2-reviewed.csv)；[父级实核](g3-preliq-nevm-20261014T0745Z/C2_AUDIT.json)；原表/原报告保留，资产类别仅symbol heuristic未验证合约标准。
原verification_script仅验证行数与假设算术，不证明实际授权、触发或路线。本次机制/覆盖部分接受，授权/经济学交付未满足；无样本不开发。按一级本轮要求验完待命，不另派high或加API。
