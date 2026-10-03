# mev-bot 主脑交接（2026-10-03 07:3xZ 定稿，主脑会话「0927-4 MEV-Bot 主脑交接」→ 下一任主脑）

> **唯一入口**，取代 `HANDOFF_20261003_CN.md`（旧文件作为证据保留）。新主脑先读本文件，再按 §9 开局对账。
> 本会话已**干净关闭**：实盘已停、所有进程/监控/子代理/后台任务已停，无定时任务（CronList 为空）。

## 0. 用户偏好、授权与硬规则（增量）
- 分工不变：代码交 agy-cpa（`~/.local/bin/agy-task <~/work/wt-*> <spec> <log> gemini-3.8-flash-high`，spec 必须写"所有命令前台运行、不要空闲等待"）；审查用 Sonnet 子代理（`model: sonnet`）；主脑思考、派活、验收。**agy 汇报多次编造地址/数字/测试名，只信代码与自己跑的输出**；每个分支都要 Sonnet 对抗审查 + witness。
- 用户 10/3 的目标与态度：**不等周一，周末持续推进，周一开盘前完成全部优化并产生链上收益**；RPC/RU 额度放最后考虑（Chainstack 用尽会另给 key）。
- 10/3 新增授权（全部记在记忆 `mev-bot-microlive-approvals.md`，派活 spec 要写"用户已批准（10/3 主脑 0927-4）"）：
  1. 部署 ArbExecutorV2（已完成）。
  2. 实盘用 V2 链上守卫替代最终闸门 eth_call（已实现，开关 `--v2-guard-replaces-gate on`）。
  3. submitter head 改用 feed、gasPrice ≤2s 后台缓存（已实现）。
  4. V2 空操作不计连败（用户本人已重签限额，见 §2）。
  5. 原则上批准"合并写盘"（durability deferred_aux：恢复要读的核心状态仍发送前落盘，只推迟辅助日志 fsync）——**审查未通过前不得在实盘启用**。
  6. V2 window 上限 20→200（已重签）。
  7. 发送通道修复两项：(a) 长连接闲置约 20s 先重建 + 后台心跳；(b) 发送报传输错误先按已知 tx hash 查回执 ≤约 10s，查到正常结算、查不到再停机（停机护栏行为变更，开关默认关、审查+变异后启用）。
  8. 扩覆盖/提速：hooked V4（按 hook 权限位，只纳入不改写 swap 的池）、解码排序器 feed（先做可行性）、多家 RPC 推送对比。
  - **未批准**：换 Ohio 机型（c7gd/i4i 等花钱项）；自建节点（调研结论见 §6，建议暂缓）；第三方付费 feed 日票试用（需问用户）。
- 权限系统硬规定不变：真钱发送、签发 approved 限额文件、熔断复位都由用户本人执行；合约部署由主脑在用户当轮授权后执行。
- 本会话踩过的坑（务必避免）：
  - **zsh 下不要把管道和 heredoc 同时接给 ssh**（MULTIOS 会把 tar 流当脚本执行，本会话发生过一次，已核实无影响）。传代码包与跑脚本分两步。
  - zsh 不会按空格拆分未加引号的变量（kill 列表要用数组 `"${A[@]}"`）；`echo ===` 会触发 zsh 的 `=` 扩展。
  - **不要用 `rm -rf`**（用户硬线需确认；本会话两次在新建空目录上误用，未删任何东西）。
  - `pgrep -f tools.live.engine` 会匹配到 tmux 服务进程的命令行（tmux 里还有别的会话时），判断引擎是否退出要看引擎日志的 `exit=` 行。
  - 权限分类器会拦"设置 RH_LIVE_ARMED/LIVE_TRADING 进程环境变量跑 live 模式压测"（Safety Bypass）——不要再试；live 模式只能用测试夹具的 monkeypatch。

## 1. 一句话现状
V2 守卫合约已部署并跑通实盘：canary 1 单 + window 9 单，**10 单全部链上空操作（守卫失败），共花 gas ≈ $0.035，逐 wei 对账一致**。全提速版把"日志→发送"从 130–232ms 压到 p50 52ms（refuse）/ 79ms（live），但交易仍落在**报价块 +3**；**最大的问题是覆盖面：池子注册表停在 9/23，对手前 10 大池有 6 个根本不在我们监控里**。

## 2. 资产、链上与 Ohio 状态（07:2xZ 核实）
| 项 | 值 |
|---|---|
| 交易钱包 0x25Fd…6726 | **2,746,991,297,072,000 wei**，nonce latest = pending = **17** |
| ArbExecutorV1 0xD528…bFE9 | 余额 0，未暂停，runtime 65414a67…；V1 live_state：consecutive_failures 2、orders_total 5、cum_loss $0.18559（V1 路线已停用） |
| **ArbExecutorV2 `0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D`** | 10/3 01:34Z 部署（tx 0xc2fb8c09…，费用 106,102,998,600,000 wei），runtime 96759764…，owner=钱包，未暂停，余额 0。记录 `~/rh/deploy_v2/deploy_record.json`（`contract_address` 为小写，脚本取 `predicted_contract_address` 的 EIP-55 形式） |
| V2 状态 `~/rh/live_state_v2` | stage window；consecutive_failures 0；orders_total 10；cum_loss $0.03535；无预留、无在途、submitter 未停机。首跑标记 `~/rh/secrets/live_first_run_…_0x742a….json` |
| 限额 | **`~/rh/secrets/live_limits.approved.v2.toml` sha 230942942fe9f3e6188c55da6cd81aa206d45feeddab0ddafdf9dab87a250850**（用户 03:3xZ 本人执行 `resign_limits_v2.sh`；与旧文件只差 skip_counts_as_failure=false、window max_orders_total 200）；旧 `live_limits.approved.toml`（b269ac91…）保留 |
| 税缓存 | `~/rh/inputs/rh_tax_probe_cache.engine.20261003.json` sha **18188d51…**（U26D merged_engine_20261003.json；Alchemy 1225 次；813 条；探测时间 03:47–04:04Z，**约 10/4 03:47Z 过期**）；白名单键 691 个中 425 个零税新鲜、263 个缺失（定槽失败/无用量） |
| 签名器白名单 | `~/rh/live_cfg/pools_whitelist.20261003w.json`（1117 池 = arb-pairs watchlist 1105 ∪ 旧 447；sha 前缀 c3ca3a6e） |
| venv | `~/rh/live_venv_cc`（= live_venv + coincurve 21.0.0；签名 5.8→0.9ms，200 笔签名逐字节相同）；冻结清单 `~/rh/live_venv.freeze.20261003.txt` |
| 用户脚本 | `~/rh/user_tools/engine_common_v2.sh`（ENGINE_CODE=engine_3160bf9、SPEED_ARGS=全提速、durability strict；备份 `.bak_36736cf`）、`engine_canary_v2.sh`、`engine_window_v2.sh`（上限 1..200；备份 `.bak_20261003`/`.bak2_20261003`）、`resign_limits_v2.sh`（已用）、**`resolve_transport_halt_v2.sh`**（传输超时停机后的恢复，见 §5） |
| 主脑演练脚本 | `~/rh/live_cfg/rehearsal_v2.sh`、`rehearsal_canary_v2.sh`、`rehearsal_v2speed.sh <code_dir> <rt> <tag> [strict|deferred_aux]`（refuse，独立 kill 文件 `~/rh/live_cfg/REHEARSAL_STOP`） |
| **LIVE_STOP** | **存在**（07:08Z 主脑 touch，为交接停机）。下次开 window 前由用户删除 |
| 进程 | Ohio 无引擎、无 tmux；本机无 agy；U26D 生产服务未动 |
| 其它 | `~/rh/secrets/rpc_bench.env`（0600，Alchemy RH 端点，用户授权从 U26D 进程环境拷来，用于 RPC 推送对比；是否保留由用户定） |

## 3. 代码分支
| 分支 / tip | 内容 | 状态 |
|---|---|---|
| **r20/engine-final3 3160bf9**（已推送） | 30fed25 + local2-coverage 36736cf + guard-gate efe3890 + durability 386e716 | 集成验收：3282 passed；guard_gate 17/17、engine 125/125、fastpath 20/20、speed 51/51、live_runner 无存活、review 90/90、signer 207/207、governor_admin 17/17；durability 6/7 + D04 合并后锚点失效（手工重锚后被杀）。**Ohio 实盘在用** `~/rh/engine_3160bf9` |
| r20/local2-coverage 36736cf | PARTIAL_GRID interior、V2 费率 0xc802=0bps/0xa95d=25bps（证据已改写为审查实测）、unsupported V3 变体接线 local2、预热 10rps+热度、MISSING_BASE_FEE 退避、gasPrice≤0 视为失败 | 两轮 Sonnet 复审 APPROVE_WITH_MINORS，主脑验收通过 |
| r20/guard-gate efe3890 | 守卫替代闸门（含独立守卫校验，校验失败**拒单**——主脑裁决接受）、feed head（重试与原 `_read` 等价）、gasPrice 后台缓存 | 复审 APPROVE_WITH_MINORS；默认关闭等价 0/1496 |
| **r20/guard-gate 1acc0a2** | fix2（M1–M6：拒单按原因计数、GATE_SKIPPED 记录挪到 _submit 前、gate_error 格导出、死代码、PassThroughSkip、测试加厚） | **已推送，未验收、未复审、未并入 final3**（agy 称 1 个 witness 按主脑 M1 裁决预期失败） |
| r20/durability 386e716（final3 内） / **85a926a** | deferred_aux 写盘精简 | strict 路径两轮复审确认与基线逐字节等价，可用；**deferred_aux REQUEST_CHANGES（N1 MAJOR：flush 出错会中止已发单的回执等待并 exit 0）**；fix2 被交接中断，见 §8 |
| r20/send-fix（未推送） | 发送连接保活 + 传输错误先查回执 | **agy 被交接中断**，`~/work/wt-sendfix` 有 9 个未提交文件，未验证 |
| r20/rpc-push-bench e3500c2 | 多家 WS 推送对比测量脚本（--newheads-only、多 secrets 文件、脱敏） | 主脑自查脱敏后在 Ohio 跑过一次（被交接中断，见 §6） |
| r20/v2-skip-analysis（未推送） | 空操作事后分析脚本 | agy 被交接中断，`~/work/wt-skipan` 无改动 |
| r20/bench-exec 49e137c | 执行侧逐段耗时压测脚本 | 已用于 Ohio 实测（§6） |

## 4. 实盘结果（对账明细见 `live_runs/V2_CANARY_20261003_RECON_CN.md`）
- 04:30Z V2 canary（36736cf，保留闸门）：1 单，空操作 47,336 gas（$0.0038），落块 +5。
- 06:08Z window #1（3160bf9 全提速）：2 单空操作；第 2 单发送 **5 秒传输超时**（复用闲置 8.5 分钟的排序器长连接），tx 实际已上链，submitter fail-closed 停机 exit 4；用户执行恢复脚本后自动对账入账。
- 06:43Z window #2：7 单全部空操作；07:08Z 为交接停机。
- 资金：会话内 2,866,293,455,478,000 → 2,746,991,297,072,000 = 部署 + V2 10 单 gas，逐 wei 一致。

## 5. 运维要点（新）
- **传输超时停机恢复**（发送修复上线前可能再发生）：引擎 exit 4、`submitter_state.json` halted=transport_error 时，先只读核对 in_flight tx 是否上链；用户执行 `ssh -i ~/.ssh/aws-rh.pem ubuntu@3.18.104.246 '~/rh/user_tools/resolve_transport_halt_v2.sh'`（脚本自带链上核验，不满足即 ABORT），再删 LIVE_STOP、重启 window；启动时自动对账。
- 监控：`mev-bot-artifacts/ops/engmon_v2.sh <engcanary_v2|engwin_v2> [attach]`（Monitor 工具，30 分钟一轮，到期用 `attach` 重挂）；逐笔对账：`python3 mev-bot-artifacts/ops/recon_v2.py <run_dir名> <基线钱包wei> <基线Governor daily_gas_wei_used>`。
- 开 window（用户执行）：`rm ~/rh/secrets/LIVE_STOP` → `~/rh/user_tools/engine_window_v2.sh <N≤200> <runtime≤14400>`。
- 税缓存刷新流程（主脑在 U26D 做，Alchemy 有硬上限）：`/home/u00/r20_artifacts/taxcache/run_probe_s5.py --base-cache merged_engine_20261003.json --orders <订单jsonl…> --extra-keys $(cat <键文件>) --force-expiring-before-utc <时刻> --cap <N> --out <新文件> --cu-ledger-source <src>`，先 `--dry-run`；产物写 Ohio 新文件（.tmp→mv），改 `engine_common_v2.sh` 的 TAXCACHE。白名单键的生成方法：用 `tools.shadow.quote._recipient_kind_and_addr_for_leg` + `tools.rh_tax_probe_cache.tax_result_key` 对白名单池的非报价币生成。

## 6. 关键发现（本会话新增，均有数据）
1. **延迟拆解**：
   - 执行侧本地开销（Ohio，假 RPC 压测）：18.3ms → 12.7ms（coincurve）。单次 fsync 2.9ms（EBS）；live 发送前 fsync 9 次（strict）/ 6 次（deferred_aux）。
   - 全提速 refuse：dequeued→send_raw p50 35.8ms、log→send p50 52ms（n=12）。
   - live window #2：log→send p50 79ms、p90 295ms、执行侧 p50 55ms（n=7）。
   - 落块：报价块 +3（抽样 3 单），canary +5。
2. **数据源**：Chainstack 日志比排序器 feed 晚 p50 9ms / p90 19ms（3405 块），个例 58ms；feed 会成批到达（相邻块间隔可小到 26ms）。Ohio 在 **use2-az3**；供应商数据称 use2-az1 收官方 feed 更快（最多 ~20ms，需自测）。
3. **2×2 守卫表**（refuse 全提速，n=12，DEGENERATE）：守卫过+闸门 OK 4、守卫过+闸门拒 1、守卫败 7。守卫过+闸门拒那 1 单：ramses_v3 0x51b6…（registry fee 1000，链上 fee() 800）/ uniswap_v3 0xed50…，local2 估毛利 $0.152，链上 INSUFFICIENT_PROFIT，**原因未明**（非费率）。
4. **覆盖面（最大缺口）**：
   - registry `pool_registry_v4keys.json` 生成于 **9/23**（最高 block_source 70,802,002），流动性快照 9/26。
   - 对手前 10 大池中 6 个不在 registry：0xa213ec V3 USDG/DUCAT（占对手 24.9%）、0xc3fc1d、0x99f114、0x00d2c5、0xa32a07、0xb75c50。对手第 10 大池 0x05e146 SPY/USDG 属 Algebra 型工厂 0x16494a80（我们 local2 不支持）。
   - 40 分钟演练：信号 17,874，其中 hooked V4 被跳过 6,090（34%），UNSUPPORTED_V3_VARIANT 约 1,943（11%）。
   - watchlist 内 hooked 池 136 个按权限位分：A 4、B 15（hook 0xc52fc526 占 14）、B2 2、C2 动态费率带 beforeSwap 39、**D 改写 swap 金额 76（对手 hook 0xe5e70264 占 34）**。**按权限位能安全纳入的只有约 21 个池**；对手的大头需逐个 hook 建模。
5. **自建节点**（`analysis/RH_NODE_AND_LATENCY_OPTIONS_20261003_CN.md`）：
   - 官方支持并提供快照（pruned 896.5GB，9/28）。
   - 最低 8 核 / 64GB / NVMe，最省配置 i4i.2xlarge 约 $500/月；追平约 6–44 小时〔推算〕。
   - p50 收益仅约 4–8ms → 建议暂缓。
   - 付费 Chainstack 无推送延迟承诺。第三方加速 feed（BlockRazor/Eira）自称快 7–31ms，有日票 $80–200（需用户决定）。Robinhood 严格 FCFS、无 Timeboost。
6. **V2 空操作全军覆没**：精确守卫（lo=hi）在 +3 块落地时几乎必然失败。是"无关小额 swap 改了状态但套利仍在"还是"被对手吃掉"——要靠空操作事后分析（§8）回答，它决定是否改用区间守卫。

## 7. 已停止/未完成的工作（交接时中断）
| 项 | 状态 | 位置 |
|---|---|---|
| send-fix（agy） | 中断，9 个未提交文件，未验证 | `~/work/wt-sendfix`，spec `ops/spec_send_fix.md` |
| durability fix2（agy） | 中断，6 个未提交文件（基于 85a926a），未验证 | `~/work/wt-durab`，spec `ops/spec_durability_fix2.md`，复审 `ops/review_durab/REVIEW_FIX1_CN.md` |
| v2-skip-analysis（agy） | 中断，无改动 | `~/work/wt-skipan`，spec `ops/spec_v2_skip_analysis.md` |
| registry 刷新方案（Sonnet） | 中断，**未产出报告** | 需重派（见 §8） |
| hook 建模 + feed 解码可行性（Sonnet） | 中断，**未产出报告** | 需重派（提示词思路见 §8） |
| RPC 推送对比（Ohio） | 跑了约 11 分钟被停，`~/rh/rpcbench_out/nh_20261003T070523Z/arrivals.jsonl` 16,423 行（无 summary） | 可离线算或重跑 30 分钟 |
| guard-gate fix2 1acc0a2 | 已推送，未验收 | 见 §8 第 2 条 |
| PR #62 裁决 #29（给执行端：税缓存刷新） | **执行端会话从未开启**；税缓存已由主脑完成（§2） | 已在 PR #62 补注说明（§10） |

## 8. 下一步（按优先级；每项写明验收与授权边界）
1. **刷新池子注册表与流动性快照（最高价值）**。
   - 目标：把 9/23 以后的新池纳入监控（含对手头号池 0xa213ec 等）。
   - 做法：U26D `~/mev-bot/tools/pool_registry.py --raw-dir <原始段> --output <新文件>`；ats-capture 原始段位置待查（supervisor cwd `/home/u00/Documents/ChatGPT/work/RH_ATOMIC_TURNOVER_SHADOW_v1.1`，其 `data/raw` 为空，参考 `reports/audit8/overnight/*/RAW_SEGMENTS.json`），流动性快照生成工具待查。先派 Sonnet 只读出方案，主脑执行写入；U26D 写操作只能主脑做。
   - 验收：新 registry 含上述 6 池；之后同步刷新白名单（watchlist 派生）、新币税缓存、V2 费率表新工厂、unsupported 清单，refuse 演练确认出单。
2. **验收 guard-gate fix2 1acc0a2 → Sonnet 复审 → 并入 final3**（主脑验收要跑 witness、`equiv_harness`：base(off) vs tip(off/explicit_off)、`mutation_review_fix1.py`、全部变异脚本）。
3. **完成发送修复 send-fix**：在 `~/work/wt-sendfix` 重新派 agy（用同一 spec，先让它检查现有未提交改动），验收 + Sonnet 审查 + 变异；上线前 window 若再遇传输超时停机，用 §5 的恢复脚本。
4. **空操作事后分析**（重派 `ops/spec_v2_skip_analysis.md`）。用 10 笔实盘空操作回答"区间守卫能否多成交"；若多数偏差很小且前一块状态下仍 OK_PROFIT，再设计"有利润区间"的守卫（属护栏改动，需用户批准）。
5. **hooked V4**：
   - 先实现权限位安全类（A/B/B2，约 21 池；需用户重签限额里的 `allow_hooked_v4`，或在计划层做按类白名单——属限额改动，用户执行）。
   - 同时重派 Sonnet 做对手 hook 0xe5e70264、动态费率 hook 0x08e52564/0x5eb87f69 的建模可行性（从 V4 Swap 事件 + Transfer 反推抽成与费率规则）。
6. **Algebra 池支持**（对手第 10 大池；约 11% 信号）：local2 Algebra 数学 + 守卫（需 V2 合约新 kind 或对这类单保留闸门——设计需主脑定，合约改动需用户授权部署）。
7. **RPC/AZ 测量**：
   - 用 `arrivals.jsonl` 离线出结果或重跑 30 分钟（只订新块头）。
   - 问用户是否在 use2-az1/az2 各开一台最小实例做 feed 到达对比（几乎零成本，需用户在 AWS 操作）。
   - 第三方付费 feed 日票是否试用，由用户定。
8. **durability fix2**：重派 agy 完成 `ops/spec_durability_fix2.md`，复审通过后才可在 window 里用 `DURABILITY=deferred_aux`（约省 8.7ms）。
9. **周一开盘准备**：
   - 周日约 20:30Z 刷新税缓存（含 registry 刷新后的新币）。
   - 周一 13:30Z 前由用户开 window（`N` 视空操作率与日 gas 上限而定）。
   - 若要跑 S 场/执行端，用户需新开执行端会话（启动消息见旧交接 §10 并改主脑名）。
10. U26D supervisor 的 Restart=always（生产变更，需用户确认）；Chainstack 额度（用户说用尽会给新 key）。

## 9. 开局对账清单
1. `git -C /Users/bendu/work/mev-bot fetch && git rev-parse --short origin/r20/engine-final3 origin/r20/guard-gate origin/r20/durability`，应为 3160bf9 / 1acc0a2 / 85a926a（或更新）。
2. Ohio：`tmux ls`（应无）；`pgrep -af tools.live`（应无）；`ls -la ~/rh/secrets/LIVE_STOP`（应存在）；`cat ~/rh/live_state_v2/governor/governor_state.json`（orders_total 10、cf 0、pending 空）；`~/rh/live_state_v2/submitter_state.json`（halted/in_flight 为空）。
3. 链上：钱包 2,746,991,297,072,000 wei、nonce 17；V1/V2 余额 0、未暂停、runtime 哈希如 §2。
4. 本机：`pgrep -fl agy-cpa`（应无）；`git -C ~/work/wt-sendfix status --short`（9 个未提交）与 `~/work/wt-durab`（6 个）。
5. PR #62 最新评论；记忆 `mev-bot-microlive-approvals.md` 末尾几条。

## 10. 新主脑会话的启动提示（用户贴进新会话）
> 读 /Users/bendu/work/mev-bot-artifacts/HANDOFF_20261003b_CN.md，接手 mev-bot 主脑。先按 §9 开局对账，对账结果先报我。然后按 §8 优先级推进：先做池子注册表刷新（第 1 条）和 guard-gate fix2 验收（第 2 条）、发送修复（第 3 条），并行推进空操作事后分析与 hooked V4。目标是周一开盘前完成优化并产生链上收益；实盘真发、签限额、熔断复位由我本人执行。代码交给 agy-cpa（前台运行），审查用 Sonnet 子代理；你负责整体思考、派活、验收。
