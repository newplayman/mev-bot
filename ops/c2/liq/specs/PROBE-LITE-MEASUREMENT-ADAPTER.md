unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是普通数据分析三级 agy gemini-3.8-flash-medium，新任务首档，≤20min；新建离线测量适配工具，不修改sender/资金/nonce/LIVE，也不返修旧capture/ledger算法。禁止RPC/WS/keys/feed连接或生产进程起停，禁止删除文件/改AGENTS/他人分支。只轻量Python测试<300MB；全量录制不搬Mac，不作新历史抽样。
用户16:28/16:49要求探针与对手2/3/4腿ms对比。现sender已静态验收，join只接受预规范化记录、全部录制驻内存、全栈恒UNKNOWN，测量工具缺实际输入适配。精确只读参考：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-probe-lite-final-20261014/ops/c2/liq/probe_lite_join.py；主树 scripts/liq_wsnet/r046_runtime.py、r046_recorder.py、r046_runpack.py（选定相关schema/clockmanifest≤150行，勿全仓阅读）。这些文件不要改。
新增 tools/probe_lite_measurement.py 和 tests，CLI给probe状态JSONL、真实录制gz分段、只读manifest、gap日志、独立对手因果/腿数labels、P4同clock feed→decision→send样本。先核录制实际schema是否flat tx_hash/recv_ns/seq，复用现解码接口；无法解码原格式必须明确UNKNOWN，不捏造交易。无需新RPC取labels。
流式只保留probe/labels/engine相关hash，内存随目标集合与样本上限增长而非24h全录制；输出每probe首次recv/seq/落块index。boot_id若行无则只能从可验证manifest记录的确切source/file/clock绑定取得，不能从本机当前boot替填。跨boot/无source匹配/坏行/缺失时间/负delta→UNKNOWN；段外gap不污染已证明完整区间，涉及区间gap必须UNKNOWN，缺gap覆盖证据也UNKNOWN。
对手触发→套利因果必须独立明确cause_id及完整2/3/4腿证据和source/clock同域，只有邻近时间不得称反应延迟。输入不足标UNKNOWN，不把0样本变0ms。记录配对数/排除原因/样本来源。不能复活C036/历史trace/newhook等已停线。
全栈比较使用实际同域引擎feed→decision→send延迟 + 同route probe send→feed，输出已声明统计口径（原始样本配对/独立经验分布卷积，禁止直接相加p50称总p50），与对手各腿反应分布的p50/p90及ms差；缺P4实际样本保持UNKNOWN但合成fixture测试必须证明接口可算。route分组 rh_official/eira_az3/blockrazor_us。
证据外置 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/probe-lite-measurement-20261014/：实际测试stdout/exit、synthetic演示输出（标非真实）、SHA。fixture只能少量synthetic，不擅自把label布尔变真实证据。测试需覆盖同hash最早出现/多个小时/无boot/错clock/区间内外gap/因果不明确/缺腿/负delta/先null无样本/非加分位数的全栈比较/大无关流内存界。
报告 ops/c2/liq/REPORT-PROBE-LITE-MEASUREMENT.md首标签≤30行；只提交自己新增tool/tests/report，CLI执行原输出，不能计划交付。若20min仍部分交，列真正可测范围与UNKNOWN后退出。
