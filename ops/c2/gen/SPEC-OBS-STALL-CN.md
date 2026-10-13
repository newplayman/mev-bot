unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是 c2-gen 的三级 agy gemini-3.8-flash-medium。仅执行 C-OBS-STALL：只读诊断+独立worktree本地修复与mock测试，不动生产。不能派下级。
最新用户要求：observer在新机PID438283与U26D PID1463113自10/12 21:48Z停滞，免费publicnode getLogs403 archive / base_org429，不得改用key2，生产变更前[ESCALATE]。本任务采用agy medium，失败一次后由二级决定升high；你不能自行升档或换codex。
任务细节：
1. 只读核对新机~/base/c112/run_7d/runtime/heartbeat.json、gate.json、stderr.log尾部、out/下liquidations/positions_liq尾行与文件元数据；U26D /home/u00/mev-research/gen/c112_base_shadow/run_7d/ 同样。SSH新机ubuntu@18.188.1.151 -i ~/.ssh/aws-rh.pem；U26D用ssh u26d。只读进程字段限定PID、comm、RSS、etime；不能读取所有进程命令行或env（可能有秘密）。不读任何钱包/私钥，不碰节点18.191.158.48、~/rh、家庭路由、官方feed、生产服务/systemd/cron/防火墙。
2. 一级证据是线索而非你已实测：新机last_processed_block52526187，U26D52526120，05:32Z链头52540103，落后13916块约7.7h；publicnode archive403、base_org429；新机错误3789次，key2请求0。不要直接复制为本次实测数字，必须保存原始摘录与UTC。目录可能有不同子路径，rg --files按名称查，禁通读海量日志/复制全量大数据。
3. 核源码控制流：为何单块失败让cursor永久停住，不按链头恢复；RPC退避/429处理/endpoint轮转和getLogs范围，错误类型如何分类。源代码未在ART必然存在，先只读本机 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-c112-base-shadow/tools/onchain_research/gen_c112_base_shadow.py 与 tests/test_gen_c112_base_shadow.py；以U26D/新机实际部署文件的SHA确认是否有不同版本。旧worktree只读，必要单文件复制到你的独立worktreetools/onchain_research/，不得修改旧worktree。
4. 只从U26D做微量免费端点诊断（现有observer端点，不换IP/代理/新机绕过限制）。每端点<=20、总<=40请求，串行<=0.2rps，失败后退避>=10s；禁止key2/付费API/签名或广播RPC。探测eth_blockNumber与head-N getLogs，记录HTTP状态、RPC错误和样本区间。区分确认阈值与已测上下界，不能少数样本声称精确N；429测得速率不是全局限速真值。被明确服务拒绝的archive403，只测少量近端合法查询；不要换身份/IP逃避。
5. 修复仅本地：配置化免费端点追赶策略，连续停滞超阈值时记录显式缺口[from,to]、跳至head附近继续；heartbeat含head_block/lag_blocks/last_success时间/缺口状态。历史缺口不能记成0清算；cursor恢复与缺口日志须持久化/可重启，缺口区间不重叠、不跳过健康进度、不倒退、不丢失败块边界，不将未完成块误记完成。心跳新不等于数据新。规划免费归档补数路径，找不到则UNKNOWN，不使用RH节点补Base。
6. 测试有意义的mock：永久archive403、临时429可恢复、链头读取失败不盲跳、重启cursor/缺口可恢复、正常追赶不跳、缺口起终边界、heartbeat新却链头落后；不能测试镜像实现。生产文件/配置/开关/进程均不得改变，不上传补丁或重启。
7. 缺口影响：分S0在线链路召回、G4离线已证结果、7d影子窗口列哪些可保留、哪些无效、哪些必须补数；既有G5离线历史事件不因observer停滞自动全作废。健康样本必须按源块/链头新鲜度判定，不用heartbeat更新时间。重点指出10/12 21:48后无记录不能证明无清算。
8. 日志/临时/原始数据只放DATA（下文）；TMPDIR外置；Mac轻量每进程<300MB，不运行重活或安装大依赖。没有删除权限，禁任何rm/删除文件/目录、git reset/forcepush/他人分支。原始错误信息要脱敏，token/env只按引用。禁止输出密钥或带tokenURL。只git status/diff/hash，别提交，由二级核实后提交。
9. 交付本工作树ops/c2/gen/REPORT-OBS-STALL.md <=40行，首行[ESCALATE]，副本写DATA；列原始证据路径/命令/源码file:line/测试命令与尾行/改动blob SHA/部署候选步骤与待批准项；DATA写change.patch/git-status.txt/blob-manifest.json。如执行器服务断连或429资源错误，保存日志并报告，不能自换执行器。
10. 最多60分钟；诊断不足不能编数字，部分结果+UNKNOWN。发t2-notify[ESCALATE] C-OBS-STALL 诊断交付待生产裁决；不实际动生产。

独立worktree：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-c112-observer-stall-20261013
DATA：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-stall-20261013
TMPDIR：/Volumes/My Passport/Local-Migrations/codex-t2/tmp
