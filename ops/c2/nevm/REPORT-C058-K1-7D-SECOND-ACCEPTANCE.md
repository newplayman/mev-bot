[DONE] C058 K1-7D第二次已有真进展但七日流水线仍缺；按v3升级codex luna xhigh第1次
核验UTC2026-10-15T20:10Z；agy28202/28382退出，AMD2887331/2888527仍真实工作。
- 四日代表样本P/P+1 rawSHA/成功与INSUFFICIENT_PROFIT/N-1全部通过，真实仿真worker截至20:10Z78/108。
- 首个边缘getLogs已实取4346Swap；中位k4/等速p20%只是未trace失败候选和S3归并未全证的proxy上界，不实测胜率。
- 但worker.py只写108旧EXEC模拟→10/11边缘getLogs；没有10/08..10/10抽取或新日S3/K/EXEC/仿真/竞争分析任务；不会完成7D目标。
- client/worker catch异常后继续下个range，健康/HTTP失败全任务停读未严格实现；新队列须fail-closed。
- 不抹去有效样本，不停旧实际worker；升级任务离线先实现，旧worker退出后串行接完整管线，避重复并发RPC。
- 两次agy均有文件但未达完整目标，TASKS记agy累计2，第二档codex gpt-6-luna effort=xhigh第1次（不是直接sonnet）。
- 新spec/日志/进程索引见同目录SPEC-LUNA-XHIGH-1.md；产品仍AMD同唯一OUT/luna1，整体截止07:34:35Z不延。
- 已实派codex worker39914/guard40273，短20:31Z；spec SHAe092c6a4d4bf6addbd028c6b71d2be13cf27ad2ba9ca3c2fbfd7bd56fa5c506e。
