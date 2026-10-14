[DONE] DRPC-FREEKEY 试跑准备方案；实施等待 adapter 离线测试与独立复核 ACCEPT。

范围：仅新机 observer eth_call keyed；不动 S0/908277/U26D/S1。R6 BLOCKED 已收尾，按一级预授权不等 R7；若 R7 同时执行，S1 公共 1 rps 不变，keyed 独立 namespace，dRPC 同族共享 429 暂停。
基线：精确 PID 3593900、源 4fb7cb86d93b8c63769370c218ab2bbd44c400cb77a986e67c7a107f07b8d357。应用前重新核 PID、SHA、实际运行参数、runtime/gaps/cursor，任何漂移先核实；完整原源+配置+状态快照追加至新备份目录，绝不删除或覆盖重建。缺口数据与 offset 不重置。
准入：150 行 core SHA 044d7d9ea78c32b6f18887bca3dca02d5f7e74b05f23e58ba056c17a7903cb87 冻结；真实 ConnectionGate/main→core→mock transport 全测、排队间隔/暂停后 0 dispatch/429/泄露反例通过，再独立复核。默认 disabled，显式 profile 才启用，严格 enabled JSON true/key_type Free。URL 仅引用 /home/ubuntu/.secrets/drpc_base_free_url（0600），绝不输出值、进 argv 或日志；原 SHA8=3cedf35a。部署重核仅权限和 SHA8。
本地日闸 1.9M CU/$0.57、月 $17 不抬；Free 模式费用 $0，所有实际发送失败仍累计 20 CU，永不回退。缺/坏账 disabled。新账用行政显式 seq1/20CU/$0 保守种子，标为非 HTTP；真实 physical dispatch 分母从 transport trace 计算。不得将行政种子计真实请求。
实施：新路径暂存与 0RPC 加载自检后，只换精确 observer PID；启 --no-key2 + profile 路径；保 public 原配置/共享 gate。新的 observer PID 同步到 Mac 同步器/退出守护；不混未批准 HB 补丁。保 4fb7 为回滚目标。
采集：部署前一次及 10/30min 各一次公共 eth_blockNumber，照公共共享 ≤1rps 计账，不使用 S1 独立 ledger；用当前链头−实时 cursor 算真 lag，不用旧 HB lag0。30min 内每 30s 只读 cursor/heartbeat/gaps/gate/transport trace，记录本地读取 UTC 与远端状态 UTC；后续 24h 每分钟只读状态，每 10min 限速取一次 head。无 head、状态旧或监视中断记 UNKNOWN，不称达标。
指标：429 / 真 physical attempts，408 单列；keyed 与 public 请求分开；持续 rps 和实际最小 dispatch 间隔；cursor 推进、head/lag 时间序列；gaps_count 与 missing_blocks_total；CU/本地日月闸、预算暂停、CPU/RSS/全史账扫描耗时。跨日不清 trial 总计。阶段未知 lag 保守 ≤1.5rps；真 lag>=150 才可 ≤3.5，跟头 ≤1.5；1.5 是上限非持续目标，日 1.9M 闸优先。
回滚：30min 内真 lag 不下降、429>1%、或任何 gaps 增加，立即按预授权回 4fb7 并 ESCALATE；暂停端点 600s 内 dispatch 增量须 0，公共 dRPC 不绕同族暂停，可回 publicnode。依本地 hard gate 到限停止 keyed 回公共。回滚保全部新增账/指标，不撤销 CU。
24h 达标：429<1%、最终追平 lag<150 且进度稳定，未新增 gaps。若缺指标不能 PASS。免费 key 仍 2s 服务超时，不假保证解决大请求 408；失败按证据判断是否建议用户升级付费，不自动升级或读取其他 key。

## 一级04:53Z顺序覆盖
先按HB-only授权4fb7→e8c1fbf7部署并过10min（HB age<30s/cursor推进/paused dispatch0/gaps不增）。通过后FREEKEY最终集成以e8为基线，独立复核对完整集成源，不再把4fb7-only运输直接部署；失败回4fb7并ESCALATE，FREEKEY顺延。R7实际冒烟在跑则推迟部署。回滚4fb7的预授权保持。

## 一级07:15Z新残余scope与执行入口（2026-10-14T07:19:51.122139+00:00）

已批准transport<=30行两点修复，以e8完整集成为基线；SPEC-DRPC-FREEKEY-RESIDUAL-30-CN.md，当前worker52076/guard52072。独立复核ACCEPT才按预授权部署；R8实际冒烟在跑时推迟收尾。07:18Z只读核3861218/e8活、HB3.669s/cursor52579095/gaps1；不把cachedlag当当前链头。源/精确PID部署前仍重核，S0/S1/U26D不动。
