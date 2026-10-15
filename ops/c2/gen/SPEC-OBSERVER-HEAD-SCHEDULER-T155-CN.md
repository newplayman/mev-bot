unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；临时仅mkdtemp(dir=OUT)，旧路径/生产只读，不删不自动清理。
T155 新scope：实现observer head调度离线候选，并提供代码对应的全成本准入方案。重要任务按用户03:1x新令直接agy gemini-3.8-flash-high；独立另派high。非签名/发送/部署代码，不用luna。本轮不部署，不写生产，不连feed，不SSH/RPC/HTTP/key/sign/send。RH优先，只用gen单槽。AMD若以后写只/data2，本轮不使用AMD。
CWD /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-head-scheduler-code-_un250uw/worktree，BASE770cb0932d37b0209c2a40b07aca9d59169cc0fc，OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-head-scheduler-code-_un250uw。允许改本独立WT的tools/onchain_research/gen_c112_base_shadow.py及新增独立离线测试，其他source不动；observer_paid_min.py/计费闸/限额/端点/key配置一律不改。TMP/pycache只OUT新路径。最多12min前台，不能全过就明确BLOCKED/PARTIAL。
背景：source SHA525444bd。run外层取head->同步catchup->HB->sleep4。旧E100s cursor+51/head3/age57.8，不是已证吞吐缺陷。旧两轮只局部write_heartbeat实函0/5/35秒反例接受，手写run不是真实producer；不重复同spec文档轮。该轮必须真正修改候选并以原class实际控制流跑离线测试。
目标：让长catchup中也按目标<=4s请求新head，计时/头块/读取时间来自实际成功RPC，单次RPC/限速阻塞超时仍不得伪称新鲜；HB及时上报真实age/UNKNOWN。不能仅把外层sleep4缩短；不能拿最后event块/空logs当head。优先最小同步调度helper或每批/每块边界检查，并明确单次blocking无法保证4s的上界；若必须改为异步线程或限额不够，先交可审小设计/证据，禁止擅自引入unsafe跨线程gate共享或更改既有计费闸。
验收测试必须用候选实际ShadowObserver类方法/实际run或catchup调用轨迹，底层RPC mock/虚拟clock，仅TEST_FIXTURE；旧基线长catchup head停读反例->新候选成功调度；0事件/getLogs空、429暂停、paid预算不足、RPC慢于4s/失败、stop时不得伪更新head；HB明确失鲜。不能手写仿run假成功；不能只测helper不测真实调用者。全路径真实网络0。STOP/receipt仅清算/cursor/gaps/风险语义不变。
费用：既有方法都20CU/$0.30每M CU，source硬帽head21600/logs21610/call51790=95000req=1.9M CU/$0.57，月源帽$10(更严承预存10)；批准月17仍受预存10/余额<2/50%80%告警。硬帽不是需求证明。必须从候选实际方法组合计算43200块/day、head调度额外/避免重复、所有eth_call触发(普通事件/危险市场刷新/重试)、receipt(只清算)免费/付费路由、追平20块峰值，逐项列变量与上限；现有闸/速率追平<=3.4/平时<=1.4/暂停共享不变。若无法给全成本<=1.9M/$0.57则BLOCKED_COST，不以最低组合、平均窗口59/100s或硬帽冒称稳态可行；列唯一最小必要未知项和可获证据来源(不联网)。
交付先尽快写实际SHA与源码范围META.json，再在12min内交REPORT.md<=40行/RESULT.json/完整diff/测试脚本stdout+exit/新commit+source SHA+gitstatus。测试fail也留原始错误，不循环跑suite。断网/无证不假称PASS。全成本/实现有缺口就PARTIAL，保持3块/6s/30s LIVE不变。代码候选通过也需独立high+一级设计终审，再单独请用户付费试跑批准；不生成实际部署动作。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
