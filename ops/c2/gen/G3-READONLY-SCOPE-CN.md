# G3 四张表只读范围（截止2026-10-18；单项执行≤1天）

优先级在S0修复/G2之后；默认agy medium独立任务。已有本地数据先核覆盖，免费官方API/RPC采集另写预算并走主机共闸/key2禁；不把90天缺口填0，不重载Mac大数据。

| 表 | 必需字段 | 验收证据 |
|---|---|---|
| 部分/残余清算90天 | market/borrower/首次tx、repay/seized、事后同块state HF、残余数量金额、后续tx/赢家/块间隔、退出净利 | API分页/覆盖起止/缺口/原始响应SHA；无历史state则残余不健康UNKNOWN；完整清算不划算而部分净正须实际规模报价 |
| 退出路径 | 241监控市场与30执行市场分别；4626/包装/PT类别、redeem即时/额度/暂停/queue、解包→兑换路径 | 官方合约/文档file:line或链接，Morpho官方blue-liquidation-bot代码对照；赎回需本金/等待时间注明 |
| 预清算 | 授权合约、已授权仓位数、触发HF区间、激励、退出路径、样本日期 | 官方deployment/API/链上事件与撤销状态；授权存在不等于可触发或收益 |
| SVR/OEV | 每market oracle/adapter/feed/实现，SVR/Atlas或其他机制、拍卖接入成本、公开更新后残余样本 | 官方部署/源码/交易锚；未知不当无OEV；改oracle不在范围 |

四表每行证据与UNKNOWN理由；有样本才开发，不凭集中度/低收益放弃，判定列增量设施成本/资金占用/可达净收益。仅只读报告，不扩大执行白名单、不更新sender/参数/生产。

## 2026-10-14T09:08:58.632979+00:00 nevm两表PARTIAL收口

G3-PRELIQ.md/G3-SVR-OEV.md：各241旧监控ID/31候选索引接受，授权数及SVR241全UNKNOWN；真实当前30执行/实例/退出/经济学未满足。PRE_ORACLE HF边界与零占用断言已纠正，无出处的准入质押硬编码拒。原表/修订/父级审证保，不开同spec新轮/无样本不开发，不把UNKNOWN判无机会。见REPORT-G3-NEVM-PARTIAL-ACCEPT.md。
