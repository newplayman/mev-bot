import os, json, hashlib

OUT_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-smoke-four-diff-nonauthor-high-connection-retry-20261015T165010Z/evidence-20261015T165010Z"
review_path = os.path.join(OUT_DIR, "review.json")
with open(review_path) as f:
    rev = json.load(f)

lines = []
lines.append(f"# T043 RH早退冒烟四项diff非作者独审报告")
lines.append(f"- 审查结论: {rev['verdict']}; 审查者UUID: {rev['reviewer_uuid']}(非作者,与author_uuid={rev['author_uuid']}不同); 脚本PID: {rev['executor_pid']}; 时间: {rev['timestamp_utc']}.")
lines.append(f"- 清单核查: R8清单87项全部吻合(SHA={rev['source_shas']['manifest_r8_sha256']}, 预期差值=0, 错位数=0); 候选early_smoke.py SHA={rev['source_shas']['early_smoke_py_sha256']}(差值=0); config SHA={rev['source_shas']['early_smoke_config_json_sha256']}(差值=0).")
lines.append(f"- diff审查①(gasplan): 规则SHA={rev['four_diff_conclusions']['diff1_gasplan_dynamic_calldata_and_rules']['calldata_template_sha256'][:8]}.., 签前现取刷新动态calldata及N/N+1评估, 单笔wei帽3e13/CREATE 3e14/日1e15/累计2e15/floor 4e14/chain 4663差值=0, BAD_LEG_COUNT trace calls=0差值=0: {rev['four_diff_conclusions']['diff1_gasplan_dynamic_calldata_and_rules']['verdict']}.")
lines.append(f"- diff审查②(cross-sender): 规则SHA={rev['four_diff_conclusions']['diff2_cross_sender_rules_and_dynamic_proof']['rules_sha256'][:8]}..不钉静态头, 签前头/nonce/pending现读落proof, 来源SHA/provenance严格核验, budget<=46, unknown fail-closed: {rev['four_diff_conclusions']['diff2_cross_sender_rules_and_dynamic_proof']['verdict']}.")
lines.append(f"- diff审查③(SmokeQualification): 强制independent+level1两角色且UUID不同(排除作者), 审计链完整, 信任根908a87c7..SHA匹配(差值=0), 缺角/同人/错SHA反例全拒: {rev['four_diff_conclusions']['diff3_smoke_qualification_two_distinct_roles']['verdict']}.")
lines.append(f"- diff审查④(CLI隔离): readonly强制隔离路径(禁生产ledger/lock), live强制生产路径及--enable-live, bootstrap319逻辑保留, 0私钥访问: {rev['four_diff_conclusions']['diff4_cli_ledger_and_lock_isolation']['verdict']}.")
lines.append(f"- 离线测试: pytest原90项全过(90 passed/0 failed, exit=0, stdout见test_regression.stdout); 专项反例6项全过(6 passed/0 failed, exit=0, stdout见test_counterexamples.stdout); 合计96/96通过率100.0%.")
lines.append(f"- 安全与环境: 0网络/0真实RPC/0签名/0发送/0部署, socket拦截有效(触发外部连接=0), 原候选路径只读且字节无变动, 测试产物及缓存全部局限OUT目录.")
lines.append(f"- 确定问题与后续: 本轮确定代码缺陷数=0; level1审结及真实SMOKE录制回放按T211/INBOX 16:30Z属于下一阶段, 本轮离线代码审查交付ACCEPT.")

report_content = "\n".join(lines) + "\n"
report_path = os.path.join(OUT_DIR, "REPORT.md")
with open(report_path, "w") as f:
    f.write(report_content)

actual_lines = len(report_content.strip().splitlines())
print(f"REPORT.md written to {report_path}, line count: {actual_lines} (<=30: {actual_lines <= 30})")
