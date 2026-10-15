[ESCALATE] T137 A两质量轮PARTIAL收口；新差异独立数接受/完整准入拒，三行残余review稿交一级。

时间 2026-10-15T00:43:15.029780+00:00。83342实exit0，stdout.log/exit_code.txt/RESULT/probe与clocktrace齐。源码8b4与e58dbc匹配，probe禁删无命中；root不重放。
- 原超龄3s、event超时、missing/NaN/回退deadline等8个期望状态吻合；原条件下剩余期限修正接受，不升级四验。
- 聚合调用mono101→108=7s，wall1700000001→1700000002=1s，真实method仍PASS；旧monoRTT<=6条款被移除，未满足保留原闸。顶层overall PASS计算条件包含“观察到漏拒”，不能作sender ACCEPT。
- 消费边界case只直接调用_s1_require_evidence_deadline，附静态callsite，未执行完整_submit_fast；不能称完整发送路径PASS。普通case aggregate_rtt_s含本地后处理，非纯网络RTT，文字口径已拒。
- smoke组合兼容阻断只有source字符串/static逻辑，未实测CLI组合可达，保留UNKNOWN；条件建议对齐原非smoke fresh范围，不能据此宣称生产受影响或另开风险例外。
- 原件OUT s1-a-deadline-delta-independent-ei06kioj/ROOT-PARTIAL-VERDICT.json。A首、二质量轮部分接受收口，不继续第三相同scope钱码/全审。
- 新3行未应用patch草稿 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-a-three-line-residual-draft-qowk2daz/PROPOSED.patch，恢复monoRTT并对齐两个消费guard；5行裁决ops/t2/cgen/S1-A-RESIDUAL-RULINGS-NEEDED.md。一级裁新残余scope后才交原luna，当前无新money写入。
- 立即新scope agy medium87241/guard87239/wake87240实际在跑，OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-readonly-fullpath-budget-th8tyc1i，只核真实源码全路径readonly请求budget和输入依赖，7min/0RPC/不生产；不把末读2请求冒称完整<=24。
R5仍209/300余91、一级dry24未用；新机真crashstate/HB-gap配置缺及observer停阻断保留。20%节流/无新Codex/本线1agy不占RH；无key/签发/生产变更。双通道本轮再次及时接收。
