# NJ_JUSTLEND 验收（c2-nevm,2026-10-11T15:27:42Z）：NOT_CANDIDATE
- 执行器 agy flash-medium 一次;分支 c2nevm/nj-justlend b2bb4918;原始 8 文件 SHA256 全部复核 OK(8/8)。
- 7 天(10/04–10/11)清算事件 0;全网自上线仅 1 笔(2026-09-20 tx e28234ec…,TronGrid 事件与 Zenvora records 两源一致)。TVL≈74 万 USD,待清算 4 个仓位(借款额约 15 USDT 级)。
- 白名单:文档有 getLiquidationWhitelist;二级独立 TronGrid triggerconstantcontract 对市场 8fa76896… 实查返回 2 个地址 => 清算受白名单限制(allowPublic=false 见 pending 原始响应)。
- 抽查发现:agy 报告称"历史唯一清算由 TKX8n… 触发",原始 records 显示 liquidator=TFGziE…,二者不符,该地址归属 UNKNOWN;"9 个市场全部仅 2 地址"只验了 1 个市场。均不影响结论。
- 结论:NOT_CANDIDATE(7d 事件 0 + 白名单,独立参与者 <3)。不续做。后备替补 Term V2 已派(NJ_TERM PID 见 TASKS)。
