[DONE] T481 T477原REJECT已验收保全；作者锁内窄修待新冻结

UTC 2026-10-16T12:45:22.635363+00:00；原件 `ops/c2/liq/t481-t477-root-intake-20261016T124522Z`。

- T477 actual84131自然exit0/709926B，原review SHA877159a6e74afbbb20bb2ff11b87b1c0e7560133e1caad2c8769ed87cbe97b75，overall/new入口/终态证据均REJECT，未改写结论。原review PID UNKNOWN保留，实际PID84131由真实dispatch在ROOT独立补来源，不借测试PID。
- 审者先留c56/410完整固定副本，原410项SHA核同；后续发现作者原路径正在按T1J12:30修码而manifest尚未重冻，故只审保留副本、不追移动版本。这不冒称新版本验收通过，也不把已裁窄修计作额外质量失败。
- 原锁前快照60s反例：合成账本APPENDED_ONCE，seq8 not_submitted/nonce319/累计70145101650000不变，缺陷与T1J12:30裁一致。作者正改锁内RPC/captured晚于取锁/a479/两文件缺席/删--evidence，尚无新终值，故不立刻并发或重派。
- gas六项逻辑scope ACCEPT，RPC42真实录制到内存合成signer边界，未提交；T4728/T4641/T2736/T4364/T2388定向通过原输出保留。广泛135项16fail35error明确不PASS：缺historical bootstrap/root-preflight/T178 fixture与旧gas绑定，已在TEST-RESULTS列出，不能以定向通过冒称全量通过。
- 原26份test log声明SHA根复核，全部相等=True。本轮C2不复跑全套、0RPC/0生产访问。
- 新gas plan仍缺early9769新source pins和新gas-bound review，18键草算NOT_FINAL。准备下一轮同非作者delta时一并要求新gas审原件/正确绑定，不复用旧gas审；新入口/终态证据结论单列，补审后才装配18键给T1J专项审。
- bootstrap10/17 00Z到期。当前0生产锁/0真实key/0写账/0签发。
