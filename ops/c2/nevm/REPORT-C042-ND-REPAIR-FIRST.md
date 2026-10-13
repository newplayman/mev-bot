[DONE] ND限时修复初验部分接受helper；质量失败一次，升high真实runner
时间：2026-10-13T16:24:55Z；medium84023/85324退出；本单未新增RPC，旧collector仍运行，04:05Z双机截止guard保留。
- helper有freshness/交替/TTL/费用函数与9离线tests，非实际修复完成。
- quality FAIL：candidate无main/argparse/HTTP采样loop，SMOKE_PLAN命令不可运行；错误host u00@192.168.1.100未经授权，不执行。
- RateLimiter可同瞬间放40调用，仅分钟cap不证明≤1rps；-100ms“FRESH_JITTER”不能当真实新鲜。
- 这些是代码实查，不属断线，不触发luna；high补实际单worker/public-only runner及持续账本。
- 先离线runner/API构造/可信时序与强制间隔验收，再父级停止旧采集切换≤30calls smoke；不并跑、不抬原信封。
- 后续同修复验证至多300累计调用/30min，50样本目标0.8，截止未验即停，无新线。
- 原报告长于要求且把串行/限速当已证全部根因；仅保留观测到pipeline陈旧，具体网络延迟原因未知。
- 证据ND_REPAIR_LIMIT/repair_candidate.medium.original.txt、SMOKE_PLAN.json、REPORT.medium.original.md。
