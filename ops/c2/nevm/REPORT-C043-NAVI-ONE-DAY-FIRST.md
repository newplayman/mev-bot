[DONE] NAVI一天任务证据初验部分接受缺口；质量失败一次，升high限额probe
时间：2026-10-13T16:24:55Z；medium84033/85339退出；本单未新增RPC；总deadline10/14 16:05Z不顺延。
- 成功清算事件缓存缺HF轨迹，首次HF→实际清算延迟UNKNOWN；不能从成功事件造delay0。
- 失败PTB需明确FAILED/FAILURE执行status+实际NAVI清算MoveCall，不能status!=SUCCESS计入；缺字段UNKNOWN。
- medium candidate为offline默认/未运行probe；缺HF不等已经完成一天任务，其SHELVE_STANDBY声明过早。
- 持续账本异常被忽略及请求完成后才记账，有崩溃漏记预算风险；HTTPError.read()无限长不守payloadcap。
- 时间字段audit_timestamp错误使用北京时间作Z，原件保留，当前核验采用实际UTC。
- 升high做可运行public probe<=10请求（计入1天600累计账），0.1rps/nice10/3GiB/8MiB/任何4xx立即停。
- 只读实际probe核event payload/PTB/状态过滤/HF可读路径；不动资产、不新开收益线，缺证保持UNKNOWN。
- 原raw成功样本不足以推全市场失败为0；检出覆盖无失败样本不能量化成已证0%全市场。
- 证据NAVI_ONE_DAY/collector_candidate.medium.original.txt、EVIDENCE_GAPS.json、REPORT.medium.original.md。
