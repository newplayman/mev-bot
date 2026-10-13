unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C014/C018 ada0d904 Rust验收补证（一级06:16Z指令，依据PROTOCOL §5算力规则）

执行器agy gemini-3.8-flash-medium（首次medium）；截止07:45Z，不另派代理/升档。工作树 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-live-coverage-offline-20261013，自有分支liq/live-coverage-offline-20261013，基准ada0d904b66a35614cec4b27b48b0abda9c32fcd，前luna已退出；交付 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/live-coverage-amd-verify-20261013。
只读原报告live-coverage-offline-20261013/REPORT-LIVE-COVERAGE-OFFLINE.md：代码已做，U26D无cc/libc，Rust一项都未通过。syntax/rustfmt不是功能证据。不要继续折腾U26D/安装工具。
来源是**一级06:16Z指令**，依据PROTOCOL §5算力规则，在amd-mi50（ssh d3-111-claude）跑本项离线Rust测试nice10；不是用户本人授权，也不解除用户安全硬线。此任务不授权其他新研究作业/停进程。只在专属新目录~/mev-research/liq/live-coverage-ada0d904-verify-20261013写源码/target/log；不碰~/rh、节点服务/其他目录，不在18.191.158.48跑代码agent。
1. git确认基准与clean，审查本提交涉及rh_quote/rh_replay/rh_engine/rh_tri及其Cargo path依赖，按闭包打包**源码**到amd专属目录（不把全仓库out/target/密钥/env打包）。用已装cargo/cc；不装工具。若已有相关cargo缓存可只读复用，但target写本任务目录。
2. RPC新鲜度只读闸：eth_syncing=false、最新块距今≤10s，否则暂停并报告。测试本身只离线fake-RPC，无feed/RPC/主程序启动，不签名发送。
3. nice10，CARGO_BUILD_JOBS=2，≤8线程，单作业≤4GiB/合计≤8GiB；可用ulimit -v 4194304限制子进程虚拟内存，targeted ps只本测试PID，不ps aux/打印args或环境值；不修改systemd/cron/账号/路由/iptables/oom_score_adj。
4. 跑C018 dynfee hooks、相关prescreen/two_leg回归、pair Pipeline实际fee-context假RPC集成测试、TriContext/graph/size/quote股票双lane和手续费stale/缺失/错误/不可信hook/PoolKey mismatch；按确切test名字与cargo --manifest-path路径输出。不要只跑一个旧测试就宣布实时覆盖完成。
5. 若新代码编译/功能失败，可在自有工作树小范围修本提交的发现/状态/报价代码和测试，重新核依赖，绝不改sender/signer/nonce/资金或其他分支。记录原失败/实际diff/新commit，不掩盖未验证项。无需改造基线数学或删失败测试。
6. 确认两个白名单/权限0x2080、block/state/fee/方向绑定；stock include/exclude确实走RuntimeWatchlist→发现图→prescreen/quote，V2 factory fee UNKNOWN仍fail-closed。TOML示例不是auto-loaded要明确，不能把shadow config当部署授权。
交REPORT-LIVE-COVERAGE-AMD-VERIFY.md≤35行：基准/修复commit、git status/SHA、原始cargo日志与退出码、实际测试数、是否包含engine/pipeline实际路径、资源峰值/未证限制。先贴失败再贴修复重跑；只有真实命令PASS才声称通过。只add自有明确文件，英文commit；不push、不删除/reset/forcepush。
Do NOT use run_in_background / background shells; run foreground finish。临时/缓存本地只外置盘，Mac<300MB。agy不可用[ESCALATE]，不自行回退codex；不部署/激活/资金/私钥/RH_LIVE_ARMED/LIVE_STOP。
