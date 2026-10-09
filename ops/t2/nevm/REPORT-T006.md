[DONE] N-006派工已落实：三链立即并行会计，其余由脚本接续；最终会计行待验收。
1. 读取INBOX N006和最新成本纪律；只读硬线继续，统计第一手默认agy flash-high。
2. 一次实际核实：SOL600slot完成17:45:28Z；XRPL1200ledger完成17:47:08Z；SEI result完成17:42:26Z。
3. N005派工此前远端断连退出，未交付watcher；已纠正为N006有限任务派工脚本，不再有可做任务也停下。
4. SOL agy flash-high PID65209；XRPL PID65212；SEI PID65220，四项已有真实ps输出保存在N006/DISPATCH_PROOF.txt。
5. XLM修订24PSU样本已完成17:00:04Z（不是旧root烟测）；脚本已接续agy flash-high PID65227，避免等不存在的运行采集。
6. SUI/STRK分别SCRIPT_WAITING，脚本PID65200/65204，60s检查自己的冻结correctedrun与已核实采集进程，完成/原deadline即接续。
7. 六个独立工作树wt-nevm-n006-{sol,xrpl,sei,sui,strk,xlm}，分支nevm/n006-<chain>；六份自包含SPEC；编码/会计flash-high理由已写TASKS。
8. 脚本tmux nevm-n006-<chain>，foreground agy-cpa避免nohup生命周期丢失；完成/失败均t2-notify；单模型任务45min。
9. 传输/执行失败仅同级最多2尝试；无自动GPT升级、无模型持续监督，独立复审上限2不变。
10. 每链交付N002_<CHAIN>_FINAL_CN.md、cluster/tx分布、窗口价格/PSU bootstrap/去最大1%、失败群体费/小费、3合格raw证明与可复跑脚本。
11. SOL加机会类别新池/新币、DLMM/CLMM、2hop/3hop、小费p50/p90与长尾证据；未知池龄/竞争不可伪造。
12. SEI保留原T2c检测器SHA不改；48stockcyclic单列，失败费用未采UNKNOWN，6h不冒充24h预测。
13. 各链raw/plan只读，不重新采集，不重置4h deadline；STRK/SUI当前旧parser必须RAW新口径重放，部分sortedprefix不外推无偏CI。
14. N003_CENSUS_CN.md逐链待验收表已创建；脚本先登记独立提议行，不能据未验收表裁决G1–G4。
15. 收到逐链交付notify立即二级抽查3实际合格交易/金额/签名者/RPC SHA后确认该行，不等六链齐全；本轮未伪称会计已完成。
16. 二级结束本轮；有界脚本和四模型会计继续，无会话轮询等待。
