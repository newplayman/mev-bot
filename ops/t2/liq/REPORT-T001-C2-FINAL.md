[BLOCKED] T001 C2收尾未通过接受审计；L1冻结为NOT_READY。
窗口：Ohio C2 10:37:16Z–16:38:16Z；终态采样16:38:19Z，四个PID均absent；DRY_RUN广播0。
终态timer HB：events_seen=80、broadcasts=0；adapter source_fresh=true、source_events_seen=0；input events=0B；timer-events.jsonl缺失。
钟差终态LEARNED，uncertainty=17.78ms；source freshness曾15:15:43 false、15:18:34 true，精确恢复边界UNKNOWN。
已知源失鲜37m52s仍计入窗口；R007历史回放不得豁免6h/clock/heartbeat/source门。
实际auditor于16:39:35Z exit=1：`NOT_ACCEPTED: clock observer evidence is missing or invalid`；未改判PASS。
真实命令及exit/stdout/stderr：raw/window-auditor-20261009T163935Z.txt，SHA256 0143d348bdd48037abd21c0ca6eaad733a874740ea3696e13145901cb5e749a3。
收尾样本：raw/health-20261009T163820Z.txt，SHA256 f10650958c4cb395743ad8bc775034d373fdcd15cfb3cafb9d0270fd3ee1bb91。
收尾inventory：raw/postclose-inventory-20261009T163822Z.txt，SHA256 b8e78ce10f149c20ffe1ba483885f354103767941e4006bb953fb106afddb1f0。
Manifest：raw/closeout-manifest-20261009T163935Z.txt，SHA256 d60acd51c630141ea11fbd3abc569f47b9178fab5a1668478df58ae30dbdb6b5。
clock-observations源1,884,716B及heartbeat 11,137,579B复制各超时20s；本地clock观测为不完整partial；timer-events源缺，未造数据。
13次15min/窗口健康raw与SHA留在独立worktree `wt-liq-r007-window/ops/t2/liq/T001/r007-window/raw/`；guard-state仅记录stat，未复制/解析。
盘峰值终态metadata 90%/3.0GB可用；无清理。C2监督PID26456于有界收尾结束；R007 traffic watch仍独立运行。
R007独立历史证据仅替代实时样本数：5 distinct真实wsNET事件、3S0+2drift、预测误差均0s；timer-plan仅sim/disabled、network sends 0。
R007 review SHA256 e7a6df66fddf340d8b52af2e1c91afb192ceec967682160254a1550cb1d71179；六小时及其它门槛仍须真实C2满足。
补充纠正（16:41Z）：retry子目录内clock-observations完整1,884,716B，SHA与远端calibration引用相同6d77f11d12d79b447ac3b048129594ed06eda205c0f28112040288678bd8a322；heartbeat完整11,137,579B，本地SHA c0bdb7705d29d2cc4d981bf5652affc3a06e1b3d1d1ebdc4c3b351b3fff15545，gzip解压一致。
故16:39首次clock-observer错误由本地SCP 20s超时/partial copy造成；它不证明Ohio clock evidence失败。原始失败raw保留。
以完整retry clock/heartbeat重跑同一auditor，16:42 exit=1：`NOT_ACCEPTED: [Errno 2] No such file or directory: timer-events.jsonl`；events输入为0B/minimum=3无法满足。
复跑命令/原输出SHA256 26e564fdf2671434323d4927371753ab811498ee65327cb3408c11bd36cb8347，raw/window-auditor-retry-20261009T1642Z.txt。
最终BLOCKED依据是timer-events源缺与真实事件样本数0；校准观测完整，但既有37m52s失鲜仍单独计入，不作C2 PASS。
