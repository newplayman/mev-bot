[DONE] T-013

T-013 用户批准范围已交付：ACTIVE_PIDS 原文件 mv 归档；canary 与 window-only 使用同一持久基线进行增量验收；固定首轮归档 ACK 纳入 stop 全账本核验；脚本已 incoming→核 SHA→旧版 mv→rename 部署，完成本地正反例、节点两条 go 路径 DRYRUN 与只读预检。没有启动 engine/bridge，未执行 normal go/stop，未设置 RH_LIVE_ARMED，未建立或删除 P4_WINDOW。

`package_ready=true`；`startup_ready=false`。当前唯一未满足的启动前现场条件是 `/data/census_work/P4_WINDOW` 不存在；该标记由主脑负责，本任务明确禁止建立。代码与归档阻塞均已消除。真正启动时须重新检查现场与缓存有效期；本报告的预检是时间点证据。

完成时间：2026-10-08T02:41:32.248887+00:00。本次脚本实现由 bprime 三级完成，jf 独立复审；父级逐项核 SHA、复制冻结字节独立复跑并执行授权节点部署。

## 冻结脚本与基线规则

| 文件 | 节点位置 | SHA256 |
|---|---|---|
| go | /home/ubuntu/rhlive/p4_go.sh | b16ae3a9b5f1252bafc988d20912208bed029c7b7fd9bee049eab99441e72aae |
| stop | /home/ubuntu/rhlive/p4_stop.sh | 8c5f1290d388a0520978a3c779fd3269a44cfbf82d67de431aba1aaf960256ec |

B=int5c `0a743b4fa408249318db0f7a686658772be7f79e` 与 `/data/p4r2_0a743b4f/bin/rh-engine` 不变；PRE/WINDOW 均保留 `--quote-mode block-final`，minProfit=0.03、gas、K3、6 h 与第一轮参数不变。正式 R2 九项 manifest、C 税缓存及共享账本/Governor 四个文件 SHA 前后逐项一致。

go 在任何 canary/空跑 engine 启动之前，将原 ledger 完整字节、行数、末 seq、SHA、settled IDs、governor orders_total、signer 与 latest/pending nonce 保存到 `run/canary/state/T013_LEDGER_BASELINE.json`。基线使用 0600、排他创建、fsync，已有文件不覆盖；window-only 复用原文件，绝不重新 capture。本次 DRYRUN 没有创建运行基线。

普通 canary 与 window-only 均要求：基线前缀逐字节不变，整份账本的 seq/告警/settled 不变量仍成立，本轮恰好新增一笔 register→bind_tx→settle 完整订单；新订单 ACK governor_ok=true，engine/outcome、ledger、transaction/receipt、hash/from/to/executor、gas、chain、结算互相匹配。交易 nonce=基线 nonce，结算后账户 latest=pending=基线 nonce+1；governor orders_total 恰增加1。lease 只沿用原已知良性告警规则。原 halt/backstop、STOP/drain、身份校验保留。

额度不重置、不提高：节点 `orders_total=26`，累计上限仍200；启动前动态打印 `剩余额度=174`，canary1之后 window至多173。window CLI 仍200，由 Governor 累计到200时 halt。节点 pending_orders={} 是预检事实，不作为额外新 helper 条件。

## 实测测试与 stop 兼容修复

真实首轮账本前缀为30,019 bytes/104行/末seq104/26 settled，SHA `c5afbde724c50505cdb75fcdf455e7b08d1efd36f05319fca45906f84a493d0a`。本地正例在该真实前缀后拼接一笔合成订单；新增0/2、前缀改动、未settle、ACK=false以及重复bind/settle、错from/nonce/seq/governor等反例均拒绝。CLI 测试两次读取同一持久基线并核字节不变。**合成新订单与 mock RPC 不是第二轮真实交易证据。**

父级发现原 stop 只看当前 canary/window ACK，首轮目录归档后会误报旧26单 `UNACKED 26`。最终小修仅增加已核验的固定 `run/r1_archive_20261008T015950Z/{canary,window}/bridge_out/bridge_events.jsonl`，连同当前两阶段日志，保留全账本结算/ACK/drain 等校验，不递归扫描任意目录。实际首轮 ACK 投影（canary1+window25）用于离线 fixture：旧逻辑 UNACKED26，新版 SETTLED_ACKED27；缺旧ACK、缺新ACK、false ACK、坏归档JSON均拒绝。

- 三级联合26/26通过，go/stop bash-n、go/window-only/stop DRYRUN全部exit0：[final6命令与日志索引](T013-staging/B-int5c/verification/commands-exits-final6.json)。
- 父级复制冻结字节到外置隔离目录独立复跑26/26：[命令、SHA与退出证据](T013-logs/parent-final26-suite.json)、[实际输出](T013-logs/parent-final26-suite.log)。
- 独立复审go及20项测试：[复审](T013-logs/FINAL_PACKAGE_REVIEW_CN.md)，[勘误](T013-logs/FINAL_PACKAGE_REVIEW_ERRATA_CN.md)更正 pending_orders 描述与归档授权来源；独立stop6/6：[stop复审](T013-logs/STOP_COMPAT_REVIEW_CN.md)。

## 节点部署与最终只读预检

首阶段02:28Z：ACTIVE_PIDS 原文件 mv 到 `/home/ubuntu/rhlive/run/r1_archive_20261008T015950Z/ACTIVE_PIDS`，inode/字节保持；SHA `18433eec4c00231bcd3b979030d193095898d8329ce490d583b3d1b4281cf1e7`。旧 go/stop 分别保留为 `*.r2pre.20261008T022621Z`，新go部署；当时stop仍原版本。第二阶段02:39Z只替换stop，原版本保留为 `p4_stop.sh.r2pre.20261008T023837Z`。所有原文件保留，无删除/覆盖归档。两阶段 staging 均在 `/data/t013_deploy_<ts>`，没有把构建/闸门写根盘。

每阶段部署前后均实跑两条 bash-n + go DRYRUN + window-only DRYRUN + stop DRYRUN，各10/10 exit0。SSH 实际exit0；原始stdout/stderr与日志SHA在[首部署证据](T013-logs/node-deployment-proof.json)、[最终stop部署证据](T013-logs/node-stop-compat-deployment-proof.json)，确定执行源码与SHA在[最终部署合同](T013-logs/stop-compat-deploy-contract.json)。最终go与stop字节匹配本地冻结源，共享state/九输入/manifest哈希仍一致。

最终预检 2026-10-08T02:39:21.846808+00:00：根盘62%、/data57%；chain4663；signer `0x25Fdb76Eb2208a6f03231eF3FC8076cAbd316726`；executor `0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D`，与canary/window配置一致；nonce latest=pending=185；EOA余额2,605,817,260,271,870 wei；key仅stat，存在、0600、uid1000，未读内容；无engine/bridge/go/stop进程。P4_WINDOW不存在，各次只读RPC前均检查标记、保留2s节点健康护栏。

C缓存SHA `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc`，1524项OK，严格UTC时间校验 errors=[]，最早expiry `2026-10-08T18:10:28.472655Z`，预检剩余约15.52h≥6.5h，未刷新时间戳。详见[最终只读预检原始输出](T013-logs/node-final-readonly-preflight-after-stop.json)。

最终 ACTIVE/CANCEL/旧canary与window LIVE_STOP/governor kill 全部不在原触发路径，原零交易重试分支当前条件为false；首轮归档及账本保持。第一次实际 canary 若无机会而留下本轮 STOP/基线，既有恢复路径会拒绝自动清账重试；该边界需届时另行核验与裁决，当前不扩大自动恢复范围。

汇总SHA、测试与部署绑定：[父级最终验收索引](T013-logs/parent-final-validation.json)。TASKS 与状态板本线已更新，等待下一条 INBOX。

以下命令仅供用户在主脑建立 P4_WINDOW、确认新鲜启动前检查后执行，本线未执行：

`ssh -i ~/.ssh/aws-rh.pem ubuntu@18.191.158.48 'bash /home/ubuntu/rhlive/p4_go.sh'`
