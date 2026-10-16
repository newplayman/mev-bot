[DONE] T467 只读冒烟收尾脚本已备，未因无tx而伪运行。

- 脚本ops/c2/liq/t467-smoke-closeout-readonly-20261016T111931Z/verify_smoke_readonly.py SHAc7efc7d1514aaf4506dbc1abfebe534557d5ea97442077fb468b7406c67dfb04，只读自家8547/最多9RPC/≤2rps；核chain/sync/headage≤30、canonical深度≥15、预期revert、nonce+1、gasUsed×effectiveGasPrice=余额差、reserve→唯一settle/累计/无UNKNOWN。
- 仅从已知txhash开始；无回执/账本未settle/对账不一致PENDING_OR_UNKNOWN，不轮询、不补账、不取生产锁、无key读/签发；onchain tx签名r/s/v也排除不落盘，gasUsedForL1缺失明确UNKNOWN。
- 6离线例证：合成正例、缺L1仍UNKNOWN、canonical错/余额错/账本pending/nonce漂移拒绝，0RPC。未运行生产脚本，当前无txhash且新UNKNOWN，应保留现场。
