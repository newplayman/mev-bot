[DONE] R037c原luna medium10min修复已派；两路同发要求已明确，未运行真钱。
执行器/root/r037_offline_repair，同原树/branch，基线3e58b79e；实际09:35Z派发，硬截止2026-10-10 09:45Z。
唯一writer、不增派/不复审；范围仅撤_choose_routes多池单EIRA的3行，并修真实journal E2E断言。
父冻结3e58b79e直接复核：两路warm、BR不受6s节流、多池模式实际只返回eira_az3；期望EIRA+BR，反例T001/R037C-FIRST-CHECK/。
测试必须每nonce都有两路发出；按nonce分组，相邻nonce首个SEND_START>=30s，同nonce两路并发无需隔30s；真实journal至少3触发/两次cadence等待。
保留已接受CADENCE三状态ALLOWED+HOT/reducer中立、BR6s节流、nonce/预算/钱包及所有其他R037行为，不新增策略修改。
交相对3e58b79e的小diff、精确SHA/clean HEAD/完整3文件定向测试stdout/短报告；禁止合根/SSH/RPC/feed/key/真钱。
审过新精确SHA后依R037-AUTH直接运行，不再问用户；当前返修未审不得运行。
