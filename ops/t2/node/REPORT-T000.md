[DONE] T-000

# t2-node 接手对账

核验时间：2026-10-07 11:20:48Z（UTC）。角色环境 `T2_NAME=node`。已通读 PROTOCOL、ROLE 和 NODE_TO_CODEX 交接（含 §8 追加）。本标签表示接手对账已完成，不表示 int4 或 P4 已验收通过。

## 结论与差异（先列出，未修复）

- 交接 §2/§3 的 int4 `4bde0d60`、60270 在途状态已经过时；实际本地和 origin 均为 `2e3bb64750197502f4a4e3c5f42a763f0823d634`，与 §8 最新追加一致。工作区干净。
- 60270 已结束，交付报告和原日志均存在；日志末尾称“未推送”是执行器结束时状态，当前远端已推送，与 §8 一致。
- JF 未关闭：交付报告记录全套失败，单独 3 次为 2 pass / 1 fail（101）。尚未诊断、修复或复跑 20 次；等待 INBOX。
- LIVE_STOP **未独立核实**。交接称在位，但核验路径位于用户硬线禁止触碰的 `~/rh`；本轮未访问该目录，不能把历史声明记作当前证据。
- 环境 `TMPDIR` 指向外置盘，但 `CARGO_TARGET_DIR` 当前未设置，与协议“已配置”描述不符。本轮未构建；后续本机测试必须显式指定外置盘 target，节点构建按角色卡固定 `/data/hotpath_target`。
- 实测节点根卷可用 27G，符合交接约 27G，超过 25G 关注线和 15G 底线；本线 rh-engine/rh-ctl-harness 进程为空。

## 证据路径

- 本轮命令及退出码：`ops/t2/node/T000_EVIDENCE.log`。
- 交付报告：`ops/rusthot/INT4_FINAL_VALIDATION_CN.md`。
- 原执行日志：交接 §3 所列 scratchpad 中 `codex_int4_final.log`（末尾答复摘录存入本轮证据）。原日志读取，没有在主盘新增文件。
- 工作树：`../wt-p4int4`，分支 `r20/rust-p4-int4`；代码仓库 `../mev-bot`。artifacts 目录不是 Git 仓库，初次在此查询失败后已改为明确仓库路径。

## 分支核对

已实际执行 `git fetch origin`，exit 0。

| 分支 | 本地 tip | origin tip | 对账 |
|---|---|---|---|
| r20/rust-p4-int3 | 530020ad | 530020ad | §2 一致 |
| r20/rust-p4-preclose | 3211cf86 | 3211cf86 | §2 一致 |
| r20/rust-live-enable | 3b680a29 | 3b680a29 | §2 一致 |
| r20/rust-joint-mocklive | 457e7102 | 457e7102 | §2 一致 |
| r20/rust-p4-lfix-t | 90e712c0 | 90e712c0 | §2 一致 |
| r20/rust-p4-int4 | 2e3bb647 | 2e3bb647 | §8 一致 |
| r20/hotpath-bridge-fix7 | 355bf057 | 355bf057 | §2 一致 |
| r20/rust-dedup-bprime | 5c8afae2 | 未在本轮查询远端 | 本地与 §2 一致 |

## 实际输出摘录与核验边界

```text
git cat-file -e 2e3bb647^{commit}: exit 0
git status --porcelain=v1: 无输出，exit 0
ps -p 60270: 无输出，exit 1（该 PID 不存在）
节点 ps -C rh-engine,rh-ctl-harness: 仅表头，无进程
/dev/root  48G  22G  27G  45% /
```

`0a4596a3..HEAD` 实际 diff 仅 4 文件：`rh_engine/src/lib.rs`、`live_e2e_test.rs`、`tax_guard.rs`、`rh_engine/tests/test_live_armed.rs`，293 insertions / 53 deletions；`rh_replay/rh_core/rh_quote` diff 为空，exit 0。早期 §3“仅 tax_guard 与测试”描述不完全准确，§8“未改 replay/core/quote”吻合。历史节点闸门未在本轮复跑。

测试名实际存在：`rh_engine/tests/joint_bridge_e2e.rs:662`（JF）、`rh_engine/src/tax_guard.rs:173`（缺时间戳）、`:214`（空缓存）。交付报告包含 12 项矩阵和 JF 失败摘录；本轮仅完成接手核对，未重跑 Cargo 测试，未对执行器全部 PASS 声明作最终验收。

## 未决与待批（攒批）

- [NEED-APPROVAL] 若需当前 LIVE_STOP 独立证据，须用户在本 tmux 明确允许对该路径作只读存在性核验；依据用户安全硬线“不碰节点 ~/rh”。也可由用户提供当前核验输出。本轮不请求或执行该动作。
- JF 稳定性仍是 P4 工程阻塞项；后续任务按 INBOX 下发。本轮不派三级、不修代码、不推送、不启动节点引擎或 bridge，不执行 RPC 闸门。

## 收尾

状态板 B 节追加 t2-node 接手行。完成后停下，等待 INBOX 指令。
