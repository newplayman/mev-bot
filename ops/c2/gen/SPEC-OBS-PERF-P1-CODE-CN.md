unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish. 不派下级。不提交、不碰ART，不删除文件，不动生产/S0/钱包/签名/资金/key2/节点~/rh；密钥仅文件引用不得读内容/打印。输出简体中文，代码英文。
你是三级agy gemini-3.8-flash-medium，执行一级11:32Z新P1性能修复任务，非旧固定50call第三轮。代码交付截止10/13 13:00Z；总目标两机lag连续30min稳定<150，截止10/14 00:00Z；本轮只本地代码/mock，不网络/RPC/SSH/真实链验证。
WORKTREE: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-observer-perf-p1-20261013
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-perf-p1-code-20261013
基线commit5c41774a，observer blob c15806a9c406093145e6f39cd1c971fc93d91ca0，SHA c32e25e4ad5a36b9077ad431a75455e19ae114cbf8b1eb1ff7acd7808adde0b2。两机生产现为此版，禁止基于失败81c5固定50call候选。
仅修改tools/onchain_research/gen_c112_base_shadow.py及其test文件；不通读仓库，不改变sender/S0/主机配置。Mac单进程<300MB，轻量mock；缓存/临时文件仅外置DATA，PYTHONDONTWRITEBYTECODE=1。
事实：Base 2秒/块即0.5块/s，已900块timestamp差1800s证。host<=1.8rps、每endpoint<=1rps，现1.05s间隔共享flock，不得放宽。理论host预算<=3.6RPC/块且需扣GraphQL/head/receipt等；不要拿理想网络为零当实测。现c158每块已Morpho精确address+topics getLogs；仅morpho_logs非空才取receipt，按block cache。这些已有，不要冒充新增。
原89806建议中0.5秒/块、重刷覆盖5000 chain状态、20独立验证HTTP均错：positions已有if absent保护；20样本在一个MC3。严禁无事件/无HF<1.5就省掉该块oracle/market/HF刷新，这会漏价格导致的B0跨阈值。
必要实现：
A. 短range Morpho地址过滤getLogs（默认最多32块、上限可保守调整）按block索引缓存，空区间只省getLogs；仍逐块固定blockTag处理原MC3/HF/时间戳/周期全市场逻辑。仅对含事件块取receipts，按tx去重，不漏同块多logs及gas/L1fee字段。错误/截断不能当空区间，topic/address/块号/哈希异常fail closed；范围查询因果：只prefetch已存在head<=head，禁止把未来event/state混入早块，日志按txIndex/logIndex排序。证明逐块原baseline和批量路径B0/liq/state/fees等价、边界cache不漏/重复，处理失败不能越cursor。
B. MC3瓶颈：不要固定50call强制5包；保留正常单bundle路径，遇真实录得408/504或响应/编码界错误才有界自适应二分/回退，按固定同块Tag，合并原顺序后原处理，同块全成功才提交状态。限制每block尝试上限、耗时上限（含rate wait），异常不进入无界循环。冷启动/GraphQL周期刷新不覆盖链上最新数据，定时返回run更新真实head/HB，不降低现有查询范围或频率；不编造price/HF0。
C. 归档前硬边界必须主动保障：默认真实head-cursor>=4000（约5k窗留1000余量）即明确记录UNBACKFILLED_GAP后跳到head-5，不需要处理失败；head陈旧>30s必须先新读成功再决定，不可用旧head伪跳。无新head不可跳但HB显示UNKNOWN/stall；连续失败原max3/lag300保护保留；分片catchup最多8s或若干块返回，长catchup/错误不能阻止刷新head与跳gap。gap先durable写再cursor原子写，崩溃任意点重启不回退、不重叠，gap后B0研究状态显示censored（核原行为必要修，不将gap两边当连续事件）。纯吞吐缓慢/持续head上升和0失败测试必有。
D. 所有HTTPattempt GraphQL/head/RPC/fallback都在dispatch前占统一可选累计硬预算（默认生产不改变既有累计预算；stage显式--http-budget=2000），失败也计。持久账本，restart不能重置。审计每attempt alias/method/blockTag/payload长度/call数/dispatch和结束时间/HTTPcode/raw响应SHA及错误分类，有可检查raw body文件仅DATA/runtime非secret（免费endpoint），不记录token。budget耗尽不再dispatch。仍共享主机/endpoint原flock、429全机该endpoint停10min。可记录CU估计但不得当供应商账单。head/HB freshness<=30s真实性保持。
交付REPORT-P1-CODE.md<=40行，diff、基线和最终blob/hash、测试名/原始输出、mock throughput模型边界及未实跑UNKNOWN；包含一个可前台运行stage命令仅供二级后续审核，不能自行起网络或长任务。测试要验证baseline等价+range失败+真实408夹具+主动lag跳+陈旧head不跳+crash恢复+预算包括GraphQL与failedfallback+restarthardcap。本轮不宣称两机30min PASS。
反造假：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。结论为负是可接受、甚至预期的结果，不要粉饰。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
