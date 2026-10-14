unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
R9最高优先，一级2026-10-14T10:27Z明确批准。执行器=t2-c112 codex gpt-6-luna high；只写码+离线测试。真实RPC由c2验收后在新机冻结stage执行唯一只读全路径dry-run，任何root/worker均不得读钱包key、签名、广播/估算交易已提交、开启LIVE。12:00Z代码+独立复核+实际dry-run全过+原文ESCALATE；建议11:05代码/11:20复核/11:40真实dryrun。

唯一基线：最终R8 commit2fcfc956c9f7fcce87c1b364844bd6a7ff4f34dc，sender SHA5917a293b7a6d7130f3eeb4ba70fc5a049c3ed835b83db34e7c985928892fe85；2250ae1c/ae32044候选不继承、不合入。原WT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c112-r8-physical-prep-ba75d51c18814044a9a5ab2becbbceb9 仅只读；新独立WT及新外置证目录，不能改旧stage/manifest/现有branch。同task只你一位代码作者，c2只review/freeze，避免R8重复实现冲突。先实际起worker，回agent ID/OS PID（能核实才写）/guard/路径/模型；MCP子代理无OS PID要如实标N/A，不能用早退shell PID冒worker。

触发缺陷：sender.main --smoke先跑smoke_stop_before_sign(640起)，其signal_freshness现要求模板signal.block==预飞块且预飞块距latest<=30；模板52567618陈旧，没到1542的自取逻辑。R9必须修改真正CLI路径，不只改_submit_fast或测试fixture。

范围：smoke预飞在运行时latest/预飞块上真实读取固定Morpho position+market并构造当前signal，模板signal.block/时间/快照状态一律不参与smoke freshness。模板仅供已钉market/borrower/calldata结构；必须核目标常量、registry/参数/硬过滤、calldata SHA fc430afa155960fb685e7d8202e50173981c8de42325cb9ae08c75b953e62893（gas200000/nonce/owner不变），不能以“忽略snapshot”为名跳过registry或篡改size/路由/固定健康早退。position空/数据坏/健康非0xddeb79ba即FAIL，当前signal须来自实读而非把模板旧block改成latest。
其余资金/正常LIVE/费用/止损/确认15/82+300/物理1.05/祖先/签时5块/墙钟+mono闸均原样；R9只能窄改smoke前置signal与真实只读全路径能力，若必须拆函数重用可明确贴diff说明，不能另加参数优化。

真实全路径dry-run（必须由本版CLI提供明确只读标志；优先补强已有--smoke --stop-before-sign）：与未来真实执行复用同一预飞→当前signal→健康→准备nonce/余额/GPO/codehash→最后latest/canonical/时间闸代码，直到account.sign_transaction前唯一停止点；不得只用老smoke_stop_before_sign返回即声称整个签前路径PASS。dry-run没有send approval也能读公共状态，但任何load_key/Account.from_key/sign/broadcast都禁止；要有显式key读取审计/发送方法白名单（禁止eth_sendRawTransaction等）/0sign+0broadcast证明。可以传固定公开owner identity供nonce/余额查询，不能伪造RPC结果/绕过已有gate。所有真实物理HTTP含失败走原R5账本、publicnode/drpc共享<=1rps、禁key2/keyed/paid，不新建/清空profile。
逐步trace必须显示真正走过预飞、自取position+market、健康selector、codehash/owner/nonce(latest=pending)/余额美元与floor、费用上界(含L1)、83/82签前预算闸、canonical/时间lag/stop_before_sign，每step标PASS/FAIL/UNKNOWN且请求序号/读块/HTTP或rawSHA关联；旧snapshot/缓存值非实测不能标PASS。dry-run不许消费正式round/dedup/fees/results/attempts，不制造已发记录或清STOP；RPC ledger/raw增加是获批预期。若需要签前预算reservation，退出时只能释放本次标识，不能清他人reservation、不减已用请求。

预算：原R5 profile S1-SMOKE-EXEC-R5-20261013T1954Z /limit300，真实基线73已用（执行前重核）；计入新dry-run所有物理HTTP。一级要求dry-run后剩余>=82+一笔完整路径；按含收尾完整路径82保守规划留>=164（干跑最多63新请求，先静态规划/反例0RPC，计数超过不得继续）。如果你的完整路径边界不同或不能在该余量达成，报告精确上下界/所需请求并ESCALATE，不能扩大300或偷开账本、不能带不足原文。最后原文要写真实当前used/remaining而非旧73。

离线测试：172原全量+新增CLI集成，陈旧模板52567618用真实录制73fixture（自取状态synthetic另明示）跑实际main预飞并走到最后dry stop；模板未来block/缺signal均不应人工改模板；真实position空/坏/selector错、owner/codehash/nonce差、GPO未知、费用超限、时钟坏/reorg/签时>5、预算不足各0key/sign/send；证明真正旧预飞“==模板且30”反例翻转。run/load_key不得被stub成PASS隐藏未达到步骤；只HTTP响应/sign发送边界可mock，identity公开owner可注入。4相位*2响应延迟冻结529矩阵+0.1/.4/1.5 postguard反例保持，物理min>=1.05/signlag<=5。给dryrun所需RPC上界与最终退出余量例。所有filewrite paths新外置，先AST/rg防删，临时mkdtemp只建不删。

交付：唯一新commit/SHA三文件或必要smoke helper（全部列清）、diff全文/真实命令stdout stderr exit（不能引用修前PASS），测试数/矩阵/源SHA同时钉；新stage冻结命令草稿与dryrun实际CLI命令（明确不含send approval/不加载key），全R5写入路径表、逐步trace schema/静态请求上界；独立review后才c2拷新stage并真实RPC一次，干跑不中途反复换端点/无限重试。真实dryrun失败先BLOCKED保所有证再定，不为12:00赶工放宽。
未进入签名前实测全PASS+余量满足+独立ACCEPT，不拟可执行原文。原R8原文/manifest全部保留，不重写宣R9生效，真实发交易仍需一级终审+用户本人在t2贴新R9。
