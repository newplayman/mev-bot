unattended, do not ask Proceed. 禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/覆盖重建；产物只追加到唯一新路径。临时目录仅 mkdtemp 或 Rust keep/into_path 保留。禁止宽 ps/args/cmdline/environ；仅已知 PID 安全字段。不读 secrets/凭据、不改 AGENTS、不签名/发送/部署/开 LIVE/移STOP、不改生产、不SSH节点18.191.158.48/碰~/rh。
你是三级 agy gemini-3.8-flash-high。LC-CONNECTION-STATE-REPAIR-R2，18min，首轮独立审查发现质量失败升high（非断连、非第三轮）。基准bb883ae5，原独立审计WT wt-liq-lc-connection-state-audit-r1-20261014T111319Z；原审计24PASS不构成生产放行。
二级真实反例 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/acceptance-current-20261014T115014Z/counterexamples.json， tools/host_budget_state_machine.py detect_ban_signal('{"status":403}')/status_code401/单引号400均None；违反任何4xx永久STOP。只修4xx/错误来源分类与保持hostledger不变，不改资金代码；零RPC/feed/SSH/生产。
1. 结构化或标准日志HTTP4xx 400..499与CF挑战准确检出；整数显式HTTP状态参数与异常文本有明确入口，JSON带引号status/status_code、HTTP/2、429、1010/1015/1020等拒；避免tx/hash/端口含403数字误判。常规应用ValueError/KeyError/auth/schema不算网络30s。
2. 将检测结果明确接入受控调用接口的record_ban/永久拒绝；调用前后的账本状态原件验证，不能只是正则单测。禁止 clear_ban 自动调用，不动用户生产ledger。
3. 全机硬6/软4/单官方lease、相同timestamp不去重、首败30仅一次/后>=300、重启/旧ledger/回拨/badshape保守failclosed全部回归。实际runner与legacyfe7迁移兼容若尚未接线写UNKNOWN，禁止宣称DEPLOY_READY。
4. 若旧测试临时清理自动删除机械keep后复跑；独立新路径持久留存，不删任何artifact。
交REPORT-LC-CONNECTION-STATE-REPAIR-R2.md、sourceSHA、测试原stdout/exit、独立counter一览、需生产接线的代码位置清单。提交自身精确文件，无部署。两轮仍partial即冻结，不做第三轮。
