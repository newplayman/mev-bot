unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C036已完成缓存的口径修正与验收包（不重扫，不报脚本年期望）

一级06:16Z指令，取代一级06:10Z的流式性能急项；当前先修②③验收，优化以后再做。不是用户本人授权，不解除用户安全硬线。执行器agy gemini-3.8-flash-medium，首次medium，不升级/另派代理。截止08:00Z；有可核证的部分就先交，不以计划替代结果。
工作树 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-c036-stream-stage5-20261013，独立分支liq/c036-stream-stage5-20261013（名字保留，任务已改为口径验收）；交付目录 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c036-method-acceptance-20261013。
只读输入目录 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c036r2：bursts.csv、REPORT-C036R2.md、scan_progress.json、scan_resume.log、candidate_txs_cache.jsonl(约424MiB)、receipts_cache.json(约3.3GiB)；源码audit/c036r2_scan.py SHA4d26a5c1c11069195030cbe0e0a36bb599ea72da0939577bf72e974cad9baf21；缓存复制完成前不要读半文件。二级另建cache-copy.ready标志后再读大输入（等待用shell/每30s，不用模型轮询）。原文件不覆盖。
另只读主工作树 ops/c2/liq/REPORT-C036-PRE-AUDIT.md、REPORT-C017-ACCEPT-C2.md；C017原始人口 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/r046/w3_1012/population_1012.csv。

已核事实：676342已退出，日志最终DONE；15,680候选窗口/26.59天（全部实际区间64,400,000–87,066,473），不是15,680次已证可达爆发；验证只前40+股票/杠杆，每窗最多前200笔。
明显缺口：未知p_usd被0填；candidate频率乘验证子集均值；同一tx跨不同pair/window重复计毛利（报告第2/3大笔是同一0x67e4e821）；WETH按固定2550假设；只有前40是真实端点时间；benchmark文案无条件写，日志打印Window239/68.8M/$4.08不能当10/12的$25.2k复现。
真实10/12所在候选Window2301：USDG/NVDAx3L，块86,709,912–86,751,793，43候选/26“验证”，旧脚本毛利$34,437.44。必须分出已验收30min子事件块86,729,116–86,745,520的23笔约$25,213，不要求错误地把70.75min窗口总额等同子事件。
独立参考交易0xb274633269cc663b8a472823e8d96d80fa5fcee3908917df900da7c9460edf59，块86736545；净+8101.149 USDG，NVDAx3L token0xf51fb54de60f6e16252e852a5ed0e60b8307606a净0；两个V4池0x044011363351aeb1b983654246584dff42bea604bc8141bc20e358cec45699c5与0x59de14b62a322e317e753fa23a23b72db0b8c4b593649e69ebcef09c456e2718。
二级06:31–06:33Z新链上证据在输入audit/{chain-sample-0631.json,native-trace-sample-0633.json}：旧脚本最大0x6245ea92实际native净−80 ETH（USDG净+197894.619136），第二0x67e4e821实际native净−66.7 ETH（USDG净+180711.586833）；二者不是闭环毛利，必须剔出已验证套利利润，缺native trace的同类标UNKNOWN。参考b274 native净0、USDG+8101.149355、NVDAx3L净0；聚合器a557净流出2,000,000 WALLET。这些JSON是二级新链上抽查，不是执行器自己新查链，按来源原样引用。

交付：
1. 新增独立离线后处理工具与有意义测试，不改/重跑原scanner。3.3GB旧JSON对象用流式解析/SQLite索引等读取，绝不能json.load整个对象；不把整个candidate list装内存。UNKNOWN/未验证/缺receipt/未知计价单列，不用0填。
2. 对tx_hash去重经济总额，保留pair/window归属。每窗给候选数、可用receipt数、已验证闭环数、失败/未验证数；金额只有已计价已核覆盖的下界，未证上界UNKNOWN；候选月活动率与达到预定义经济阈值的已验证窗口频率分层，不能把两个分母混算，也不能推年期望。
3. 修正benchmark：按完整txhash/真实范围复现C017子事件23笔；单独核每token净流量、方向、单位/decimals、receipt状态；ERC20闭环不自动等于原生ETH/gas后的净现金流。原生value/trace没证写UNKNOWN。我方引擎可构造18.7k是先前回放，不是本次捕获份额。
4. 抽3个**不同**大额tx给完整hash/block/from/to/每token整数流入流出/净额/币种、计价来源、native/gas未知项；把0xa557045f…聚合器单向兑换作为独立负例，严禁因USDG流入就判盈利。未知成本、库存负债不按0。
5. 日期/端点对有真实block timestamp的标REAL，其余ESTIMATED；不能写“无遗漏”。catalog/实际区间/成功chunks/失败chunks/验证截断边界逐项给证据。
6. 输出REPORT-C036-METHOD.md≤35行，附audit-summary.json、unique-tx经济表、benchmark-1012.json、three-unique-tx.json、aggregator-negative.json、unknown-coverage.json、测试/处理原始日志；给R046 §C036可直接并入的修正文案（区分对手毛利/我方可达/费用/样本区间）。所有金额由原始数据算，不足UNKNOWN，不出脚本年期望。

资源：Mac仅轻量编码/小夹具测试(<300MB)，全缓存计算可在U26D专属新目录~/mev-research/liq/c036-method-acceptance-20261013离线运行，nice10、单作业≤3GiB/总≤6GiB、≤8线程；源码/缓存仅本任务引用，禁止上传.env/密钥/账本；不装工具、不访问外部RPC/API。只读数据在Mac外置盘复制/保留，大文件计算不得在Mac跑。
**不得SSH amd-mi50、不在amd起/停作业、不碰~/rh/18.191.158.48/家用路由器。** 二级会另外抽样做已授权轻量链上RPC核对；本任务出缓存证据，不把它称作新链上核实。
不资金/钱包/私钥/签名/广播，不改生产服务/系统配置，不删文件/目录、不reset/forcepush，不改他人分支。Do NOT use run_in_background / background shells; foreground finish。只git add自有脚本/测试/附录，英文commit liq: correct C036 cached evidence accounting；不push。agy不可用写[ESCALATE]，不自行换codex。
