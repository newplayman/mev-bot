[ESCALATE] T-014 window-only 当前现场缺 session-limit halt/backstop 硬门证据；读取时机修复已部署，未启动

已完成只读诊断、验收时机修正、原26项及新增5项回归、独立复跑与节点部署/DRYRUN。`window_only_dryrun_ready=true`；`window_only_ready=false`。不能按“当前现场能通过”的交付要求标 DONE：实际未放宽的 window-only 验收仍拒绝当前现场。T-014 明确要求“不放宽”，不能把 DRYRUN exit0 当成全部证据验收通过。

完成授权修复与部署时间：2026-10-08T03:23:34.077854+00:00。三级 bprime 实现，jf 独立时序/机制核验与31项复跑；父级复核冻结字节、原26+新增5全部复跑并执行授权节点操作。未执行非 DRYRUN go/window-only/stop，未启动任何 engine/bridge，未设置 RH_LIVE_ARMED，未读取密钥。P4_WINDOW 原文件内容/mtime/inode保持在位；因此本线没有发节点 RPC，只读诊断和抽取硬门执行均RPC=0。

## 诊断：读哪个文件、何时读、实际值的证据边界

T013 helper 的 `cli_verify` 读取参数指定的 `/home/ubuntu/rhlive/bridge-state/governor/governor_state.json`，字段 `orders_total`；与当前快照路径/字段完全一致。基线文件是原 `run/canary/state/T013_LEDGER_BASELINE.json`，orders_total=26、nonce=185、原ledger104行/末seq104/26 settled。

旧 normal canary 在 SUCCESS 候选时立即调用 helper；helper 先把 Governor JSON 读入内存，再查 receipt/tx/chain/nonce，校验该早期快照，**此时 Engine/Bridge 尚未停止或 drain**。这是本线 T013 引入的验收时序错误，现已修正。

| UTC | 实际记录 |
|---|---|
| 02:48:23 | go持久基线26、nonce185；后续未重采 |
| 02:48:24.536 | bridge LEASE_GRANTED lease-1 |
| 03:10:39.759–39.896 | ledger seq105 register、106 bind_tx、107已知lease告警、108 settle |
| 03:10:39.912 | OUTCOME_ACK_SENT governor_ok=true |
| 03:10:46 | go helper报 orders_total must increase by exactly one，安全停机 |
| 03:10:46.387 | 最终 governor_state 文件mtime（27、pending={}、reserved=0） |
| 03:10:46.398 | bridge LEASE_REVOKED lease-1 |
| 03:10:46.407 | BRIDGE_DRAIN_COMPLETE |
| 03:10:47 | STOP SETTLED_ACKED27，nonce186/186，末行DONE |

当前实际计数 **27=26+1**。失败瞬间 JSON 数值未记录，不能宣称“实际读到28”；原错误只证明当时内存快照未满足严格条件。节点已部署 Governor reserve/release 原函数与 bridge lease调用摘录可复核：租约reserve会增加累计计数，真实单reserve再次增加，真实outcome只释放真实pending，lease release才减去未消耗租约计数。使用节点原函数的隔离模型得到26→27→28→28→27，支持“仍持有lease时的早期计数快照”解释；这是机制模型，**不是历史快照观测**。没有路径/字段不一致证据。

实际交易 tx `0xf0617e5da7bb9267cf62e91e577b88083c4a5f3d879ea31f585118d5368833bc`，order `lr-rhengine1791427707-17-1e773a6a51`，nonce185；ledger receipt settlement 记录块82989331、gas1,038,412,320,000 wei、结果skipped_onchain。仅作为已有首单结算/链路证据，不称盈利成交。

证据：[节点只读inventory](T014-logs/node-inventory.json)、[go原始输出](T014-logs/P4_GO.log)、[STOP原始输出](T014-logs/P4_STOP.log)、[节点Governor/bridge源码与engine.log摘录](T014-logs/node-source-timeline.json)、[独立时序复核](T014-logs/INDEPENDENT_TIMING_REVIEW_CN.md)、[节点函数机制模型与增量复核](T014-logs/INDEPENDENT_TIMING_REVIEW_SUPPLEMENT_CN.md)。后者记录早期staging SHA0499，最终冻结SHA以以下13fa及独立最终复跑证据为准。

## 最小修复与回归

- normal canary SUCCESS保持原单笔sent/outcome、账本、ACK、receipt与nonce候选检查；严格helper调用移到既有engine停止、bridge自然drain和全ledger settled检查之后、升阶之前。
- helper在RPC查询之后fresh读取Governor；结束态仍严格要求orders_total==持久基线+1，同时pending_orders为空对象、daily_gas_wei_reserved为整数0。不减去lease模拟计数、不接受最终28、不放宽账本/ACK/receipt/nonce。
- window-only复用原持久基线，不capture；其 `WINDOW_ONLY_PY` 硬门逐字节未改。stop脚本字节不变。

原26项全部通过；新增5项覆盖drain前模拟28造成旧helper失败→实际结束27通过、最终28或残留pending/reserved拒绝、RPC后fresh读取、正常验收调用在drain后、**真实**ledger105–108/基线/engine事件/ACK/最终Governor27回归。该真实数据回归的receipt/transaction/chain/nonce响应使用注明的离线mock；没有访问RPC，不能把mock称为本轮新链上查询。

三级、父级独立复制冻结字节、jf独立外置副本均31/31 exit0。证据：[三级实际命令和日志SHA](T014-staging/B-int5c/verification/commands-exits.json)、[父级31项证据](T014-logs/parent-final31-suite.json)、[父级实际输出](T014-logs/parent-final31-suite.log)、[独立最终复跑](T014-logs/independent-final-run/commands-exits-independent.json)、[独立最终报告](T014-logs/independent-final-run/INDEPENDENT_TEST_REVIEW_CN.md)。stop测试仅在独立副本重定向fixture ROOT，原/副本SHA与单行路径差异已留存，逻辑不变。

## 节点部署与DRYRUN

最终 `/home/ubuntu/rhlive/p4_go.sh` SHA256：`13fa416dcd7d49237f1d56e39b73613303328303bdcedf2c70f09787dbe2d02b`。
stop保持 `8c5f1290d388a0520978a3c779fd3269a44cfbf82d67de431aba1aaf960256ec`；engine int5c/C缓存/九项manifest/参数不变。

03:21:00Z部署：源码/staging只写 `/data/t014_deploy_20261008T032037Z/`；新版go incoming→核SHA，旧go mv到 `/home/ubuntu/rhlive/p4_go.sh.r2pre.20261008T032037Z`（inode保留、旧SHA b16ae3a9…），新版rename。stop未替换，任何原文件未删除。部署前后各两条bash-n、go DRYRUN、window-only DRYRUN、stop DRYRUN，合计10/10 exit0；SSH实际exit0，完整输出/日志hash保留。

根盘62%、/data57%；无engine/bridge/go/stop进程。原baseline、账本、Governor四文件、ACTIVE_PIDS、GO/STOP日志、canary/bridge事件、九项输入manifest逐项SHA未变；canary LIVE_STOP/CANCEL/Governor kill标记内容与mtime均保持。Governor累计27、pending={}、reserved=0；累计上限200保持，已消耗canary1后**当前剩173**，window CLI仍200。没有重置额度或改账。

证据：[实际节点部署/10项输出](T014-logs/node-deployment-proof.json)、[确定执行源码合同](T014-logs/deploy-launch-contract.json)、[父级最终SHA与状态绑定](T014-logs/parent-final-validation.json)。

## [ESCALATE] 当前 window-only 的额外硬门冲突

节点真实canary engine只有 `halted: LIVE_STOP_PRESENT`，bridge是 `RUST_HALTED: LIVE_STOP_PRESENT`；engine.log中 `[shutdown-backstop] ... SESSION_ORDERS_LIMIT_EXCEEDED ... exiting 1` 为0行。原window-only要求至少一条SESSION_ORDERS_LIMIT_EXCEEDED halted、对应backstop exit1及bridge session-limit halt。当前记录均不满足，STOP DONE/27 settled/ACK/nonce186不能替代这些原硬门。

父级只读抽取**已部署**脚本中的window验收片段，在真实节点禁用所有RPC、执行至原硬门，实际输出：`缺 SESSION_ORDERS_LIMIT_EXCEEDED halted 证据`，RPC尝试0，P4_WINDOW仍在位；这是证据核验器运行，不是非DRYRUN go。见[部署后实际硬门证据](T014-logs/node-final-window-gate-proof.json)。早退出DRYRUN全部通过只证明脚本语法和命令构造，不证明现场能升阶。

需一级裁决这组缺失证据如何处理。T-014的“不得放宽”及“不启动”使本线不能自行增加LIVE_STOP例外、伪造session/backstop记录、或重启canary获取该证据。没有其他依赖该裁决的授权工作未做；TASKS与本线状态板标等待裁决。

既存控制流边界一并记录：normal go自动升级路径不调用window-only的SESSION/backstop检查，此次未扩大范围修改；该情况不能作为当前window-only可通过的理由。

下面仅是一级解决上述硬门冲突并重新确认现场后的用户命令，**当前不可据此启动**，本线未执行：

`ssh -i ~/.ssh/aws-rh.pem ubuntu@18.191.158.48 'bash /home/ubuntu/rhlive/p4_go.sh --window-only'`
