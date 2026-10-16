[BLOCKED] T330 T328裁A已实际派发；新源/复核/target自检未完成，observer保持停止
- 2026-10-16T05:58:02.536363+00:00 阶梯v3第一档第1次，agy2 gemini-3.8-flash effort high，PID89657/retained84583/900s，独立WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-cgen-t330-bc6u2785。
- BASE=0e2fcae2ca8e8950ae45a667fb2a683fa812492d；只改gen HostRateLimiter共享读取≤4业务行，复用冻结_read_and_validate_state；同文件/锁/帽/pause不变，S0/paid/transport不动。新增专用离线测试。
- 固定要求：OUT副本中三个实际writer交错+原journal不一致反例/新读取正例；坏JSON/NaN/负数/bool/缺文件拒；cursor等严格journal闸保留。0RPC/0SSH/不读key，不触碰生产guard或旧journal。
- OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t330-shared-read-compat-bc6u2785，SPEC.md/control/PID/ENTRY均已落，双通道完成监视常驻。
- 后续顺序：真实raw验收→一次非作者high→20源新SHA冻结→目标机共享读取0RPC自检→新起跑包交一级核；未核前不启动。
- WATCH必须d356e0c2084d9bdca03712d2b6d6ded3f8c4714895b9ba461a964c06a520096d；以后仅在一级明确转交后使用。T326实际时间与消息顺序分开保留，不用估算时间覆盖原始证据。
