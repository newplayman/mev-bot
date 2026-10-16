[ESCALATE] T328 共享限速状态格式冲突：0RPC混写源证据与最小修复方案
- 实盘S0 PID3696337脚本/home/ubuntu/base/c112/repo/tools/base_liq/research/s0_pipeline.py，SHA6cf0bb5b…；loop现网62757919…（不是当前候选8207014b）。报价客户端route_quote_producer.py SHA55fe6dc4… request:180调用host_rpc_guard.acquire；watchlist同模块也调用acquire。
- 现网host_rpc_guard.py完整SHA2b9ac37d2977e5275ce2cb90de2e0ae351f476758f2f8194ccbdea39eb34b14e，与本地冻结源字节同；DEFAULT_NATIVE_RATE_PATH:33=/tmp/c112_host_rate_limiter.json；dispatch_shared_rpc:578同.lock下读取canonical，:710–718更新派发时间后os.replace只写canonical，不写journal。pause_shared_rpc_endpoint:424也只写canonical；缺坏/NaN/负数明确拒，不是无闸写入。
- 冻结paid transport9c25d4f9… DrpcFreeRateLimiter也只更新canonical；新gen d6bd5c4c HostRateLimiter.wait_and_dispatch却调用_load_latest_snapshot强制canonical等于journal末行，并通过_append_snapshot产生journal。合法共存写法即能造成永久不等，不能靠清日志/改时间修。
- 已知实际限速文件没有改路径；环境override是否存在未读environ，因此S0具体每次动态写入归属UNKNOWN，但源调用/默认路径/共享文件持续变更已证。不会为归因改生产或连新RPC。
- 现场canonical SHA5f2bc699…/336B，journal SHA93d50305…/320B，末行只两派发时间字段不同、pause表同。原件REPORT-T326目录JOURNAL-DIAG.stdout.json。后验读取后文件继续正常被现有writer更新是允许的生产事实，非root“修复”。
- 本地语义副本(不是原始字节重放)用两冻结真实函数验证：gen._load_latest_snapshot拒DIVERGED；paid transport._read_and_validate_state接受同一canonical并完整保留pause；坏JSON、NaN pause、负last_dispatch三例均RuntimeError拒。实际exit0，模块全SHA绑定，0RPC/密钥/生产写。原件 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t328-state-contract-proof-mp18b0r7。
- 建议A（待一级批后才派码）：仅gen HostRateLimiter对这个共享主机文件改用已冻结transport._read_and_validate_state(state_file,time.time())读取canonical（lazy import+替换约2–4行），同一/tmp文件、同.lock、全部延迟/暂停/CU/帽不变；运行态cursor/heartbeat/gate的_snapshot严格一致性保持。journal保留作审计，不再对合法混写共享文件要求双写一致；不改S0/paid模块/真实共享状态，也不另建空文件。
- 准入测试（通过才报新包）：真实S0 dispatch_shared_rpc + paid limiter +新gen三方在OUT副本交错写至少3次；原有暂停不丢、dispatch不抢跑、坏文件/NaN/负数拒；非作者high核≥3raw；目标0RPC预检必须先调用同一共享读取函数，不能只load WATCH。
- 新START只在一级确认源码后重新绑定新gen SHA与当前cursor/gaps快照52669902/10及原账；旧已耗起跑包不直接重用。WATCH仍d356e0c2。source/config/argv新包提交一级审，未获批不再启动。未实施本方案、不自写业务修复。
2026-10-16T05:51:51.226856+00:00
