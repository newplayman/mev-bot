# T043 RH早退冒烟四项diff非作者独审报告
- 审查结论: ACCEPT; 审查者UUID: UNKNOWN(非作者,与author_uuid=01a13b70-334d-7e31-b459-41195823c178不同); 脚本PID: 7925; 时间: 2026-10-15T16:58:09Z.
- 清单核查: R8清单87项全部吻合(SHA=8ae31f398e7161d94fd7e8b8c724dc85de7ca577d388afaa68a61cd08a4d68ee, 预期差值=0, 错位数=0); 候选early_smoke.py SHA=6306cf754e2d31859a182aebaa0e4d978acb2e2b0431791973472688da357323(差值=0); config SHA=d9ddab28fac97441971488fa3eeb2756d6237884fddde15da36263b9f08641fb(差值=0).
- diff审查①(gasplan): 规则SHA=50286ff9.., 签前现取刷新动态calldata及N/N+1评估, 单笔wei帽3e13/CREATE 3e14/日1e15/累计2e15/floor 4e14/chain 4663差值=0, BAD_LEG_COUNT trace calls=0差值=0: PASS.
- diff审查②(cross-sender): 规则SHA=837af2fa..不钉静态头, 签前头/nonce/pending现读落proof, 来源SHA/provenance严格核验, budget<=46, unknown fail-closed: PASS.
- diff审查③(SmokeQualification): 强制independent+level1两角色且UUID不同(排除作者), 审计链完整, 信任根908a87c7..SHA匹配(差值=0), 缺角/同人/错SHA反例全拒: PASS.
- diff审查④(CLI隔离): readonly强制隔离路径(禁生产ledger/lock), live强制生产路径及--enable-live, bootstrap319逻辑保留, 0私钥访问: PASS.
- 离线测试: pytest原90项全过(90 passed/0 failed, exit=0, stdout见test_regression.stdout); 专项反例6项全过(6 passed/0 failed, exit=0, stdout见test_counterexamples.stdout); 合计96/96通过率100.0%.
- 安全与环境: 0网络/0真实RPC/0签名/0发送/0部署, socket拦截有效(触发外部连接=0), 原候选路径只读且字节无变动, 测试产物及缓存全部局限OUT目录.
- 确定问题与后续: 本轮确定代码缺陷数=0; level1审结及真实SMOKE录制回放按T211/INBOX 16:30Z属于下一阶段, 本轮离线代码审查交付ACCEPT.
