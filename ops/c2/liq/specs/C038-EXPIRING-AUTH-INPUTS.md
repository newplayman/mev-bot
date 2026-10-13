unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C038：消除授权绑定配置内的短时效报价，核对全部同类输入

来源：本轮一级 05:45Z / ops/c2/liq/INBOX.md 末节。资金路径代码例外，交 t2-liq 当前 codex luna high；不另派普通 codex 任务，不做实际激活。先核 REPORT-T034.md，再读 r011_send_prepare.py、r028_trigger_runner.py、r028_funds_path.py、r046_refresh_preflight.py、c020_controller.py、feedguard/make_c020_batch1_config.py 的对应报价/预飞/预算链路。

选择方案②：授权只绑定报价源、固定价格区间、最大报价年龄和预算规则；runner/预飞执行时只读取新鲜报价并校验区间。理由：保留用户既有日$1/累计$3约束，不用固定 ETH 上限替代 USD 硬线。区间由现有参考值推导成候选（例如±5%）并列明，最终 v5 仍由一级拟、用户授权。本任务不可把候选区间当真钱授权。
1. 固定 config 中不包含临时报价值/asof/SHA；动态报价证据另存，每次预飞只读刷新。不能仅把 3600s 放宽或跳过时效检查。交易 gas 与共享预算必须采用已绑定区间的保守上界/审过规则，不因报价下降释放已记预算；越界、坏数据、未来值/过期值、拉取失败全部 fail-closed。保留来源、时间、SHA、区间匹配证据。
2. `--rehearse` 与激活前的预飞使用同一解析/取价/校验函数；报价更新不得改变已授权 config SHA，不可临时篡改生产配置或自动重签。
3. 全面列所有日期/TTL输入：through_utc、报价、nonce、锁lease、余额快照、预飞证明、授权日期、采集/执行deadline及依赖。每项给真实代码file:line、有效期、在哪读取/刷新、fail-closed条件、授权窗口；<24h 的要动态重新核验或明示最晚执行时间。当天账本跨UTC零点必须重建的硬闸保留，不伪称配置永不过期。
4. 在新机 18.188.1.151 新的隔离暂存目录同步候选代码并核 SHA，直验 live 账本/锁/journal/配置/动态报价，演练停在激活前最后闸。只读RPC可以；不访问 ~/rh、不停长录制、不连官方feed、不加载key、不签名、不广播，不改生产部署/真实账本。
5. 演练全部PASS后，**实际经过≥65min**再次跑同一只读预飞，配置SHA不变、重新现取并校验报价、全部闸PASS。模拟clock/时移测试可额外做，但不能替代真实墙钟65min证据。
6. 等待用独立只读timer脚本，不占模型轮询；通过二级 bin/detach.sh+guardlib.sh+notify-tagged.sh 挂守护。延后动作只能预飞/读输入，不得包含 activate/sign/send/停启服务。报告第一轮时间、最早复核时间、timer PID/命令、迟后回调；到期完成报告通知二级。首次交付可以标阶段未完，≥65min完成前不得写最终DONE/全PASS。
7. 单测/回归：同一config在+65min/+24h报价仍可fresh读取；报价越界/缺失/坏值/stale均拒；config SHA稳定；日/累计gas预算不弱化；跨日账本拒；nonce/journal/lease活性直验；四/多处候选SHA pin一起更新并跑相关既有回归。用原T034配置复现旧失败，不能伪造RPC/资金结算作为真实证据。

报告先写 ops/t2/liq/REPORT-C038.md（≤40行，时间输入全表可作为单独附录），全部原始测试/演练/两个预飞日志放外置盘独立证据目录。最终由c2复跑核验后写 ops/c2/liq/REPORT-C038.md，并 [ESCALATE] 一级审；不要找用户贴授权，不要编写或发出开批/不开批指令。
代码及测试可以提交自己的明确文件，等待一级审的生产候选按既有规则保留；不 git add -A、不push、不改他人分支、不删除/重置。Mac 单进程<300MB、临时文件只外置盘；不在amd-mi50起/停作业，不访问18.191.158.48、家用路由器，不改systemd/cron/账号/网络，不碰资金/私钥/RH_LIVE_ARMED/LIVE_STOP。未知写UNKNOWN；越界写[NEED-APPROVAL]并继续独立部分。
