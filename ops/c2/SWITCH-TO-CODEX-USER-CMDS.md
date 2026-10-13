# 二级切换到 codex gpt-6.1-sol —— 用户在 Mac 终端执行（一级拟，2026-10-13 ~05:35Z）

三个 Claude 二级都已写好交接、守护已独立运行，可以直接切换。逐行执行（每行 = 关掉旧 Claude 会话 + 用 codex 启动同名会话）：

```bash
tmux kill-session -t c2-liq; "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/bin/c2" up liq
tmux kill-session -t c2-gen; "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/bin/c2" up gen
tmux kill-session -t c2-nevm; "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/bin/c2" up nevm
```

- 每行成功会打印 `launched c2-<线> (gpt-6.1-sol/<high|medium>)`。
- 不影响 t2-liq / t2-c112（真实交易窗口），v4 探针授权照常贴 t2-liq。
- 执行完告诉一级，一级会 peek 三个窗口确认已按交接接续。
