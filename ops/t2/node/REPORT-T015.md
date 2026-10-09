[DONE] T-015

`startup_ready=true`（截至2026-10-08T03:31:24.583273+00:00，入口是正常 `p4_go.sh`）。本次 canary 现场与指定 stop 标记已按条件 mv 归档；stop 只新增固定 r2a ACK 路径；normal go DRYRUN 和只读预检已通过。没有为 window-only 加例外，没有启动 engine/bridge 或执行非 DRYRUN go/stop；P4_WINDOW原文件保持在位。

完成时间：2026-10-08T03:33:50.345074+00:00。go保留T-014读取时机修复，用户正常重跑将建立新canary基线108行/27单/nonce186；额度不重置，剩173，新canary1后window至多172，window CLI仍200、6h。当前准备状态是时间点证据，实际go仍会执行原启动硬门与新基线排他capture。

## 归档条件与实际 mv

归档前只读现场：P4_STOP本轮03:10:46Z、PID2864106记录写入停止标记，stage=canary与ACTIVE_PIDS的GO2858590/Engine2858638/Bridge2858659一致；03:10:47Z为SETTLED_ACKED27、nonce186/186并末行DONE。无engine/bridge/go/stop进程；Governor累计27、pending={}、reserved gas=0；ledger108行/末seq108/27笔全settled。

CANCEL、canary LIVE_STOP、Governor kill的mtime在03:10:46.369–.392Z，均满足T015的≥03:10:46Z并早于STOP完成时间；日志证实由本次p4_stop写入。目标新目录原不存在。

实际归档目录：`/home/ubuntu/rhlive/run/r2a_archive_20261008T032454Z/`。03:31:13Z完成：

| 原路径（相对rhlive） | 归档路径（相对r2a目录） |
|---|---|
| run/canary（含旧基线与本次LIVE_STOP） | canary |
| run/ACTIVE_PIDS | ACTIVE_PIDS |
| run/CANCEL_AUTO_WINDOW | CANCEL_AUTO_WINDOW |
| bridge-state/governor/TRADING_KILL_SWITCH | Governor-TRADING_KILL_SWITCH |

目录与文件一律rename/mv，inode保留；canary整棵文件树SHA/mtime/inode逐项保持。首轮r1归档保持。共享ledger、receipt_ledger_snapshot、governor_state、governor_audit四文件SHA完全未变；只移动上述明确授权kill marker，没有改账本/Governor数据。P4_GO/P4_STOP日志保留、九项输入manifest与engine不变。旧canary/ACTIVE/CANCEL/kill已离开原触发路径，normal go旧零交易恢复分支的各触发条件均false；运行路径下旧基线不再存在。

保留原空 `run/window/state` 目录，内部无文件或STOP，目录inode保持；不擅自归档或删除未授权目录。首次部署护栏误要求window目录完全不存在，在任何节点写入之前退出；随后只读证实为空、修正为无运行文件/STOP检查，成功重跑。失败stdout/stderr、执行源码与[空目录证据](T015-logs/node-window-directory-proof.json)保留，无删除。

## 固定 ACK 清单与冻结部署

stop在当前canary/window和固定r1 canary/window之外，仅增加：

`run/r2a_archive_20261008T032454Z/canary/bridge_out/bridge_events.jsonl`

不递归搜索、不允许其他归档目录替代ACK；全账本seq/settled/ACK规则、drain和进程身份校验未改。window-only的SESSION/backstop硬门原样保留，本轮按照一级裁决改走normal canary→自动window路径。

| 脚本（/home/ubuntu/rhlive） | SHA256 |
|---|---|
| p4_go.sh | 13fa416dcd7d49237f1d56e39b73613303328303bdcedf2c70f09787dbe2d02b |
| p4_stop.sh | 50eecc66c71a098cac9d95b5e7b8af893a517ad33226fcf194768bce7fc51506 |

go与T014逐字节相同，原已部署文件不重写；stop incoming→核SHA，旧stop mv到 `p4_stop.sh.r2pre.20261008T032454Z`，新版rename部署。源码/staging与日志仅写 `/data/t015_deploy_20261008T032454Z/`，未写节点根盘构建目录；所有旧脚本保留。

B=int5c `0a743b4f`、engine `/data/p4r2_0a743b4f/bin/rh-engine`及其955bef8d…SHA保持；PRE/WINDOW仍block-final，minProfit0.03、gas/K3/200/6h等参数不变；正式manifest SHA `7b47edb85fe2a95ae459df70d0942233ee15cbb3052ea1377fdad095e3c73bc5`与九项输入匹配。

## 命令实证与回归

原T01431项 + 新fresh capture1项 + r2a ACK7项，**39/39**通过；三级、父级独立复制冻结字节、jf外置独立副本全部实际exit0。真实27单账本/108行和真实r2a ACK投影后拼接一笔合成新订单：旧stop UNACKED1，新stop SETTLED_ACKED28；缺r2a/缺当前新单ACK、false ACK、坏r2a JSON、未许可目录ACK等反例均拒绝。这是离线fixture，**没有第二笔真实canary或真实28单运行**。

fresh capture离线回归从实际108行/27单及mock RPC nonce186创建隔离新基线108/27/186，核剩173、下一canary后172，归档旧基线字节不改。节点没有执行capture，运行新基线由用户normal go启动时按现有逻辑创建；当前runtime baseline不存在正是正常重跑所需现场条件。

节点部署前后各两条bash-n、normal go DRYRUN、window-only DRYRUN、stop DRYRUN，**10/10 exit0**；window-only DRYRUN仅作语法/构造验证，本轮用户入口为normal。节点只读抽取stop ledger_status在归档前/后共3次实际SETTLED_ACKED27/exit0，证明r2a归档后历史ACK仍可完整核验；没有运行实际stop生命周期或发送信号。

证据：[三级命令与日志SHA](T015-staging/B-int5c/verification/commands-exits.json)、[父级39项复跑](T015-logs/parent-final39-suite.json)、[实际完整输出](T015-logs/parent-final39-suite.log)、[独立最终复审](T015-logs/INDEPENDENT_FINAL_REVIEW_CN.md)、[独立39项命令与输入SHA](T015-logs/independent-commands-exits.json)、[节点归档/部署/10项输出及全账本ACK实证](T015-logs/node-deployment-proof.json)、[确定执行源码合同](T015-logs/deploy-launch-contract.json)。

## 最终只读预检与状态

2026-10-08T03:31:24.583273+00:00：chain4663，nonce latest=pending=186；EOA余额2,604,778,847,951,870 wei；signer `0x25Fdb76Eb2208a6f03231eF3FC8076cAbd316726`，executor `0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D` 与canary/window配置一致；key仅stat，存在、0600、uid1000，未读内容。根盘62%、/data57%，无engine/bridge/go/stop进程。

C缓存生产输入SHA `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc`，1524项OK，严格UTC/非未来timestamp errors=[]，最早expiry `2026-10-08T18:10:28.472655Z`，剩约14.65h≥6.5h。未刷新时间戳。P4_WINDOW的内容SHA、mtime及inode在归档部署前后保持一致。

只读RPC严格限T015第3项指定的启动预检5请求（chainId、nonce latest/pending、balance、latest head），各次确认P4_WINDOW仍在位、2s健康护栏，head lag约0.607s。该任务明确授权在P4_WINDOW在位时做这组启动预检；研究/普查RPC仍停止，没有跑trace、普查或扩大负载。

[只读预检原始输出](T015-logs/node-final-readonly-preflight.json)、[实际退出码与限定授权](T015-logs/preflight-exit.json)、[父级最终SHA绑定与startup_ready](T015-logs/parent-final-validation.json)。T014的window-only例外裁决已通过T015正常重跑路线解决，原T014报告保留；TASKS与本线状态板更新完成，等待INBOX。

用户正常重跑命令（本线未执行）：

`ssh -i ~/.ssh/aws-rh.pem ubuntu@18.191.158.48 'bash /home/ubuntu/rhlive/p4_go.sh'`
