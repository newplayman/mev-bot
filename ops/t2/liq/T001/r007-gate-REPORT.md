[DONE] R007 条件触发门已提交，生产状态保持 NOT_READY。
代码提交：27164212af1607d03236f5f16892d26d64dae6f5（分支 liq/r007-gate）。
工作树：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r007-gate。
T8 实样：predictions.jsonl 637 行，101 行含 market 根级 usd_flip_at_S0，正值 0；本快照无可激活 flip。
T8 top 实际 kind 取样仅 ok/缺失；原脚本 interest_or_drift 映射到 bot interest_tick，另识别 oracle_step_S0。
S0 门要求根级 usd_flip_at_S0>0、候选 kind=oracle_step_S0 且 T=S0；不把 n_flip 或候选金额作额外门。
Drift 要求新鲜来源、T 在 (now, now+600]；坏字段、失鲜、过去/远期 T 均休眠。
门已接入连续 runner 候选、preflight/签名前、dispatch 网络发送前；旧 source 更新可取消已准备但未发事件并释放保留。
仅已预签事件可在其冻结计划最大 offset +250ms 内结束；不允许 T 后新建 attempt 或重签。
结束窗口从 L1 已绑定 attempt_plan 推导，不增加 manifest 字段，旧 C3 manifest schema/启动命令兼容。
保留 STOP、审批、nonce、预算、clock、quote、route 检查及 opener 后 UNKNOWN 锁定纪律。
复核：operator 原有 SendWindowCancelled/取消释放和 UNKNOWN reservation 测试仍纳入下列测试集。
测试：pytest -p no:cacheprovider -q tests/test_liq_wsnet_continuous_runner.py tests/test_liq_wsnet_timer.py tests/test_liq_wsnet_operator.py tests/test_liq_wsnet_operator_cli.py tests/test_liq_wsnet_continuous_launch.py
实测输出：102 passed in 6.89s；git diff --check 通过。
T8 样本 SHA256：3c883f0772120a085c1811933d82034f753c242e51692a22be53beef5df4c44a。
git status --short（报告提交前）：空；无远端、SSH、RPC/feed、真实 key 或发送操作。
