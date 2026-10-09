[DONE] T-012 — 授权部署与DRYRUN完成；[ESCALATE] 第二轮启动兼容性待一级裁决

完成时间UTC：2026-10-08T02:05:16.635471+00:00。B=int5c已部署到rhlive；首轮目录、指定停止标记及旧脚本已mv保留，未删除。**当前尚不能启动第二轮**：保留首轮账本与原go验收规则冲突，见第4节。未运行任何go/stop非DRYRUN路径，未启动engine/bridge或武装/交易。

## 1. 冻结包与正式输入

候选：int5c `0a743b4fa408249318db0f7a686658772be7f79e`（实测9c6884f0+int5 b56d9075）。engine物理路径 `/data/p4r2_0a743b4f/bin/rh-engine`，实机SHA256 `955bef8dc15df44af8e68fadce09fee2210398dca1c90783518dc0ad75a5d028`，build-info features=[live]、release、test_bypasses_compiled=false；未改引擎源或重建binary。

| 实际已部署文件 | SHA256 |
|---|---|
| `/home/ubuntu/rhlive/p4_go.sh` | `311532d7eb2570090c71cceb2e45b64f212d66a63fd4a6ff2f1943de18cdf807` |
| `/home/ubuntu/rhlive/p4_stop.sh` | `21e983573fb75191f771a6d1f84bfd04e8f243fd4fb299a96f98ce13e03ff356` |
| `/home/ubuntu/rhlive/inputs/FORMAL_INPUT_MANIFEST_R2.json` | `7b47edb85fe2a95ae459df70d0942233ee15cbb3052ea1377fdad095e3c73bc5` |
| `/home/ubuntu/rhlive/inputs/rh_tax_probe_cache.engine.20261008c.json` | `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc` |

go/stop权限700，manifest/cache600；旧脚本分别保留为 `p4_go.sh.r1.20261008T015950Z`、`p4_stop.sh.r1.20261008T015950Z`。新版先写同目录incoming、核SHA后rename。旧20261007a税缓存和旧manifest保留。

R2 manifest的assembled_files_sha256恰九项：两份signer limits、plan_config、live_limits.v3、pool_whitelist、watchlist、pair_persistence、P4_USER_COMMANDS，以及新C缓存。八项旧公开输入在部署前/后实际逐字hash匹配、未修改；C用新文件名复制到inputs。`P4_USER_COMMANDS.sh`仍是首轮历史参考，metadata标historical_reference_only，**不是本轮入口，不要运行它**。approved=true对应T012选B/部署批准，不代表第4节兼容门已通过。

仅B解除staging exit78；go读新manifest，PRE_ENGINE_CMD和WINDOW_ENGINE_CMD都显式block-final，启动前验证binary SHA。minProfit0.03 USD、canary1/gas2e14、window参数200/6h/gas2e15、ETH2577.5、K3五项时序及原ACK/ledger/nonce/看门狗/stop流程保持。税TTL门按T012加强：逐条要求UTC且非未来时间戳，以固定24h算expiry，最早覆盖启动后6.5h。最小diff与本地命令见 [冻结包](T012-staging/B-int5c/README_CN.md)、[命令索引](T012-staging/B-int5c/verification/commands-exits.json)、[独立复审](T012-logs/FINAL_PACKAGE_REVIEW_CN.md)。

## 2. 首轮归档及账本保持

只读实证：STOP末行DONE、stage=window、无相关进程；首轮canary1+window25，共26 sent/outcome，bridge ACK全匹配；26笔实际receipt/executor/from/hash/gas与settled ledger闭合，seq连续104；nonce159..184，当前185/185；Governor pending为空/reserved gas0。所有待归档标记mtime≤16:15:34Z第一轮p4_stop完成时刻，window LIVE_STOP与governor kill由该次p4_stop写入。详见 [原始停止及回执预检](T012-logs/node-preflight.json)。

实际归档目录：`/home/ubuntu/rhlive/run/r1_archive_20261008T015950Z`。mv了run/canary、run/window（内含window LIVE_STOP）、CANCEL_AUTO_WINDOW及确认归属的Governor-TRADING_KILL_SWITCH。当前canary LIVE_STOP早已由首轮T006归档，本轮没有虚构或再移一个标志。rename前后inode保持，无删除。

ACTIVE_PIDS不在T012明确列出的目录/停止标记范围，故原件保留；历史P4_GO/P4_STOP日志未改。bridge-state中的ledger/governor/audit/snapshot均逐字未变：ledger SHA256 `c5afbde724c50505cdb75fcdf455e7b08d1efd36f05319fca45906f84a493d0a`，governor_state SHA256 `d6be64c39a1df18fa43d83b417a005e32c034bd95491cec0bceec58853b4d310`。没有清账、改账或重置额度/计数。

本轮节点暂存及验证日志在 `/data/t012_deploy_20261008T015950Z`；rhlive只写本任务授权的小文件及缓存/归档，不向根盘放源码/闸门/构建。根盘实际前后均62%，/data57%；没有越过85%继续执行。

## 3. 实跑DRYRUN与只读预检

节点暂存部署前与rhlive部署后各5项，共10/10 exit0：两份bash-n、go DRYRUN、go --window-only DRYRUN、stop DRYRUN。实际env中P4_DRYRUN=1，并去掉RH_LIVE_ARMED/LIVE_TRADING/BASH_ENV/ENV；DRYRUN为第一分支，仅打印，无RPC/文件创建/密钥复制/武装/启停。其打印中的armed环境和启动命令只是文本，未执行。完整argv/env/stdout/stderr/logsha见 [实际部署证明](T012-logs/node-deployment-proof.json)，并有 `node-script-check-0.log` 至 `-9.log`。

本地5份bash-n/DRYRUN日志实际exit0及SHA均由父级复核；第6项静态合同记录无独立log，不冒充第6份运行日志。缓存严格UTC/非未来/6.5h验证由root节点实际重复核验。最新只读预检UTC `2026-10-08T02:01:20.287834+00:00`：

| 项目 | 实际结果 |
|---|---|
| signer配置地址 | `0x25Fdb76Eb2208a6f03231eF3FC8076cAbd316726`；未读私钥推导 |
| chain / nonce | 4663；latest=185、pending=185 |
| EOA余额 | 2605817260271870 wei（约0.002606 ETH，>5e14wei） |
| signer.key | 存在、0600、uid1000；只stat、不读内容 |
| executor | `0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D`，两份signer limits一致 |
| 根盘 / data | 62% / 57% |
| 进程 | 部署前后rh-engine/bridge/go/stop均0，未启动任何进程 |
| P4_WINDOW | absent，本任务未建删/改动 |
| C缓存 | 1524 OK、timestamp_errors=[]；最早expiry `2026-10-08T18:10:28.472655Z` |
| 剩余时效 | 16.152小时，≥6.5小时；未续写探针时间戳 |

首轮收尾预检31次只读RPC，最大0.020885s；最终5项账户/链头只读RPC再次通过。保留P4 marker与2s健康护栏。证据：[最终只读预检](T012-logs/node-final-readonly-preflight.json)、[父级最终核验](T012-logs/parent-final-validation.json)。

root执行确定性wrapper，三级只在Mac定稿/复审。实际执行版deploy_node_executed_v2.py及SSH exit0、payload/source SHA绑定见 [部署来源](T012-logs/deploy-launch-contract-final.json)；旧准备版deploy_node_executed.py未执行，复审后收窄ACTIVE_PIDS归档范围，保留原件不删除。本轮未碰~/rh、未读取/打印私钥、未启动/停止生产服务或交易进程、未设RH_LIVE_ARMED、未删除文件。live-trading-gate技能仅用于预检及限额合同；下面升级依据来自T012任务约束和真实代码/账本。

## 4. [ESCALATE] 第二轮启动硬阻塞，同批报一级

T012要求保留首轮账本，并保持第一轮go业务逻辑；现脚本有第一轮空账本假设，故DRYRUN通过不能代表第二轮就绪：

1. 保留的ACTIVE_PIDS会触发普通go“失败且零交易旧现场”分支，该分支要求ledger为空/governor orders_total=0。实际104行/26 settled/累计26，必在实际engine启动前拒绝。需明确首轮已结算现场识别及ACTIVE_PIDS归档规则，不能整目录重置bridge-state。
2. 即便解决旧现场分支，正常canary验收与window-only路径均要求整个共享ledger只含唯一canary。旧26+新canary1=27，不可能满足。真实旧26单反例已执行exit1，见 [账本反例](T012-logs/preserved-ledger-single-canary-counterexample.log)。建议后续批准按“全账本序号/告警/已结算不变量仍检查，本轮新增恰一笔且ACK/receipt/nonce匹配”修复，并补旧26+新1正反例。本轮未擅改该门。
3. bridge固定355bf057的跨日逻辑只重置daily gas/loss/date，不重置orders_total。共享200累计上限、旧26保留时剩174，新canary后剩173，不能承诺本轮199或200个window订单。见 [额度语义](T012-logs/governor-budget-preservation.json)。本轮不重置计数、不提高限额，需一级裁决本轮预算合同及授权实现。

上述三项同批裁决；已完成的部署无需再批。现场无活动进程，保留ACTIVE_PIDS令现有go保护门先行拒绝。真实启动时仍须复验TTL/nonce/余额/进程/根盘，并由主脑建立P4_WINDOW。本报告DONE仅表示明确授权的部署与预检工作完成，startup_ready=false。

## 用户后续一行启动命令

**仅在上述兼容性修复获批并验收、主脑已建P4_WINDOW后执行；当前不要执行。** 本任务未运行以下命令：

```bash
ssh -i ~/.ssh/aws-rh.pem ubuntu@18.191.158.48 'bash /home/ubuntu/rhlive/p4_go.sh'
```
