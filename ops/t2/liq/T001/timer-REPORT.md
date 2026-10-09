[BLOCKED] T001 timer：本地时序修复已提交；Ohio旧C2窗口仍运行，验收未通过
分支 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l1-timer`，`liq/l1-timer`；HEAD `78f931c10947668e17125cef849afa567b5cbda7`，`git status --short --branch`=`## liq/l1-timer`。
本提交修复父审查的due时签名：在due前25s准备/签名；nonce数组空时按同一quote blockHash只读取临时signer nonce；执行前复查LIVE_STOP、quote≤60s和max lateness，记录would_dispatch时间，再仅作eth_call；广播仍禁用，raw签名只留内存。
验证：`python3 -m pytest -p no:cacheprovider -q tests/test_liq_wsnet_timer.py tests/test_liq_wsnet_window_audit.py` → `40 passed in 0.21s`，exit 0；日志 `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/l1-timer-prep-before-due-20261009T0932.log` SHA256 `3197a1935b8245f7cfae92de55c15d7669434f598d248c9f7efe8952b291427d`；`git diff --check`通过。
关键测试：`test_prepares_intent_before_due_with_rpc_nonce_when_adapter_nonce_array_empty`；`test_due_time_simulation_rechecks_live_stop_and_quote_age_before_eth_call`；旧 `test_quote_expiring_during_rpc_verification_is_rejected_before_signing`。
旧Ohio包未覆盖、未重启：run-start `2026-10-09T09:18:58Z`，timer PID 3669279 / adapter 3669278 / coordinator 3669268；6h最早结束15:18:58Z。上次观察09:21:24Z为events=0、adapter RPC=0、pending prediction intents=3（不能算链上事件）；未证明C2。运行代码晚到due才签且nonce数组为空，不能作为定时签名验收；本地新commit需父review后另行受控部署并重开6h。
时钟：Ohio主机chrony/timedatectl显示NTP同步，但chain-relative clock offset未校准（UNKNOWN/CALIBRATION_PENDING）。最终窗口需≥6h、≥3真实窗口内链上事件、严格prior prediction与签名intent/dispatch时间线、零广播及reviewed clock calibration；样本不够不通过。
只读smoke：官方RPC经透明UA可用；实际eth_call raw `0x`，void ABI归类`EXECUTION_NO_REVERT_OUTCOME_UNKNOWN`，不代表清算成功。请求总数曾为27，比24上限多3，已报告父；未广播。USDG模型只作paper估值，真实USD净利/预算仍UNKNOWN。
Ohio隔离：当前活动目录为`/home/ubuntu/ohio_research/liq-l1-T001-final/minimal-final`；旧宽目录保留，曾复制config目录，未检查其配置值且无证据证明包含secret；当前程序只用minimal-final。Mirror读T8 PID24301原始源，不改源。
合约最终runtime父定版commit `060d0fd4`；仅作eth_call override，Morpho结算路径未由本线证明。C3由他线处理。
历史硬线记录：本任务曾误用Delete File两次后重建仅本任务新建的`tools/liq_wsnet/timer.py`与`bot/liq_wsnet/cli.py`；重建SHA分别`a6159825d61126f364e9fe48573ebe465d9a246d50eebdf550fe87ce7d73b81b`、`d58aea9659821242f85d25183970b3a5d1bc7e9e482e3b4e520924ec9e903c72`，均核实存在。曾误workdir改父README/OHIO文件，后原位恢复HEAD内容；恢复前无before hash证据，不能证明覆盖前内容，父工作树整体clean不作声称。
C2/C3当前结论：NOT_PASSED / NOT_RUN；真钱、密钥读取、eth_send/broadcast均未发生。禁止用旧进程或合成事件宣称C2通过。
