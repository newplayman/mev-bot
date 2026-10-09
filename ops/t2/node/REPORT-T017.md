[DONE] feed 直连已清零；T-017 PID3010220已退出，nitro现有连接保留

按用户本会话14:58Z/15:00Z最高优先紧急禁令执行。立即关闭自有Mac SSH PID14920，resident会话22649实际exit255并在2026-10-08T15:00:00.744975Z收尾；自有Mac supervisor14919随之退出，没有重启采集。随后由AGY gemini-3.8-flash-medium前台2400s紧急Node身份与socket核验，实际SSHexit0，执行器CLIexit0。二级未运行Node停连脚本，仅读三级报告并归档。

三级核验2026-10-08T15:02:10Z：Node `/proc/3010220`不存在，无同号进程/zombie/socket残留；本线T017、T028 collector/monitor直连脚本无活跃匹配。因指定PID已退出，三级未再对不存在的PID执行kill；不把它称作自然到期。已停目标PID：**3010220**；取消的本线Mac SSH为14920，supervisor14919已结束。

两目标IP `104.20.46.209` / `172.66.147.70` 只读sudo ss及/proc归属核验：ESTABLISHED共3条，全部属于 **nitro PID409016**（exe/usr/local/bin/nitro，starttick26750079）；**非nitro established=0，未知owner=0**。另有1条无进程持有的内核TIME_WAIT，不算活跃feed客户端。Nitro三条现有连接全部保留，未重启/停止nitro/docker/systemd；没有换IP/代理/新机器/IPv6或403绕过，没有新建feed连接。

原件：T017-logs/emergency-feed-stop-agy40/STOP_DONE_CN.md、stop-evidence.json；执行日志T017-logs/agy-emergency-feed-stop-40min.log。三级最初把两份报告落到自己验收WT的artifacts子目录及外置盘镜像，二级已将两份报告复制到本线正确产物目录，原件保留、未删除。resident历史数据保留。

禁令持续有效：本线不得重启T017直连，也不得再交付/执行带官方feed直连的旧A/B/compare命令；今后观测仅用本机nitro8548/newHeads/节点日志。紧急清零已完成，后续工作恢复仍遵守禁令与三级执行纪律。T026仅loopback8547任务、T028已结束窗口的离线分析不需要官方直连，不新增任何feed会话。

更新时间：2026-10-08T15:06:53.201377+00:00

---
以下为停连前历史报告，不表示resident仍运行：

[DONE] T-017 660d1de3：只读监控验收通过并已启动7小时常驻；切源假设仍 UNKNOWN

完成的是监控工具、节点只读验证与常驻启动；第三轮观测尚在进行，未声称已证明 delayed-feed 切换或已获得盈利。代码分支 `r20/rust-t017-feed-monitor`，最终提交 `660d1de3485e2e7ace85f569f5c749e6df567e49`，本地 clean；源码和可运行快照已交在 `T017-staging/660d1de3/`。分支未推送；可运行产物已保存于上述Mac staging目录。

## 当前常驻与边界

- 2026-10-08 09:12:27.948600Z 由 root 在 Mac 前台监督启动（持续进程，不依赖模型心跳）。节点 PID **3010220**、start_ticks **25577567**、comm=python3、nice=19；Mac SSH PID **14920**。实际节点启动起最多25200秒（7小时），Mac超时监督约截至 **16:12:57.948600Z**；不做进程自动重启。
- root已实际运行身份检查：`identity_verified=true, signal_sent=false`，没有停止常驻。初始核验有53次指标、509 heads/508 feeds，两路观察连接正常，零健康异常/队列丢失/stderr；09:13:23.981414Z核验的链头年龄0.220s、根盘62.703%、data58.187%。采样仍在持续，行数会增加。
- 常驻原始产物：[resident-660d1de3/observation.jsonl](T017-logs/resident-660d1de3/observation.jsonl)，生命周期与SSH日志在同目录。启动实证：[resident-startup-verified.json](T017-logs/independent/resident-startup-verified.json)。
- 1Hz上限采6070 `/debug/metrics/prometheus` 的feed指标；同节点单调时钟并行观测官方主feed与8548 newHeads。哈希配对优先，seq offset0仅缺hash时作为显式假设。正负差均保留；metrics只取前序且age≤1s；source gauges分别分析；正向≥100ms关联样本每档少于20个为UNKNOWN、常量等退化为DEGENERATE。
- P4_WINDOW只读豁免来自INBOX T017。指标每秒记录实际 `/data/census_work/P4_WINDOW` 存在性；两个磁盘超过85%立即按下次1Hz检查停止；30秒自身CPU/RSS。断流、源别名/消息上限、队列溢出、健康异常、指标失败均记录缺样/partial，不冒称完整。到期、停止或SSH丢失均不自行重启。节点无源文件、缓存或结果落盘；全部产物在Mac外置盘。
- 源文件SHA256：`cfdf80081b874169e801fb9318ea2b52594584242926a620d18b97916903e49d`；Mac监督器启动前复验该SHA，再经SSH stdin执行 `nice -n 19 python3 -B - --duration 25200`。
- [USER_COMMAND_CN.md](T017-staging/USER_COMMAND_CN.md) 给当前精确停止/只读身份检查及下一次独立目录启动命令；当前不要重复起第二份。停止helper核PID/start_ticks/comm/uid/固定参数后才发本任务SIGINT，避免PID复用。未动nitro/生产服务/feed配置，未起引擎或bridge，未读凭据、签名或发交易。

## 当前 feed 配置：运行时已核实

只在节点进程内读取nitro feed参数，输出官方源别名，不输出完整argv/environment/配置内容。`--node.feed.input.url` 的两个值分别为 **OFFICIAL_PRIMARY、OFFICIAL_DELAYED**；未出现 `--node.feed.input.secondary-url`，故是两个并列primary输入。Nitro PID2941937；当前镜像版本 `v3.12.1-70fa99a`。

6070实测 `arb_feed_sources_connected=2`、`arb_feed_sources_disconnected=0`，两者均为**无来源标签的全局Gauge**，不是累计断开次数。只能提供连接健康上下文，不能识别哪条URL或哪条消息最终被Nitro采用；2/0保持不变也不能排除TCP仍连通时的短卡顿。

证据：[node-preflight-corrected.json](T017-logs/node-preflight-corrected.json)、[node-image-version.json](T017-logs/node-image-version.json)。保留首次预检原文件；其中第二源误标OTHER是我方别名表写错，以及quantile标签被误当source标签，已纠正，原结果不用作裁决。主feed schema只读探测96条中96条有合法blockHash，见[feed-schema-probe.json](T017-logs/feed-schema-probe.json)；不假设所有后续消息必带hash。

## 120秒节点实际采样与父级重算

09:07:12.096759Z–09:09:15.300152Z Mac监督记录，节点采样实际120.103826秒；SSH/脚本exit0，自然到期 `end.complete=true`、`partial=false`、`metric_errors=0`。1174个heads、1172个feed消息、120个成功metric；**1172个同hash配对，0个seq假设回退**。2个未配对heads如实列coverage；无hash冲突/头部gap/连接重连/drop/stderr。

| 数项 | 实测值 |
|---|---:|
| signed head−feed P50 | 19.0819745 ms |
| P95（经验floor分位） | 34.409325 ms |
| 最小 / 最大 | −647.562396 / 153.380162 ms |
| 负值 / 正值 | 38 / 1134 |
| 正向≥100ms | **1** |
| 负向≤−100ms（另列，不当Nitro滞后） | 16 |
| 连接Gauge变化 | **0**，全程2/0 |
| 前序metric缺失/age>1秒 | 3 / 1172 |
| metric间隔 min/median/max | 1.002759 / 1.002945 / 1.004463 s |
| 观察器RSS峰值 | 24,596,480 bytes |
| 观察器CPU（100%=单核） | 0.532%–0.631% |

root从JSONL独立按最早同hash重算以上样本数、正负、P50/P95/min/max、metric缺样：与最终analyzer **差值为0**（float容差1e−9）。不采信三级verdict文字；本轮按实际分母判 **UNKNOWN**：正向≥100ms只有1个、无Gauge变化、3个前序metric缺样，且Gauge无来源身份。负值是独立观察路径先后，不是负物理耗时，未裁零。

153.380162ms异常位于block83196923；最近前序metric早587.3373ms，仍2/0，backfill_runs72/errors71。整个短段backfill_runs/errors均70→72，永久错误/丢backlog仍0。只提供相关上下文，不将REST backfill计数变化或连接不变当成具体来源/因果证明。见[lag-anomaly-context.json](T017-logs/independent/lag-anomaly-context.json)。

实证：[short-parent-final.json](T017-logs/independent/short-parent-final.json)、[最终summary.json](T017-logs/short-4373f606/analysis-660d1de3/summary.json)、[逐块CSV](T017-logs/short-4373f606/analysis-660d1de3/blocks.csv)、[原始JSONL](T017-logs/short-4373f606/observation.jsonl)、[lifecycle.json](T017-logs/short-4373f606/lifecycle.json)。原始SHA256 `065648ec17aa207bbcabe4b0ba311e1eaf848bd07c5517bee21293be6ec14474`。

## 验收与可证明边界

父级实际 `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tools/t017 -v`：**13/13，exit0**；Git SHA存在/clean、5件源码快照hash已核，[provenance.json](T017-staging/660d1de3/provenance.json)。测试覆盖PMD/分片/客户端mask/非法服务端帧、ACK类型/订阅绑定、磁盘/partial、敏感label匿名与alias上限、metric连接失败、正负delta/冲突/缺样/去重、前序/stale/future metric、判据符号翻转。

独立复审保留原4373f606的失败证据；root小修提交660d1de3补“同高异hash必降DEGRADED”及“lag窗口需实际两侧指标样本，不把同一旧样本当零变化”。新增两回归独立实际2/2通过，见[IMPLEMENTATION_FINAL_REVIEW_CN.md](T017-logs/independent/IMPLEMENTATION_FINAL_REVIEW_CN.md)。collector源码未变，120秒实际Node采样直接适用于最终提交，无需重复扰动节点。AGY两次未交代码后按协议转Luna；执行器记录[executor-transition.json](T017-logs/executor-transition.json)，无未停止的代码worker。

配对证明同一观测hash，不证明未来不会重组/最终落定，也不做feed签名验证。每个来源连接自身的传输/调度可能不同；没有Nitro逐消息选择源标签，所以不能由 head−独立主feed 差值单独推断内部winner。1Hz聚合Gauge也无法分辨150–233ms的亚秒变化。T008/T024是背景证据，T024最终13158 fully-aligned pairs但ABAB未完整完成；本任务不重新启动其DEBUG/重启实验。版本、路由和时间口径见[PRECHECK_CN.md](T017-logs/independent/PRECHECK_CN.md)。

## 对策选项（只写，未实施）

| 选项 | 可能作用 | 风险与验证要求 |
|---|---|---|
| 第二条独立的低延迟主feed，保留常连并行去重 | 若实测某一路短停，可由另一条先到消息维持推进 | 必须核实独立上游/路径及同hash延迟；相同URL另连不等于独立源。增加带宽/解析与连接资源；没有现成已验第二主源，本轮不承诺ms收益、不新增付费服务。 |
| 把delayed改放secondary-url | 平时减少冗余流，改为严格备用语义 | 当前v3.12.1源码约**5秒无primary消息/确认**才尝试连接，恢复约10分钟后关闭备用，另有连接与调度延迟；不能当成150–233ms短停的即时修复，可能明显降低快速容灾。需要用户/一级另行审批配置/服务操作及维护验证；本轮只写。 |
| 保持配置，用本次常驻数据定位异常窗口 | 不引入生产配置变化；筛出hash/时间/metrics/epoch对照证据 | 若Gauge仍2/0，无法识别实际选源；进一步逐源观察或源码打点另行指定，不擅自加日志级别/重启。 |

Robinhood官方文档描述 delayed约落后500ms，并推荐两个并列primary，同时给secondary选项：[Run a full node](https://docs.robinhood.com/chain/run-a-full-node/)。该500ms是官方描述，不是本轮实测。切换门槛与路由依据当前镜像对应的官方v3.12.1 [broadcastclients源码](https://github.com/OffchainLabs/nitro/blob/v3.12.1/broadcastclients/broadcastclients.go)及T008本地快照；按seq先路由者去重，没有消息URL标签。

待批动作：无。本轮不要求或实施任何对策变更。等待后续INBOX；第三轮期间现有只读进程按固定上限持续采样。结案时间：2026-10-08T09:17:45.886657+00:00

收尾心跳核验：2026-10-08T09:19:03.906925+00:00，常驻JSONL 8004行、392次metric、3797heads/3796feed；最新metric ok=true、两路connected=true、drop=0、头timestamp age=0.25469207763671875s；尚无end，health_event/stderr均0。证据：[resident-final-heartbeat.json](T017-logs/independent/resident-final-heartbeat.json)。
