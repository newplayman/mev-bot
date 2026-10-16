# gen 三级派发与验收防删流程

用户/一级新令 2026-10-13：每份新三级 spec 首段必须原文包含：

> 禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。

1. 原位编辑 spec/任务流程，不删除重建指令。两份当前在途 spec 已补；历史已收口 spec 作为原证保留，不追改。
2. 派发前核首段原文。任务输出每次新 UUID/新路径；已有 raw/stdout/exit/manifest/fixture 不覆写、不清理。源代码与指令的已授权原位修改不以删除重建实现。
3. 验收第一步列交付脚本与实际 diff，先 rg 所禁调用，保扫描命令、stdout/exit；命中先停用该测试版本，让执行器机械替换后安全复跑；实质内容按原证据保留，不因此否掉实质代码。不得以清缓存、测试清理或临时目录为例外；TempDir 自动 cleanup 同禁。
4. 无命中后还需检查 alias/间接 cleanup、shell命令和覆盖已有产物行为；每次复跑用新路径/open x，不能只凭文本没命中称绝对无删除。UNKNOWN 不写0，文件未损也不能抵销禁止调用。
5. 三级在通知后验收；二级不替其运行可疑脚本。既有报告/源码保持原证，修正只新版本路径，原位维护本线资格表/任务表/交接。

建议首次调用扫描正则（仅源调用/命令，不以“NO unlink”这类说明词当已执行）：
`(^|[;&|[:space:]])rm[[:space:]]|(^|[^[:alnum:]_])unlink[[:space:]]*\(|\.unlink[[:space:]]*\(|shutil\.rmtree[[:space:]]*\(|os\.remove[[:space:]]*\(|(TemporaryDirectory|TempDir)[[:space:]]*\(`
命中先停止该版本并保上下文，机械改用 mkdtemp()/keep()/into_path() 后安全复跑；真实自动清理调用不能解释为允许。输出覆盖安全另核 `open(...,w)` / write_text / 截断 / mkdir删除后重建链条，已有路径必须拒覆盖。

一级澄清落实：临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。 自动清理命中处理是测试版本机械替换；源码候选与既有测试原证保留，实质通过与否仍按独立复跑及功能反例，不因命中直接抛弃内容。

## 完成通知双通道（T132，2026-10-15T00:11Z）
- t2-notify 写 events 成功不等于 c2-gen 已收到；旧watch23:18/作者23:20已写但漏唤醒证据见REPORT-T132。
- 本线任务完成须同时 t2-notify + ops/c2/bin/c2 send gen，复用 ops/c2/gen/completion_wake.py，参数为外置实际ENDED.json或受限完成状态文件、新唯一receipt路径、<=390字符事实通知。
- CLI任务guard退出后用ENDED作证；managed任务须最终交付标记，不以初版REPORT/RESULT出现即判终版。无最终产物在截止时标DEADLINE_REVIEW_NEEDED叫醒root，不停生产、不自动续钱码。
- 根验两通道exit及实际TUI收到的消息；发失败必须留原证/报一级，不能只宣称挂了watch。本轮实测两exit0和本会话已收消息；独立65190已挂watch65674等ENDED投递。

## 用户新令（一级03:1xZ转告，登记2026-10-15T03:12:42.830671+00:00）

- 用户自行恢复codex额度；解除02:25暂停S1代码与observer设计轮，恢复已授权前置工作，不等同LIVE或生产试跑放行。三级默认agy flash-medium，重要任务允许直接flash-high；独立复核一律agy flash-high。luna仅签/发/部署代码，继续省codex，不为恢复工作新开会话。
- AMD续写只用/data2；不用/home，/data已85%不再写。家庭自建节点RPC上限可按需放开；Ohio扩用量须不拖慢追块。新增官方feed连接一律先报一级，既有本线任务不因此新连feed。
- observer仍先离线head节奏/全成本/真实producer反例设计审，再单独请批含dRPC付费额度的试跑。24只读预算待完整上界，3块/6s/30s与密钥/资金硬线不变。

## T159/T160 完成监视控制权隔离（2026-10-15T04:50:47.338158+00:00）

worker不得写ENDED/PROCESS-EXIT/guard/wake/完成通知文件；worker OUT只放交付。统一由ops/c2/gen/worker_supervisor.py在另一个唯一supervisor目录写实际OS进程STARTED/PROCESS-EXIT与双投递回执，控制目录不属于worker允许写范围。不要再watch worker OUT/ENDED.json。guard等待真实进程退出/超时终止后直接调用completion_wake.py，不以worker宣称status代替exit_code。碰撞回归supervisor-ended-collision-test-b0tvnw44已实测：worker恶意样式ENDED保留、真实exit0、两个渠道均0且本会话收到回执。无需删除旧伪ENDED。

## 用户分级验收（一级08:01Z转用户原话，2026-10-15起）

- A类：动本金、密钥加载/日志路径、原子交易外持有或移动代币的代码（含sweep/approve/owner）保留全套验收，不按“只亏gas”降类。
- B类：最坏只损gas的发送代码，须先有该合约一次A类不变量复核证据（回调鉴权、spender、利润校验位置、不得由合约余额补贴）；此后一次非作者high复核+一次真实只读预飞，按有效信封进入运行。缺不变量原证不得自行推定完成。
- C类：喂闸门的数字须至少一次非作者对原始数据抽核≥3条，留输入SHA/样本ID/原值/复算值/差值；报告措辞或复用作者判词不代替抽核。
- B/C复核最多2轮。第3轮只能一级裁“带已知问题接受”或“重写”；不得因措辞、计数口径或路径写死机械退回。实质代码缺口/危险调用保原证并明确指出，不掩饰为PASS。
- t2真钱窗口继续按本人已贴信封；版本规则改变仅用户本人在t2窗口说明，二级不代传、不更新其授权、不下启用指令。分级不等于新增交易、生产服务启停、付费试跑或读取key授权。
- 依据：docs/onchain-research/ADVISOR_LOG_CN.md#10② + 用户08:01Z转述；本线不改一级共享协议/其他线文件。

## 一级T1E交接接续（2026-10-15T09:1xZ）

- 已读docs/onchain-research/HANDOFF_20261015_T1E_CN.md及顾问#10/#11。RH慢速线BLOCK_START且≥2块存活第一优先，同块竞争次优先；本gen Base第二、单自用执行槽，不占RH/不重复接liq慢速任务。
- 交接记载用户08:05左右已本人向t2-liq/t2-c112贴分级规则并ACK；二级登记此事实，不代传版本授权、不要求用户仅因旧本线记录再贴；真实执行仍各t2自行核已贴原话/信封。
- 一级会话监控重挂职责留新一级，gen不执行交接§0的patrol/cron/一级监控重挂。alerts/REPORT照常落盘，既有批准范围独立推进，不把一级交接当新增服务或付费授权。
- 两次分析失败后一级可按交接派sonnet；gen不擅自换为未授权模型，不反复给同项加质量轮。controllerT191仍等一级裁，其他独立原输入链路可继续。

## 一级17:34/17:53/17:56执行更新（2026-10-15）
- 后续新agy作者与独审一律走 `sh ops/c2/bin/agy2 <wt> <abs spec> <abs log> high`，model=`gemini-3.8-flash` 与原生effort=`high`分开传；旧agy-task/agy-cpa入口停用保留，不再以模型名后缀冒充思考档位（一级18:43令）。旧完成产物保留，旧入口思考档位标未核。
- T234本线7个gen/非签名S0文件已获一级按用户常设令放行码+离线，t2三文件仍认本人已贴原话；不代开批。新200+2免费只读预飞窗口在代码就绪后一级放行才用，不在写码时偷发。
- RPC充值意愿使月费用不再成为缩范围或暂停实施的理由；日CU/$0.57/50-80告警/<$2停/共享429/失败计账/坏账disabled保留。实际paid试跑/新feed/生产服务启停/LIVE仍按各自批准。
- 所有长CLI须有存活的托管父进程与独立控制目录；不把nohup启动器报PID当进程/任务成功。root控制退出/截止证据并双通道wake，worker不得自行写control/ENDED/通知。


## 2026-10-15T18:11:17.083853+00:00 T237：dRPC 本地预付累计口径（覆盖 T236 provider 待办）
- 不再查询 provider 后台/Stats，不登录、不动账号凭据；本地 CU/费用原账为唯一支出口径。
- 自 10/14 预付 $10 起累计（不因跨日/月归零）：≥$7 报一级，≥$8 本地停付费，下一次最坏费用触线也先拒。日1.9M CU/$0.57、50/80%、429共享暂停、失败/重试计账、坏账disabled保持。
- 当前冻结计费闸已覆盖 $8；$7 只读检查器 drpc_local_prepaid_watch.py 已备，尚未接在线监视。任何后续付费试跑包须明确周期检查/独立告警回执，不能把“检查器存在”当成已在线告警；禁止向冻结原账追加未支持事件。
- 不因预算问题停实现/缩范围。运行/新连接/生产启停仍按既有单独授权；本条不授权启动。


## 2026-10-15T18:45:33.138250+00:00 T240：agy2 入口与完成验收
- 初次一句话冒烟PID52795/log14字节/AGY2_SMOKE_OK/进程退出实证已报一级；key仅由agy2从0600文件读入进程环境，禁止读出/写入argv/spec/log/report。不得dump环境或含环境的ps。
- 启动前用本机CLI原生model/effort，不再用旧CPA后缀。只证明参数显式传入，不宣称网络层思考预算已被独立证实。
- 每次任务保留前台托管父进程、独立控制目录与双wake，达到截止时停止本次worker的精确进程树后留证（不只让supervisor退出、也不碰其他任务/生产）。不以后台PID或完成通知当内容交付。
- 执行器档位按下方v3：agy2同任务2次不达标后升codex luna xhigh，codex同任务2次不达标再报一级sonnet；不回旧CPA/换账号绕过，验收与资金边界照旧。


## 2026-10-15T19:01:18.902597+00:00 T242：agy2 mode 未批，不绕过安全审核
- 一级报告入口--mode遗漏可能导致规划模式，仅为假设。一级修改曾被安全审核拒并回滚，待用户本人决定；本线不改agy2，不以CLI/env/配置/替代wrapper添加auto或绕过。
- 当前T241 R2继续原入口/原scope，不在途重启。按v3此为agy第2次，若不达标升codex luna xhigh第1次，不再直接sonnet；未到截止不以目录暂空判最终失败。


## 2026-10-15T19:16:02.707350+00:00 T243：执行器阶梯 v3（覆盖全部旧执行器回退规则）
- 用户19:14原话/PROTOCOL末节：档1 agy2，model=gemini-3.8-flash，原生effort=high，同任务第1/第2次；2次不达标（无交付/只计划/验不过）升档2。
- 档2 codex exec，model=gpt-6-luna，model_reasoning_effort=xhigh，同任务第1/第2次；再2次不达标才ESCALATE一级派sonnet-5.5 high，二级不自行起sonnet。
- sign/send/deploy代码直接档2 luna xhigh，仍按既有t2本人授权/角色分界，换模型不增加真钱、key或生产运行授权。
- spec歧义先修spec，同档重派不计失败；次数按同任务/各档记，跨档保任务ID。TASKS每条写档位/model/effort/第几次。执行器升级不以旧mode问题为由改agy2或绕过安全审核。
- 在途66753不重启；本次T241 R2记档1第2次。不达标后用档2第1次接同原范围，不再直接sonnet。


## 2026-10-15T19:23:39.755291+00:00 T245：一级已提交 accept-edits，替代 mode 待定事实
- 一级提交665961929现默认MODE=accept-edits，实际传--mode "$MODE"；已核源码SHA cb8be3817966f9789dae33277500923176f3a687889c435656b68c50531f7809。auto本账号不可用，不使用auto或自行绕过。gen未改入口。
- 一级已实测一句话创建文件+回SHA，本线登记为一级实测事实。此前本线ACK14B仅证响应，不补记为文件写入证明；复杂任务零计划问题是否根除UNKNOWN。
- 下一份本线agy2交付必须核真实diff/文件SHA/实际测试stdout与退出，不以计划、宣称执行、wrapper exit0替代；只出计划仍按v3计同任务该档一次不达标。作者与非作者均遵守。
- 在途T244档2/gpt-6-luna/xhigh/第1次 PID93560不重启。之后新agy2使用已批准默认accept-edits、model gemini-3.8-flash、effort high；验收/资金边界不变。

## T287 退出证据字段合同（2026-10-16）
- codex supervisor必须产exit_code及status（ARTIFACT_READY_NOT_ACCEPTED / DEADLINE_REVIEW_NEEDED），worker_exit仅历史兼容；completion_wake同时兼容真实整数worker_exit，字符串/bool/无完成证据拒绝。
- 保存并核DUAL-NOTICE.json两项delivery退出值；无回执不能声称双通知完成。T286曾因worker_exit字段在发出前被拒，511秒exit0静默，现已修复并6边界验证。实际退出不等于业务PASS，收到通知仍根验收。
