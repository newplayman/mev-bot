[ESCALATE] paid offline R2两轮部分收口：20项独立回归过但6类实反例仍挡准入；只合已证事实，不合可执行模块/不部署、不第三轮同spec，请一级裁决残余安全阻断。

实际UTC 2026-10-14T02:25:46.391040+00:00。high72336已退，先扫module/test/proposal/diff无禁删调用；8个带path SHA（7交付+OBS_BASE）全match。manifest WT_HEAD称f0fe60f9但实际8b2518791509501aaa56f5307f32629d1fa17d0a，该provenance口径拒。原21tests/0.069s输出exit0可保，不当完整安全PASS；两个同名test_04定义后者覆盖前者，原21不是22。
根独立通过20tests/0.009s exit0，skip唯一multiprocessing并发case（原spawn子进程没有实际audit继承证）；根runner审计阻socket/delete，固定TMPDIR新外置路径，不复用driver原w文件/不再运行原会覆写driver。原driver resource30.14MiB仅三级输出，未冒根核峰值。
已证可部分接受：defaultdRPC/disabled，日1.9M CU/$0.57、月$17固定常量；同账周期预算截断/31天提前停、uuid/stream读取/get_summary不创建、confirmed/failed取消拒、helperAdapter捕获真实free_error mock并只call付费、原key2路径拒。root第一轮3反例现在已有正面测试；这些不能覆盖以下新反例。
反例1 synthetic证据：enabled字符串'false'构造成True；account provider=WRONG_PROVIDER/account-A与hardcap account-B不匹配、两个SHA pin缺失、daily_cu_cap=True、prepaid=-17依旧validate_profile_gate admitted=True/PASS。账期/供应商UTC重置/console原件真实性也未绑定，公共doc字串标签检查不是用户证。
反例2 valid-looking synthetic profile+transport_fn=None时read_key_in_memory mock调用1且ledger已写后才PHYSICAL_NETWORK_DISABLED；硬闸顺序未到0key/0write。真实key读取0、真实socket0，不能把此mock当已读生产key。
反例3 missing history路径reserve直接auto init→spent0.000006；没有显式完整gate后init，若旧账丢失会无声从0开始。factory按月新账也不验旧月pending/UNKNOWN；不同旧billing字段拒是已证但不等自动跨月正确。
反例4手工append同一CANCELLED_UNDISPATCHED坏账记录两次（合成损坏测试），get_summary接受→spent=-0.000006；方法第二取消会拒，但stream parser没拒duplicate CANCEL，与重复DISPATCHED/FAILED/INIT及confirmation无需DISPATCHED残余一起不能称状态机完整。
反例5末条合法JSON缺newline仍get_summary接受（未完整落盘必须拒）。反例6 existing_hf=False因bool<1.03返回paid_eligibleTrue；HF与CU数字bool/finite严格拒仍未全交。
主路径残余：proposal只ALL_RPC_ENDPOINTS_EXHAUSTED末端call fallback，不含现有HF真正生产触发（--existing-hf经factory参数unused）；transport None factory会造新账、没有真实transport/共享限速接口；head/getLogs/S0交通账未接，免费预算不允许擅调。原helpertest不证明4fb7 run生产全路径。no-key2恒True是保守改动明确记录，4fb7原源未改。
原raw_ledger_instance是driver手工sample_records固定02:00时间合成，非实际调用ledger trace，保留为synthetic fixture，不作真实费用账/请求数证；原环境0network原报告未装audit，根counter20测试才已证0物理connect/0生产触碰。
合入ops/c2/gen/OBSERVER-PAID-TRACK-OFFLINE-ACCEPTED-FACTS.json与本报告可用已证价格/闸值/部分case；不合ef9module/288proposal，不开户不read真实key不付费联网。用户console证缺与代码安全阻断均BLOCKED，不能说仅等开户就可接。两质量轮已满，不再第三同spec。
[NEED-APPROVAL] 供应商开户/控制台证仍由用户提供，当前不请求用户新动作；请一级裁决准入与坏账残余的新拆分scope或接受BLOCKED，对S0-only已准部署无影响。
S0已3696337/cbec，监视87332至02:30:01，remote p5守护总进程实核2（pipeline+continuous）；新HB有api_progress随后原生共享锁GateTimeout有界退出，offset173204→174361，不称报价恢复。observer85841/守护85835新HB scope离线03:00Z在跑，不空等。
证据 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-paid-track-20261014/r2/parent-review-a2439c4a7a844a93907d2298627324e6/source-pin-audit.json、deletion-scan.json、independent-test-runner.*、counter.py/stdout/stderr/exit、counter-fixtures、accepted-facts.json；三级原src=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-paid-track-20261014/r2/3ef3a88f517c47a1ac2b7086fec838df。下一T074核S0十分钟或HB交付。

监视补记 2026-10-14T02:27:17.653725+00:00：本地只读monitor87332已正常终止并保原monitor.jsonl，换90889 PPID1/monitor-v2.py（原部署600s截止02:30:01不延后），修collector在pipeline退出时仍报pidsfalse，并显式触发既有S0-only回滚；新WB/progress初值有apply+v1真实证，非凭空填。生产3696337/observer3593900/continuous908277未因监视替换启停，v2新路径/x；source/R5/offset留采样待二级总核，下一T074。
