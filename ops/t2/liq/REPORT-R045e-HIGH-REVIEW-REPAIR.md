[BLOCKED] R045e-high真实复算通过，staticfee缺证及failclosed待原预算小返修一次，尚未合。
- 43a166fd根14tests OK；40183tx/3104完整块/175反向模式/173金额对消复算相同；3原始receipt gas核对。
- V4统一delta方向正确、V2fee0排除、UNKNOWN n0不放弃已修；此轮不是主要方向错误。
- 175仍只来自registry整数，缺每池静态fee primary来源；应CANDIDATE，不能VERIFIED。
- 生产反例：两正常+第三畸形Swap仍VERIFIED1；失败blockReceipts error dict仍complete1。
- source receipt conflict虽统计却未隔离；根真语料conflict0，泛化安全行为尚未满足。
- 原档小修：fee缺证降级、parse/source冲突UNKNOWN、coverage只成功list、真首行标签/完整raw样例。
- 可严格VERIFIED=0并保留175候选；不是强求找到fee，不网络/RPC，不扩大范围。
- PID11332，独立守护11333；仍截止2026-10-10T22:27:46.598060+00:00，不升级/不延长。
- T001/R045e-HIGH-REVIEW.json和SMALL-REPAIR-*；历史产物保留/新out隔离，R044优先。
