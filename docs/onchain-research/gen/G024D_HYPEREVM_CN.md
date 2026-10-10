[UNKNOWN] G024D HyperEVM 离线证据
> 二级最终部分接受附注：58fefe50仅接受有界原始数据与候选同to离线诊断；15 tests、375raw SHA、两笔真实费用父复跑通过，累计376请求/本轮新增0。Sonic样本2个已知status均成功，0失败只限此分母；三链真实闭合/净利/全窗失败费及G015档位证据待齐，Celo无窗口、HyperEVM仅锚点。无第三审，不继续请求。

- 原锚点确认窗口 3600 秒；这是边界锚点，不代表日志覆盖。
- 原 `getLogs` 先遇 range error，随后 RPC rate limit 并触发 GLOBAL_HALT；保留原 ledger，不尝试恢复或换端点。
- 无完整候选交易集、fullBlock 样本或可关联的候选 receipt；同 `to` 分母 0、status 未知，不等于窗口失败数 0。
- raw response SHA 26/26；本次新增请求 0。
- 日志覆盖、route、fees、native 币种、net、infra、bot 身份 UNKNOWN；V4 NOT_TESTED。
- 原始错误及证据 SHA 位于外置 `gen/g024d/repair-high-result/`。
