[DONE] T001 C3离线准备阶段一（资金启动 NOT_READY）
按 `C3-READINESS-SPEC.md` 和 `live-trading-gate/SKILL.md` 完成只读盘点与独立离线组件；技能不授予实盘权限。
worktree `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l1-c3`，分支 `liq/l1-c3`；base `a01c1a61103b1f00030df910a379fa5b62c68519`，commit `ce2ff9fbec89c4b4c691397968694580671a0b3f`；提交后 `git status --short --branch` 为 `## liq/l1-c3`（clean）。
新增 `bot/liq_wsnet/cashflow.py` 与独立测试 `tests/test_liq_wsnet_cashflow.py`；SHA256：cashflow `cecb02bf6bf801b4277428b0d49ac53e84d9e852d7ae8faac86b32791fda15b2`，tests `5471c85d5161afdef9348db40a5ef9ce731a33105a048edf2c7cbc3a94bec74c`。
功能只依据交易hash/区块号匹配的included receipt与匹配的CandidateAttempted证据分类；缺失/不匹配为UNKNOWN，revert receipt为FAIL，receipt成功但候选证据缺失仍UNKNOWN。gas仅从receipt得wei；实际fee/gross/net USD始终不补零。token流和receipt原始证据保留；模型/上报值单列，不能作实得。
验证：`PYTHONDONTWRITEBYTECODE=1 pytest -p no:cacheprovider -q tests/test_liq_wsnet_cashflow.py tests/test_liq_wsnet_timer.py::test_real_liquidate_abi_builder_and_signed_intent_preflight` → `4 passed in 0.19s`。ABI测试用Account.create内存临时账户，不读写用户key。
--real拒绝实测（只给未使用的假路径，无key文件访问）：退出码2，输出 `NOT_RUN: real mode is disabled pending user authorization; no key was opened`。源码 `cli.py:279-285` 在打开key/RPC前硬拒绝；`safety.broadcast` `:168-170` 恒拒绝，当前真正发送器不存在。
一行安全探针（NOT_READY拒绝验证，不是启动命令）：`python3 -m bot.liq_wsnet.cli --real --key-file /never-read/reference-only --predictions /unused/predictions.jsonl --events /unused/events.jsonl --heartbeat /unused/heartbeat.jsonl --guard-state /unused/guard.json`。
工程缺口：既有 `bot/liq_wsnet/audit.py:36-50` 仍将missing fee/gross当0；因C2 timer agent正在改其文件，本次只交独立现金流模块，需后续集成后再复验。实际部署owner、executor、地址、nonce、余额、部署gas及constructor参数均未知；未生成真钱部署/充值/启动命令。C2 Ohio 6h及真实receipt尚未完成；本批RPC=0、SSH=0、广播=0、真实key读取=0。
C3离线规格/命令草稿目标 ETA：2026-10-09 10:30Z。最终部署/充值/启动命令维持 NOT_READY，须等C1/C2验收与一级批准；本报告不表示用户已授权真实启动。
