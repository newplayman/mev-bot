[ESCALATE] T154：T148两diff定向复核REJECT，问题一次汇总；已按10:03停本线24h A/B同题。
T148 high41570自然exit0，源0243d98c/302089db与两diff根SHA再次核同、六继承对象仍同；不改t2候选/不给t2指令，不自动第四轮。
确定问题①create_entrypoint.py:132-133强查执行器活PID；独审已退出47900被拒REVIEW_EXECUTOR_PID_UNAVAILABLE。root在隔离TEST_ONLY Git fixture调用原函数，任意无关的本counter活PID54756反获ACCEPT，证明仅存活不能证明执行器身份。
root纠正独审文字：其PID1测试实际false，不采“复用已放行”；原38-39行号错，现132-133。Git-C子目录并不自动令commit:path错误，笼统路径漏洞未证不报硬阻断。
最小修法应核实际派单/原输出文件中PID、作者/复核身份与SHA审计链，不要求进程活；仅校dispatch_sha为64hex仍不够，不能再引入无实现真假布尔。绝对输出路径可否接受由既有取证路径规则定，不能一概当漏洞。
确定问题②当前运行包未重冻：root真实SmokeBundle.verify()立刻SOURCE_MANIFEST_FILE_BINDING_MISMATCH:create_entrypoint.py；runtime/early-smoke config仍旧6060/7c5a。这是配置/manifest冻结收口缺项，不是已有组件重审理由；需与最终两源SHA一致后才能物理全路径。
测试补项③新_latest_pre_sign需要deployment_address/calldata；独审称head_gate14中7error、early_smoke17中1fail2error，但未另落测试stdout/exit文件，root不把这些数量当独立原件核实。请补有效新输入fixture与原回归输出；不能从旧fixture KeyError推生产真实result缺该字段。
独审GasPlan/static upper/wei帽/proof先于signer方向组件接受；真实候选整体仍REJECT。根原counter0/无网络/未读key或锁账；所有确定问题及不采项见ROOT-T154-T148-DIRECTED-REVIEW-20261015.json。
真实发送机只读预飞尚未做/不是PASS：已知候选首个SHA准入必拒且定向REJECT，未伪造ACCEPT或改pin绕闸花RPC；仍余46。交一级合并请用户t2一次性窄修及冻结后，再定一次同SHA真实预飞，不能认当前证据就绪。
普查新令：已读09:57验收与10:03用户RH暂不收窄；慢速仿真34$/天及1–97区间、87%单笔仅已验研究，不写信封/闸。本线不重复一级Sonnet快线容量/A-B。
09:57下起的A/B口径50091在10:03新令到后已按PID/ppid/comm核对仅TERM模型，原件全保留/worker0RPC；这是用户新范围替换，不是任务失败后换人绕过。
根在新令前只读取家庭文件/元数据，0链RPC：旧arb_events42959行19.794MB SHA0b3b0319…、slack3348行SHA305c4399…，8源SHA核同；未启动任何A/B真实采集或重算。
7day daily R2 33999核9清单SHA/原19mock0、根既有counter翻转为缺flow拒/无gasFX净null/未知idxnull；collector R2 33926核7SHA/原14mock0，AST禁删0，收已证组件不称实际作业通过。
remaining：table含两条非hex toy proof常量可被当可信映射，不能用于真实准入；collector carry对整个DB f.read一次哈希不满足大账流式，故不启动大规模carry/不认泛PASS。两质量轮已用，不第三泛审；原件保留，局部受限能力可复用。
7day原生第5列+4337未齐前金额冻结。新纯离线adapter重要high56930/w56920/guard56937,56938/hard56939至10:27:31，明确不做24h A/B、不stateOverride/长采，只列native+wrap去重/回滚树/USEROP证据与金额WITHHELD闸。
M4 R1 27925核33源SHA/原预检0仅组件；5旧样本缺全块receipt，n5/已证重0(5待核)，不能把unknown当无重块。5条补取计划中4条hex与块号错，已根拦，不照抄发RPC。
唯一M4 high质量R2 56860/w56851/guards56864,56865/hard56866至10:27:31，只修错plan+新2packet真实raw绑定，不改75d2/编译；根真AMD回放后才增n。
此刻known2模型=56860/56930≤4，T148/部署+冒烟优先容量保留；sender余46、本线0新增chainRPC/0feed/key/生产锁账/签发部署/节点执行。
本轮取证路径=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-t154-t148-directed-intake-20261015T100735Z；7day/M4快照ROOT-T154-7DAY-M4-DELIVERY-CHECKS-20261015.json；新dispatch T154两份及stop原件均留。
