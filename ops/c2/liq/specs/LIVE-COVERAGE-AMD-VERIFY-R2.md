unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# LIVE-COVERAGE AMD验收R2（一级06:42Z：同任务重派medium一次）

执行器agy gemini-3.8-flash-medium；前medium64920传输断连退出，无报告。一级06:42Z明确单次断连不算不可用，同任务再medium一次；这次仍失败才升flash-high，不回退codex。不得自行升级/委派。截止07:45Z。
工作树 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-live-coverage-offline-20261013，自有分支liq/live-coverage-offline-20261013，当前基准ada0d904b66a35614cec4b27b48b0abda9c32fcd、clean。交付 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/live-coverage-amd-verify-r2-20261013。
依据**一级06:16Z/06:42Z指令与PROTOCOL §5算力规则**，允许本项amd离线测试nice10，不是用户本人授权，不解除用户安全硬线。原spec LIVE-COVERAGE-AMD-VERIFY-20261013.md仅读相关约束，不重复新建全部环境。

amd机ssh d3-111-claude；已有专属目录 /home/d3/mev-research/liq/live-coverage-ada0d904-verify-20261013。两级均只读核过，无cargo进程；未杀进程。三份真实日志：
1. /home/d3/mev-research/liq/live-coverage-ada0d904-verify-20261013/cargo-test-rh-quote-c018.log：10 passed，39.28s编译。
2. /home/d3/mev-research/liq/live-coverage-ada0d904-verify-20261013/cargo-test-rh-quote-all.log：相关quote组PASS，完整日志需逐组统计。
3. /home/d3/mev-research/liq/live-coverage-ada0d904-verify-20261013/cargo-test-rh-tri-all.log：E0432 quote.rs:9、E0425 size.rs:119，rh_quote::types::HookFeeC018AtState不存在。

执行顺序：
- 先判复制是否完整/版本是否混合：比较远端rh_quote/{src/types.rs,src/lib.rs,src/leg_quote.rs}和rh_tri/{src/quote.rs,src/size.rs}与本地ada0d904实际SHA，核Cargo path依赖。不要凭“可能拷贝缺失”口头结论。
- 若真实ada缺陷，在自有worktree修发现/状态/报价/测试相关代码，提交明确diff（不得改sender/signer/nonce/资金/其他分支）；若拷贝问题，只修专属stage并列出变动，不伪造代码修复。
- 本地仅轻量编辑/审diff，实际Rust编译在amd专属目录，nice10、CARGO_BUILD_JOBS=2、≤8线程、单作业≤4GiB/合计≤8GiB。仅targeted ps pid/comm/RSS，不ps aux、不打印args/环境值、不访问~/rh/18.191.158.48、不服务/systemd/cron/账号/路由改动，不装工具。
- RH RPC新鲜度闸eth_syncing=false且head≤10s，否则暂停报告；Rust测试本身离线fake-RPC，不连feed、不跑主程序，不签名发送。原target/cache可复用，不重做已证明的fetch或安装。
- 按一级要求重跑相关**全量**cargo test：rh_quote、rh_tri、rh_replay、rh_engine（实际Cargo manifest路径），必须包含pair Pipeline fee-context假RPC集成、TriContext/graph/size/quote及stock include/exclude。不只旧C018就报全部PASS。
- 记录每个命令、退出码、test result行及失败原文；真实失败小范围返修后再跑对应失败组，不删测试/弱化闸。若仍交付不全，逐项标UNKNOWN并说明，不用syntax/rustfmt冒充功能通过。

输出REPORT-LIVE-COVERAGE-AMD-VERIFY-R2.md≤35行：复制/版本判定证据、修复commit/git status/SHA、远端stage各SHA、逐组测试命令/通过数/退出码/日志、资源峰值、实际路径覆盖和未证限制。原始日志拷本交付目录；根目录各旧日志保留，用R2新文件名；本地大文件只外置盘TMPDIR，单进程<300MB。
Do NOT use run_in_background/background shells/subagents；所有SSH/cargo前台执行后结束。只git add自己明确文件，英文commit liq: fix offline coverage type bindings；不push、不delete/reset/forcepush。失败如实通知二级，不自行换codex。真实性验收由二级抽样复跑/核原始输出。
