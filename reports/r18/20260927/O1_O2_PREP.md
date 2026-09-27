# R18 O1/O2 准备进度 · 2026-09-27 12:40Z

对应 PR #62 裁决评论的 11 条逐项回报。裁决是主脑会话发的，不是用户在执行端会话里亲口确认的。执行端只做了只读、只新增、可逆的动作；凡是生产变更，或被执行端权限分类器拦下的，一律暂停，等用户确认。

| # | 项目 | 状态 | 证据 / 说明 |
|---|---|---|---|
| 1 | U26D 干净 clone 到 `~/mev-bot` | ✅ 完成 | @61de7e1（#63 合并后的 main），生产检出未动 |
| 2 | 生产单元不覆盖、不重启 | ✅ 遵守 | 全程未碰 |
| 3 | 给生产单元加 OnFailure drop-in + ats-notify 模板 + daemon-reload | ⏸ 暂停 | 属于生产 systemd 变更，按用户的全局规则须用户本人确认 |
| 4a | BSC 不装新单元 | ✅ 遵守 | |
| 4b | 查 NRestarts=1 的原因（journalctl） | ⛔ 被拦 | 读生产日志被执行端权限分类器拒绝（Production Reads），需用户放行或亲自查 |
| 5 | ats-radar | ✅ 关闭 | |
| 6a | retention dry-run | ⚠️ 不适用 | BSC 段与 raw 全部在 `ATS_R14BSCINT_wt` 下，最早的段是 2026-09-24，超过 14 天的候选为 0 个、0 GB；排除该目录后也没有任何候选。retention 不是磁盘增长的解法 |
| 6b | 34 小时增长 top10 | ✅ | 见下表；34 小时内新增/修改文件合计 23.1 GB |
| 7 | Ohio clone 到 `~/rh/mevbot_r18` | ✅ 完成 | Ohio 没有 GitHub 权限，经 Mac mini 用 git bundle 中转；@61de7e1；与 3c0dad2 相比 .sol 无改动，沿用 `~/rh/bytecode`（sha256 前缀：c585c5fe / 3000cd17，与 v11 一致） |
| 7b | Ohio 上的 shadow 测试 | ✅ 307 passed | 需设置 `RH_BYTECODE_DIR=~/rh/bytecode`；不设置时有 1 条测试（`test_rpc_mode_default_is_unaffected`）因为 ARM64 上没有 solc 而失败，属环境问题。含 `test_shadow_safety.py` |
| 8 | 路径来源 | ✅（部分） | 来源是 `codex_a2_schedule.sh` 第 16–17 行：registry=`~/rh/data/pool_registry_v4keys.json`（9/25）、liquidity=`~/rh/codex-r17-shadow-a1-20260926/inputs/liquidity_20260926T170707Z.json`（9/26 快照，可能已过时）、secrets=`~/rh/rh_shadow_secrets.env`。`--cu-budget` 的取值还没确定（继续读该脚本被分类器拦下，Production Deploy） |
| 9 | tmux 托管 | ⏸ | Ohio 上有 tmux；启动脚本还没写，被分类器拦下 |
| 10 | 经 Mac mini 中转回传 | ⏸ | 等 9 完成 |
| 11 | 9/28 定时 | ⏸ | 等用户确认后再排 |

## 34 小时增长 top10（U26D）
| GB | 路径 |
|---|---|
| 4.58 | ATS_R14BSCINT_wt/data/raw |
| 1.91 | ATS_R14BSCINT_wt/data/bsc_forward/segments |
| 1.87 | RH_ATOMIC_TURNOVER_SHADOW_v1.1/reports/audit8/rh_radar/hourly |
| 0.53 | RH_NONATOMIC_RADAR/data/raw/lighter/2026-09-26 |
| 0.36 | RH_ATOMIC_TURNOVER_SHADOW_v1.1/reports/audit8 |
| 0.35 | ~/.codex/plugins/.plugin-appserver |
| 0.27 | RH_NONATOMIC_RADAR/data/raw/lighter/2026-09-27 |
| 0.12 ×3 | r14_artifacts/r17_{lqfix,local,int}/wt/reports/audit8 |

## 需要主脑 / 用户决定
- `--cu-budget` 取值。
- liquidity 快照是否要刷新（9/26 的快照）。
- BSC raw 每天约 3 GB，14 天保留策略压不住磁盘增长，需要另定方案（压缩或迁移到冷盘）。
