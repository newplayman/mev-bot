[IN-PROGRESS] GA4 剩余 719 点续扫；科学终验待 collector 退出

- 范围固定为既有 1,369 事件 × 3 = 4,107 delta 点，不扩波、不改算法、不做代码第三审。
- 父 T216 全量审计：已验证 3,388 点、未查 719 点；HEALTHY 2,596 / ZERO_NO_DEBT 792 / UNHEALTHY 0 / UNKNOWN 0。
- 旧 collector 3302494、launcher 3302493：远端 kill-0/ps 均确认退出。
- 冻结 checkpoint SHA-256 `d60cc19bbecee004a5591e052e71fefd5c80de6d8e4d9f19d77ca7b3ad32fa08`，73,864,467 bytes；源码 SHA-256 `4f94cd6a999b9c81b07b21e5cb4c869b346bf037c11e0c6efc6c297c4113ed36`。
- 已在 U26D `runtime/t216-remaining/snapshot/` 保存 10 个原证据文件（约 104 MB），含 checkpoint、manifest、RPC ledger/cache、旧 offline audit、ATS journal/alias metadata；快照 manifest 有逐文件 SHA。
- 基线核算：共享累计 273,965 CU；GA4 任务累计 160,754 CU、既往 6,375 PRE / 1 orphan（采用父 T216 independent raw/integer audit）。
- 本轮上限 18,625 RPC / 489,246 CU，G-A 总预算仍为 800,000 CU；ATS alias `ATS_ALCHEMY_KEY1`，journal 不清零；5 rps，429 即停。
- 远端 wrapper PID 3467211、launcher PID 3467238、collector PID 3467268；启动 2026-10-11 13:43:14Z，硬截止 14:09:36.738028Z。
- 实际 collector 命令沿用原工具及 `data/source-ga0` → `data/continuation-out`；无新算法或源码改动。
- 远端采集限制 nice 10、单进程地址空间 3 GiB、线程 1；启动前研究进程 RSS 约 154 MiB、根盘可用约 30.8 GB。
- Mac guardian PID 72178 与 shell supervisor PID 72179 均独立 session；guardian 按 collector PID + ps 身份 + 匹配 exit 监视。
- collector 退出后 wrapper 自动执行 `--verify-output`（离线 0 RPC），再由 guardian 只回存 continuation-out、本轮 job runtime、journal 与 alias ledger 到外置 `remaining-out/`。
- `PARTIAL_STOP` 的旧 coverage 字段仅作运行状态；不据此改代码，coverage 以离线审计重算为准。
- guardian 与退出审计完成前，不声明缺口补齐或科学终验通过；缓存重验证若改变旧点数，按实际审计报告。

父部署验收（T217）：模型13:45:37Z rc0、工作树洁净。父远端kill-0核collector3467268/wrapper3467211存活，Mac guardian72178/supervisor72179在模型退出后仍活、状态13:46:05Z POLL/SSH失败0；snapshot/continuation-out/checkpoint.json SHA与父T216一致。部署记录有界接受，不据此宣称719缺口已补齐；最终以退出后raw audit为准，原预算和14:09:36Z采集截止保留。
