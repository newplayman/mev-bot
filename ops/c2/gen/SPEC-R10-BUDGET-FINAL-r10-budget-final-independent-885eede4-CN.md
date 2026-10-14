unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
默认 agy gemini-3.8-flash-medium，已冻结budget-mode最终独立审查；WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c112-r10-readonly-physical-boundary；final commit 9ed4bc2c61d34bf0a1b1c3272a030162993049b2，OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/r10-budget-final-independent-885eede4，FINAL_READY已给实际3pins/fullraw/5counter/8矩阵。
只读源码/测试/本地raw，不改源/测试/git/其他目录，不SSH/HTTP/RPC/key/sign/send，不后台；只OUT新文件open x，mkdtemp留存，内存<300MB，8分钟内交付。
用户12:55A明确send/dry模式：source对cee<=20(10+/10-)；对389全累计diff另列。send启动142/签时82，dry原文余164；R5300/HTTP1.15/5block/529stageguard/codehash/nonce/value/gas/calldata/target/fees不动。严格send_approved is True，字符串/数字不能进send预算，CLI唯一i-have-current-smoke-send-approval开关；readonly共享helper接收send_approved不是授权真钱，root真dry不含该flag。
先git/pins/clean/diff/AST防删，核182tests/OK与5counters原stdout；解析全量(R8|R10)_PHYSICAL_TRACE共8格（6签时lag4正例、2phase1.9正确failclosed），1.15共享lock/LAST_START、实最小gap>=1.05。不要只解析R10而漏6正例。181旧阶段不冒当182最终。
独立抽跑5预算测试，已用mkdtemp无真key：test_smoke_r7.SmokeR7CurrentPositionTests.test_r10_send_budget_at_192_allows_32_preflight_and_keeps_82、test_r10_cli_without_send_flag_selects_dry_mode_only、test_r9_cli_current_signal_ignores_stale_template_and_allows_exact_allowlisted_pausable；及test_sender.SmokeR5BudgetGateTests.test_81_remaining_refuses_actual_sender_sign_and_send /test_82_remaining_allows_actual_sender_sign_and_send。不要再重复180秒全套。send192实际mockCLI32request预飞->160、dry192同路径29th拒不能PASS、141startup拒、81sign拒、无flag不send。看函数注入RPC也不能绕过签时82。打印实际计数/结果，不字面量伪零。
产REPORT.md/RESULT.json/抽测stdout+exit+SHA，结论可ACCEPT_OFFLINE/REJECT。真实dry尚未跑UNKNOWN；一级13:00要求真实late-signal后lag>=4先ESCALATE再出原文，mocklag4不当钱运行PASS。此次13:31Z前，负结论可接受，不改源，不处理任何旧R9registry消息。
