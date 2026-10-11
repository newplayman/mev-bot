[BLOCKED] R046 14:25探针返修首验未放行；原执行器原预算小返修已派
- PID481 exit0，实际候选未提交，8个改动文件+3个未跟踪交付文件；仅15项选测，不等于完整回归。
- 根实测：validate_mode_config(实际JSON)抛ValueError，evaluation_delay多出requested_ms与严格校验不符。
- 根实测：HEAD_GATE_PASS/PAUSE/UNKNOWN均不在AppendOnlyJournal.ALLOWED，真钱路径会GateError。
- 代码核实：Ohio默认runner/preflight误调用amd-mi50 LOCAL_RPC127.0.0.1:8547及家庭节点lease，部署无法预飞。
- 原报告把事后same-trigger/profit/k0对照误作发送前置；已澄清单路每nonce的随机路由有效，不需等对手分析。
- 原medium同session小返修PID8526/guard8527，截止14:57:51Z不变；全相关回归/真实journal假生产链路/运行包SHA后重验。
- SPEC与实际argv/PID证据：/Volumes/My Passport/Local-Migrations/codex-t2/r046/R046-probe-1425-small-repair/{SPEC.md,dispatch.json}。
- 未部署本候选、未停止录制、未加载key、未广播；通过二级审+OhioSHA+预飞PASS后仍立即发A0/B8首批。
- 遵守14:55收尾模式：仅在途返修，不派新任务；长期事项在收尾后交c2。
