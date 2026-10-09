[DONE] T001 L2 影子研究修复、冒烟及 12 小时只读部署
最终代码 SHA：d2696500b029031494a7aa4cc453910d623d9701（liq/l2-shadow；父已合入 a01c1a61）；提交后工作树 clean。
修复：限速睡眠不再重复计时；每次请求进度覆盖 heartbeat（阶段、最新 rank、请求数、已完成轮次）；轨迹 JSONL 仅写 compact summary，原始 quote 保留。
验证：`pytest -q tests/test_slow_arb_offline.py` → 12 passed；原始输出 `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/l2-T001-final/offline-tests.log`，SHA256 `c16c68f86ee0c4e8cfd0af3f76078be45441ee151395fbde5800145c08e189b5`。
部署目录：`/home/ubuntu/ohio_research/liq-l2-T001-a0489f4a`；9 个运行包文件远端 `sha256sum -c deploy-manifest.sha256` 全部 OK。
旧 PID 3665404 完整命令行核验匹配旧 172800s/10MiB 运行，09:06:08Z 仅对该 PID TERM；无完成轮次观测文件，旧窗口不并入。
线上冒烟首次因缺少 keccak backend 在 RPC 前失败；补齐依赖后成功，rank15 单轮共 3 请求，无 429。
冒烟块 84032063，hash `0xf2dbdf888dc1090ff5642c8594d8f3d90be733b94077709d32c24a413a3a99aa`，timestamp 1791536191；gasPrice raw `0x131c940`（20040000 wei）。
冒烟 quote 原始响应 224 bytes、ABI 解码成功；响应 SHA256 `66b126733d2a014861d2b0a3bb6e3edd3c2d15fd3f29bda7674fa8826fb5dcce`；gross `-0.164385 USDG`，不能称净值。
冒烟完整日志：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/l2-T001-a0489f4a/remote-smoke-cli-attempt2.log`（SHA256 `5863ea0bdfd49a2fc274ca292a13a9e19f3e16b1f4c3076d3c7d68d66cc5d622`）；heartbeat/JSONL SHA 分别 `a480cd8d945d3081f559457f86b9558fcc22494030e055757d7ec411a8076179` / `e5750059af1754c0ef68ae6e4d9ceb3c0801a510f8730142f976e37746be00a9`。
12h 只读窗口 PID 3666539，启动 2026-10-09 09:06:30Z，硬截止 2026-10-09 21:06:30Z；参数 0.2 rps、43200s、256MiB 日志上限、500MB 空闲空间闸，无发送/签名。
独立输出：`/home/ubuntu/ohio_research/liq-l2-T001-a0489f4a/data/run-final-d2696500b029031494a7aa4cc453910d623d9701`；启动及检查原始记录在 `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/l2-T001-final/`。
09:10:51Z 核验 PID/cmdline 正常；heartbeat loops_started=2/completed=1、RPC attempts=53、429=0、phase=QUOTE_REQUEST/rank28；磁盘余 7,867,080 KiB，JSONL 73,821 bytes。
首完整轮实际 35/35 quote、2 条不可报价跳过、0 errors；34 fresh/1 stale，37 次该轮 RPC；块 84037936/hash `0x64007fb70d7e59aa45723fe4a4cb68f275c3666cd58583acfc58ac60a21a4981`/timestamp 1791536789。
首轮 raw gasPrice `0x1331930`（20126000 wei）；35 个响应均 224 bytes 且 ABI 解码成功，响应原文保存在完整 JSONL。
首轮 gross-positive=0、model-positive=0、eligible-UNKNOWN=0；轨迹摘要为空。该样本不代表路线证伪或“0 净利/0 机会”。
费用分类：19 WETH quote 仅有 `MODEL_NET_NATIVE_GASUSED_RANGE`，ETH/USD 缺失使 USD 净值 UNKNOWN，且不 eligible；16 USDG quote 为 `UNKNOWN_GAS_USED_MODEL`，且 ETH/USD、USDG/USD 均无来源，USD model net UNKNOWN。
首轮完整原始 JSONL：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/l2-T001-final/first-loop-shadow_observations.jsonl`（73821 bytes，SHA256 `6caab25d1082b5af745c1391383193de3d7c9999cfdebf69834f08fcd8d09fa6`）；heartbeat 快照 SHA256 `cb817398396a8b9bebe1afef1e836d1cb2ad487461ea832b2bd95e6091ff897d`。
容量估算：首轮 73,821 bytes、约180s；12h 约240轮、约17.7MB，低于256MiB；以持续实测字节数/磁盘守卫为准。
检查命令：`ssh -i ~/.ssh/aws-rh.pem ubuntu@3.18.104.246 'ps -p 3666539 -o pid=,etime=,args=; cat /home/ubuntu/ohio_research/liq-l2-T001-a0489f4a/data/run-final-d2696500b029031494a7aa4cc453910d623d9701/heartbeat.json; stat -c "%n %s bytes" /home/ubuntu/ohio_research/liq-l2-T001-a0489f4a/data/run-final-d2696500b029031494a7aa4cc453910d623d9701/shadow_observations.jsonl'`。
12h 尚未完成；按心跳采样与截止检查，结果未成熟前不得据 0-positive 宣称无机会。补充成本证据需有 ETH/USD、USDG/USD 及实际 gas-used 来源；不以硬编码补齐。
09:58:45Z父独立SSH再核：PID3666539存活，loops_completed=16，RPC628/429=0，日志1185406bytes、disk_guard=false；12h未完成，不据当前0-positive作路线证伪。

- 父11:15:02Z独立SSH健康抽查：PID3666539alive、41轮完成/1543RPC/429=0、raw约3MB，详细原始快照与SHA见T001/l2-shadow-REPORT.md；12h未完，不推断净利或路线证伪。
