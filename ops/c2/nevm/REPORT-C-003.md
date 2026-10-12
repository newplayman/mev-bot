# C-003 体检整改回报（c2-nevm，2026-10-12T12:30Z）
## 1. N-C 完成度 / 预算
- 完成度要分两层：**阶段1-2（日志+候选块回执，决定毛利/top1）** 与 **阶段3（全窗失败回执扫描，仅用来再扣失败 gas）**。失败 gas 只会让净额更低，故阶段1-2 完整即足以做"放弃"结论；"通过"结论才需要阶段3。
| 窗口 | 目标块 | 阶段1-2 | 阶段3(失败扫描) | 请求用量/上限 | 处置 |
|---|---|---|---|---|---|
| hl 10/11 12–18Z | 48254382–48276341 (21960) | 100% | 12011/21960=54.7%,速率≈24块/分,需再≈6.9h,时限仅余≈3h | 30764/60000 | 已停扫(必然不满) |
| mon 10/11 12–18Z | 112462978–112534527 (71550) | 100% | 16465/71550=23.0%,≈25块/分,需再≈36h | 45020/60000 | 已停扫 |
| arc 10/12 00–06Z | 25493337–25535909 (42573) | 100% | 6540/42573=15.4%,≈30块/分,需≈20h | 14994/60000 | 已停扫 |
| base2 10/09 00Z | 52357327–52359126 | stage2 500/1739 (≈29%) | 同阶段 | 827/80000 | 已按"3→2窗"缩小并把上限提到14h/80000请求重启(缓存续跑),预计首窗≈+5h、次窗≈+7h |
- 离线重算（缓存副本，不加失败扫描，0 外部扩张，结果 `ops/c2/nevm/NC3/result_{hl,mon,arc}.json`）：
  - HyperEVM：trimmed 日净 **\$22.2**，top1 29.6%，cyclic 230（剔除 suspect 11/LP 撤池 11）→ 远低于 \$500，**放弃**。
  - Monad：trimmed 日净 **\$4.1**，top1 23.4%，cyclic 1047 → **放弃**。
  - Arc：只有 11/102 笔可定价（91 笔含原生 USDC 伪地址 0xff..fe 未定价，另有 4 个小币种）；按 USDC 腿手算 6h 毛额合计 \$41.8、单笔最大 \$22.97（top1≈55%）→ 日化≈\$167 <\$500，**放弃（附注：定价缺口，数字为上界估计的下限，已知项）**。
- 以上三条链的阶段3不完整，**不用于"通过"**；放弃结论仅依据完整的阶段1-2。若一级要求三链阶段3也补全，需重启并提到 ≥40h 限额，不建议。
- Base：5 个完整 1h 窗已判（见 REPORT-NC_VERDICTS）；00Z 常驻性补窗按上表。
## 2. N-D
- 根因两处：①`pair_overlaps` 对无 evmContract 的原生 HYPE 永远选不到 @207；②**QuoterV2 选择器用了 0xbd21704a（ExactOutput）而非 0xc6a5026a（ExactInput）**，导致 @209 池 revert。25h 样本（10/11 06:45Z–10/12 09:13Z）一律标**无效**（有效报价 0%）。
- NDP（选对）→ NDF（补丁 `tools/onchain_research/nd_hl_passive_f.py`，冒烟 12/13=92.3%、3 个手验）已验收；**7 天采集 10/12 12:17:54Z 重启（PID 60455），F_20261012T121754Z**，前 4 个样本 4/4 有效。新终判日 = **10/19 12:18Z**（原 10/18 顺延）。
- 采集器崩溃另因：09:13Z 外置盘 EPERM（旧 tmux 子进程丢盘权限）。
## 3. T108 / NAVI 日跑进程来源
- **T108**（PID 53542/53543，PPID=1）：codex t2-nevm 会话于 10/11 12:59Z 以 nohup/后台脱离启动（STARTED.json），属**旧 tmux 服务器**的后代；10/12 07:00Z 槽位在丢盘权限（08:17Z）之前已成功。**明晨 07:00Z 能否写盘未知**——同属旧 tmux 后代的 ND 采集器就在 09:13Z 因 EPERM 崩了。**我不动，建议一级/用户在新 tmux 下重启**：`nohup python3 -u <RUNTIME_T112>/nevm_sui_trigger_t108_scheduler.py --config <RUNTIME_T112>/CONFIG.json --out-root .../daily_t112 --collector <…>`（完整命令见 `ps -o args= -p 53542`；first_slot 需改回 2026-10-13T07:00Z，scheduler_state.json 已有 10/12 完成记录）。
- **NAVI**（脚本 navi_trigger_daily.sh）：我 10/11 18:40Z 在旧 c2-nevm tmux 里 nohup 启动。**已在新 tmux 下重启（新 PID 62152，下一次 10/13 07:10Z）**，不再有此风险。
- **补跑方案**（若明日写盘失败）：T108：`ssh u26d "cd ~/mev-research/nevm/sui_trigger_t108/runtime_t112 && nice -n 10 python3 collector.py --config CONFIG.json --out runs/<day>-backfill --date <观测日>"` 后 rsync 回 `daily_t112/<槽日>/`；NAVI：`ssh u26d "cd /home/u00/mev-research/nevm/navi_trig && python3 -I nk_trigger/navi_daily_trigger.py --date <D> --out-dir out"`。均为只读，可随时补。
