[DONE] G1④首medium831已验并拒收，未合入/部署；升high第二质量轮，重基准已验S0版本。

实际UTC 2026-10-13T22:13:57Z。WTb2a0df4b；原报告10专题/12候选/32pricer/17研究仅模型摘要，独立stdout/exit/manifest缺。根禁删替身复跑10 tests/0fail/error/skip/58.64MiB，仍三实际反例失败：
1 同一candidate_loop fixture关闭ledger产1候选，开启产0候选/registry_unapproved；logger新增filter作用违反只观察不改变策略。read_registry返回{'markets':list}，registry.get(mid)得到None，已审5市场被假标未审，不能以此阻断S0输出。
2 HFEvaluationLedger构造接受坏'{broken' JSON，_load_existing_ids吞错后继续append；坏账/权限/截断不能当有效全量，不能略损行伪覆盖。IN_PROGRESS同record_id先写UNKNOWN后最终可能永远被seen吞掉，须真入口重启/状态升级验证。
3 缺collateral字段被compute_current_state_hf默认0，实际counter得到HF0.0，应UNKNOWN；独立math.ceil浮点公式未复用既有Morpho virtual资产/份额/schema，不能当真实stateHF。旧B0与currentblock来源不得混。
4 交付test KeepDir.clean含p.unlink/shutil.rmtree，违反禁删要求，禁止原样执行。根实际测试先替换clean为持久UUID/不删除，未执行这些分支；是否首agent已删其fixture缺单独事件证据，不能反写为已证明0删除。R2要求先清除该测试行为、每次新fixture或rename保留。

high21343/guard21339，23Z，首次质量失败可升档；新独立WT wt-gen-g1-hf-evaluation-r2-20261013@a1fd3663。R1原WT/diff保留，helper/test仅复制供修，不能先跑cleanup；按已验S0 candidate/watcher为基准重新最小hook，勿覆盖当前watchalive修复。只local/mock，无RPC/生产/S1/监控241/新策略改动；ledger失败的failclosed例外仍有效。

实际反例/安全复跑 DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g1-hf-evaluation-20261013/parent-review：counterexamples.py/json、counter_candidate_invariance.py/candidate-invariance.json、run_safe_suite.py/safe-suite.stdout/exit/audit；5/5样例是synthetic，不计G1生产PASS。第二轮后不足部分接受，不第三。
