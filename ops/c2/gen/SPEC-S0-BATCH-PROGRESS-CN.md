unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是三级agy gemini-3.8-flash-medium，S0-BATCH-PROGRESS新本地修复，默认medium。截止2026-10-13T13:15Z。只写本地代码+mock测试，不网络/RPC/SSH/部署/启停/钱包/key2/交易，不派下级、不提交、不删文件，不改ART/他人分支。
WORKTREE: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s0-batch-progress-20261013
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-batch-progress-20261013
ART只读诊断: ops/c2/gen/REPORT-S0-CANDIDATE-HB-STALL.md；原始DATA/s0-stall-20261013/probe-2/3/4.txt。生产pipeline2133741/continuous908277不动，start_pipeline规程仅一级确认卡死授权，此例非卡死。
问题已证：11:37:03 observer恢复后168条仓位一次读入，read_new_positions整批读后立刻save_offset到尾130672（原65638），逐仓位cachemiss回退报价；11:54→11:56 cp16→17/RPC+101却candidate HB仍11:37:01 running。main卡批内HB仅全batch后写；此时重启会漏内存未处理行。小时2400闸内存无持久计数不可谎称满；不放宽2400/h、watchlist450轮/600s、单仓fallback120与endpoint1rps等现有规则。
允许修改research/s0_candidate_loop.py、watchlist_precompute.py及对应test，必要很小调整s0_pipeline入口；不改s0_continuous/sender/nonce/签名/策略阈值/注册表/规模/价格、不得丢仓位/以skip报价假完成。不通读仓库。Mac单进程<300MB，轻量mock单test有限时，不复跑无变化重复全量，不允许真正sleep600/网络。TMP/pycache放DATA或PYTHONDONTWRITEBYTECODE=1。
实现最小可审查方案：
1. HB<=30s真实更新批内状态：区分processing、waiting_rpc、paused_hourly_cap/429、idle、stopped；记录batch_total/completed/active market+borrower（只地址）、started/last_progress/last RPC attempt、committed offset/pending offset。HB刷新不应伪装仓位有进展，write timestamp和progress timestamp分离。不只每pos写，因为单pos120calls/长锁可能>30s；可轻量进度HB线程（属于运行中的foreground管线内部线程，不是外部后台作业），严格随main stop/finally退出、防止idle刷新掩盖死线程，单writer/原子文件写、防竞态/测试确定性，不增加网络。若真实外部RPC阻塞HB也须显示waiting+age，不能标healthy。
2. 崩溃/重启未完成batch可恢复：原始读offset与确认processed offset分离，pending journal持久（可逐行offset或pending剩余行+原起始尾offset），不得在完成前把原offset当最终确认。read_new_positions公共接口已有测试，向后兼容。原位原子写，journal先durable再offset，任意写入点中断均不丢未处理行；合理处理重试同pos/同batch候选去重，不重复append“本可发送”。历史已前移offset批次无法凭无证迁移：只交dry-run恢复清单设计基于原文件字节65638–130672，不执行生产回退或重新定价，不把已有cp等同成功候选。
3. GateTrip正确暂停、可见性和继续：2400小时/429留pending当前pos，记录具体reason/remaining时间/计数若可从gate公开snapshot读取则真实，未知UNKNOWN；perpos requestcap原允许跳该position则需显式终结reason而非成功，不永久丢无budget时当前pos。600等待periodic HB+S0_STOP/stop_event可中断，停止后journal保存，无resethourbudget。不能sleep完继续次pos把被拒pos误确认；现有规则外若需语义选择写清。RpcFailure/未知异常保留pending且记录status；producerquote返回stop_reason需上抛不静默。
4. 最小mock验收必须覆盖168行长批HB真实、单pos阻塞/暂停HB且无伪progress、batch读取/第Npos前后崩溃重启无漏/无重复候选、journal与offset写入两间隙、429/2400暂停保留当前pos并可停止、原普通空批/合法候选缓存命中行为保持，现有S0相关tests。不只测试mock implementationself，对最终实际candidate_loop入口调用；禁强行给mock hbPASS。
交付REPORT-S0-BATCH-PROGRESS.md<=40行：最终SHA/blob（未提交用git hash-object）/diff/测试名与原始输出、恢复语义/不能恢复的历史UNKNOWN、生产部署待一级。不要只交计划，不执行生产文件迁移。
反造假三条原文：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。结论为负是可接受、甚至预期的结果，不要粉饰。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
