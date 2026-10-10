[DONE] R037b原luna medium15min返修已派；父复现真实journal阻断，未运行真钱。
执行器/root/r037_offline_repair，原树wt-liq-r037-router-trigger/branch liq/r037-router-trigger；base f76f1800，当前报告HEAD049c61de。
2026-10-10 09:00Z实际派发，硬截止09:15Z；单一writer，不增派、不独立复审，不合本线，不SSH/RPC/feed/key/真钱。
父冻结f76f1800实际复现：真实AppendOnlyJournal+AsyncAppendOnlyJournal三状态均GateError journal status not allowed；证据T001/R037B-FIRST-CHECK/。
范围仅三状态加入ALLOWED+HOT，并确认carry/summary中立；真实journal E2E至少3触发/2次cadence等待、相邻实际SEND_START>=30s、无未决nonce。
交增量diff、精确SHA/clean HEAD、完整定向测试stdout与短报告；fake时钟不得只造journal timestamp避开实际发送路径。
最新R037-AUTH/本轮一级指令：精确SHA经一级审过后即可按用户预先确认运行一次max20，不必再次问用户；当前未审返修不得运行。
完成后父抽测和SHA复核交一级审；原40项测试由一级实跑，新增真实journal反例是此次必要验收。
