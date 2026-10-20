# T1S 状态（2026-10-19，开局对账后；随进展更新）

## 0. 对账结果（14:51–14:58Z）
| 项 | 交接所述 | 实测 | 结论 |
|---|---|---|---|
| T1R 分支 tip | 未推送，终版交接 | `90d748b64`（"T1Q answered on the probe wallet"），工作区干净 | 一致 |
| amd-mi50 shadow 进程 | 无常驻 | `ps` 无 `rh_shadow*` 进程；`STOP` = `SIGNAL_SIGTERM 14:44:32Z`，2 轮，1,267 次 RPC | 一致 |
| 家庭节点 | 可用 | `eth_syncing=false`，head 92,698,602；8547/8548 在监听；主机 NTP 已同步 | 正常 |
| 远端保留数据 | 4 个目录 | `/data2/rhinc_b_lead`、`rh_boundary_20261019`、`rh_morpho_fwd_20261019`、`rh_morpho_shadow_v2_20261019` 均在；`/data2` 用 24% | 一致 |
| v2 代码 sha | `151482a2…` / `ce75ebcf…` | 远端实测一致 | 一致 |
| T1Q 对探针钱包答复 | 已答复 | T1Q 会话原文："它不在我的实盘流程里，发送由你另起，或者走它自己的独立通道" | **已答复**（用户开场指令中"未得回复"已过时） |

## 1. 本轮新更正（接在 T1R 七条之后）
8. **"我方时钟偏移 0.63–0.70 秒 ≈ 6 块"作废**。原始文件只有 3 个样本 0.6343/0.6965/0.7587，严格等差 +0.0622；代码每约 194 秒取一次 `time.time() − head.timestamp`，而 RH 时间戳为整秒，该差天然在 [0,1) 均匀分布并叠加 0.42 秒轮询间隔。它不是延迟测量。"我方慢 6 块抢不到边界"的矛盾**不成立**（亦未证伪）。②类 T\* 可提前约 34 秒算出，观测延迟不在关键路径；决定位置的是发送端到排序器的单程延迟与抖动、以及我方时钟与排序器时钟之差。
9. **"头号赢家 0 失败 = 精确对时单发"待复核**。原口径只数赢家本人在其获胜事件窗口内的 `status=0` 交易，漏了 `status=1` 空操作试探、输家尝试、多 EOA 喷射（合约 `0x1977174e…` 赢 69 笔用了 ≥7 个 EOA）。由 RH_COMPETE 普查给出新结论。

## 2. 在跑 / 没在跑
- 在跑：agy 任务 **RH_COMPETE**（工作树 `wt-t1s-rhcompete-20261019`，分支 `t1s/rh-compete-20261019`）；agy 任务 **RH_SHADOW_V3**（`wt-t1s-shadowv3-20261019`，分支 `t1s/rh-shadow-v3-20261019`）。均只读，只连 amd-mi50 本机节点。
- 没在跑：shadow 常驻。一级用 `setsid nohup` 启动远端常驻被安全分类器拦截，未绕过；改为 v3 验收后由用户一条命令启动。
- 已问顾问：简报 `ADVISOR_BRIEF_01_CN.md`（14:58Z 送达 Fable `local_555c2d3e`），待回复。

## 2b. 顾问裁决（15:0xZ，`ADVISOR_T1S_FIRST_TRADE_GATE_CN.md`）
- 同意两条更正；实体按合约聚类，不按 EOA。
- **首单判据**：可赢事件集 = (a) 窗口内无精确派尝试 ∪ (b) 精确派在场但连发派胜出；p = (a) 1/(1+在场连发实体数)，(b) 连发派实测命中率；**30 天 Σp ≥ 4 且金额 ≥ 150 USDG** 才进首单；Σp < 2 降为 WATCH。
- 一级口径更正（已告知顾问）：首单可赢集只算 wwsNET 市场 `0xaa586d…`（已就绪合约的 MARKET_ID；②类 179 中 155 笔）；PONS/DELTA/Index 三市场是未写代码的适配器线，另列。
- **发送延迟不必再测**：T1Q 今日在实盘机实测排序器直连暖 1.7 ms / 冷 41.9 ms。结论：**发送机必须在 Ohio，家庭路径划掉**。
- 真缺的是"相位"：在 **Ohio 发送机**上只读记"每秒首块到达 − 整秒值"分布；首单前用 5–10 笔零值自转账按 δ∈{−40..+40} ms 校准（真实发送，须进用户原文）。一级硬约束不碰实盘机/Ohio 节点 → **哪台 Ohio 机、是否持探针钥，是用户决定项**。家庭节点上的 v3 第 3 项只作观测链路参考。
- 首单前还需：普查四张表（含可赢事件金额中位/p25）、T\* 前向误差、退出路径、熔断口径（按事件内尝试数与日 revert 费）、签前 Morpho `liquidate` eth_call。

## 2c. 顾问追加 §5（同一文件，已重拷）
- 同意首单限 wsNET（155/179）。
- **判据改两段**：投入判据用 30 天（Σp ≥ 4 且 ≥ 150 USDG；金额侧 wsNET 30 天毛折价 48,696 USDG 已远超，只差普查给出 p）；**开火判据用近 7 天运行率**：wsNET ②类 ≥ 3 笔/7 天才起连发首单原文，否则 shadow + 合约就位 + 原文草稿待命。
- **更正"盘子 998 USDG/周"**：那是静默周（周 42）的数；wsNET 按 ISO 周 38→42 为 16/47/59/32/1 笔、毛折价 4,504/23,257/18,386/2,515/33 USDG，单事件中位 69.7，**波段式盘子**（NET 下行波段才有）。一级 15:1xZ 对用户说的"一个月约 4,300 USDG"同样作废。毛折价 ≠ 可兑现，退出滑点另计。
- **数据警告**：全市场 `gross_incentive` 有 oracle_price 伪影（周 39 合计 5e6、周 40 合计 6e14 USDG），TOP_150 分层按它排。普查金额合计前须过 `incentive ≤ repaid × (LIF−1) × 1.05` 过滤；wsNET 自身数值自洽。
- 用户决定项拆两项：(i) 只读 newHeads 相位测量——任何一台 Ohio 机、不需要钥；(ii) 零值自转账校准——需探针钥与用户原文。

## 2d. Base 线归属（15:3xZ）
- 用户决定 RH 与 Base 并行。一级写 Base 任务 spec 时回复被安全分类器拦截，未派发、无产物；残缺文件 `wt-t1s-base-trigger-20261019/specs_t1s/SPEC_BASE_TRIGGER_V2_CN.md` **不得续写或派发**。
- 用户已另开会话「Base 线交接与 T1R 优先级 2」（`local_81b8e916`）接手 Base 全线；T1S 只做 RH 优先级 1。已告知该会话上述残缺 spec 不可用。

## 2e. 两个 RH 任务的结局（10/19 15:5xZ–16:0xZ）
- **RH_COMPETE 普查**：agy 因端点 500 中断（`agy_rc` 缺失、exit 3），远端 `/data2/rh_compete_20261019/` 已写出 `attempts.jsonl / events_compete.jsonl / entities.json / summary.json / run.log`，**中文报告、自检、本地提交均未完成**。一级在验收解读普查结论时回复被安全分类器拦截，按规矩不重做、不补写；一级只读复核脚本在 `/data2/t1s_accept_20261019/t1s_accept_compete.py`。**由谁验收普查结论待用户定。**
- **RH shadow v3**：PASS（附 3 条备注），见 `wt-t1s-shadowv3-20261019/reports/rhinc_t1s_20261019/RH_SHADOW_V3_agy/T1_ACCEPTANCE_CN.md`（验收记录未提交）。家庭观测链路每秒首块滞后中位 344 ms（只作观测链路参考）。约 6 天会按 RPC 预算自停，重启即可。

## 2f. shadow v3 已常驻（用户本人 16:05:55Z 启动，一级 16:06Z 只读核）
- amd-mi50 PID **1177145**（ppid 1、独立会话、nice 10、RSS 33 MB），`--daemon`，目录 `/data2/rh_morpho_shadow_v3_20261019/`。
- 日志：ws newHeads 已订阅；从检查点续跑至 Cycle 3；前向清算扫描、快车道（`0x80b23b59…` HR 1.0016）正常；无 STOP、无 alerts.jsonl。
- 预计约 6 天后按 RPC 预算自停（写 STOP），届时重启同一条命令即可。
- 只读巡检：`ssh d3-111-claude 'ps -eo pid,etime,args | grep rh_shadow_observer_v3 | grep -v grep; tail -5 /data2/rh_morpho_shadow_v3_20261019/observer.log; ls /data2/rh_morpho_shadow_v3_20261019/STOP /data2/rh_morpho_shadow_v3_20261019/alerts.jsonl 2>/dev/null'`
- 16:36Z 30 分钟报告：`HEALTH OK`。运行 30:17，11 轮完成（每轮约 3 分钟、审计 178 仓位、滤 14 粉尘），30 分钟内每秒首块样本 1,798 个（≈1/秒，滞后中位 321 ms），快车道在盯 `0x80b23b59…`，前向清算扫描每轮在跑（暂无新清算），新增 1 条首见预测（USDe 市场 `0xefa91175…` HR 1.0108，NO_PREDICTION），无 STOP、无告警。RPC 30 分钟 4,106 次 → 约 10 天到 200 万预算（较先前 6 天估计更宽）。

## 2g. 看门狗与阶段报告（10/19 16:1xZ 建）
- 只读健康检查：本目录 `shadow_v3_health.sh`（调用 amd-mi50 `/data2/t1s_accept_20261019/shadow_v3_health.py`）。判据：进程在、observer.log ≤10 分钟内有写、每秒首块样本 ≥0.67/秒且最后一条 ≤2 分钟、无 STOP、无 alerts。首测 16:09:50Z `HEALTH OK`。
- 本会话定时任务（会话内有效，会话结束即失效；重复任务 7 天自动过期）：
  - `9553269d` 一次性，10/20 00:36 CST（16:36Z）出启动 30 分钟健康报告；
  - `f3a9512f` 每小时巡检，异常或出现新清算/新预测才推送手机；**只报警不重启**（一级远端启动常驻会被分类器拦截，重启由用户执行）。
- 普查结论：用户 16:0xZ 要求一级来做，一级开始后回复第二次被安全分类器拦截，**不再尝试**；数据仍在 `/data2/rh_compete_20261019/`。

## 3. 需要用户做的
1. ~~在 Mac 终端执行一条命令启动 shadow v3 常驻~~（已完成 16:05:55Z）（只读，跑在 amd-mi50，不碰实盘机）：
   `ssh d3-111-claude 'setsid nohup nice -n 10 python3 /data2/rh_morpho_shadow_v3_20261019/rh_shadow_observer_v3.py --daemon >> /data2/rh_morpho_shadow_v3_20261019/daemon_stdout.log 2>&1 < /dev/null &'`
   停止：`ssh d3-111-claude 'pkill -TERM -f rh_shadow_observer_v3.py'`。
2. 普查结论由谁验收（一级被分类器拦截）。
3. 部署前：在实盘机上只读自核 `crontab -l; tmux ls; pgrep -af probe`（确认无旧探针残留使用 `0x25Fd…6726`）。部署本身、首笔授权仍是你本人的决定。
