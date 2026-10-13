unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是三级agy gemini-3.8-flash-high，OBS-PERF-P1-CODE第二轮返修。首轮medium65416失败（budget事后计、raw截断hash错误、null/wrong日志放行、真实408不二分），按PROTOCOL末节升high；这是同任务第二轮，不是新第三轮。deadline2026-10-13T13:45Z，最后整体两机连续30min稳定<150截止10/14 00:00Z。
WORKTREE: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-observer-perf-p1-20261013
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-perf-p1-code-20261013/r2
PARENT: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-perf-p1-code-20261013/parent-review
ART只读规格: ops/c2/gen/SPEC-OBS-PERF-P1-CODE-CN.md；本轮同scope，先读这个文件必要要求。不要通读仓库。基线c158 blob/commit5c41774a，当前首轮blob e0d197e8ccba75ac8131004beadc73cb9a295870/SHA58914278f2d399028c2c75b2b6f9757b6ec03a7fc53ef73e577466a0f140067b，23tests二级0.159s/OK但反例实失败。
只本地code/mock；不网络/RPC/SSH/生产/交易/签名/钱包/key2/节点~/rh；只改原observer及其tests，不提交、不动ART/他人branch、不删除文件。测试TMPDATA/外置，PYTHONDONTWRITEBYTECODE=1，单进程<300MB。不要重复跑无变化全量/把本地pytest送后台，命令超过10s就查原因/mock真实等待而非循环几十次浪费。报告必须写DATA/REPORT-P1-CODE-R2.md，不只stdout或worktree根目录。运行前确保测试全网络mock，即使断言失败也不能进真实网络。
二级反例counterexamples-2.json在PARENT，必须先读并修：
1. _check_budget只检查，_record_attempt_audit在response后才cumulative+=1。实际_post_keepalive时counter0/ledger不存在。改为dispatch前flock锁持久PRE reservation、fsync才允许HTTP，post另记UPDATE且重启按PRE次数计而非行数。失败/崩溃/同时2gate实例竞争/GraphQL/fallback/探针都算，锁内reload不能靠内存；ledger读/写失败fail closed不继续send，audit不允许吞异常。httpbudget2000耗尽应terminalstop而非无限wait/虚gap；stage总CPU/runtime出界停止可评。未设置生产optionalbudget时也审计，但不能改变既有资金或RPC限额。
2. raw_body[:65536]只存部分却SHA全文，70000→65536/hashfalse已证；写完整免费响应，header/body/pathSHA一致，多MB块receipt有界磁盘审计可轮转预算但不得截断而假wholeSHA。全部bigbody不抛数字忽略；以70000byte/真实1.09MBreceipt夹具验证。若故意仅留prefix则明确prefixSHA/fullSHA/length，原spec要求全raw可复核不能以prefix替代。
3. _fetch_morpho_logs_for_block把None当[]、wrong address/topic/no blockHash接受、超range丢掉而不报，违反failclosed。严格list/log字典/42hex正确Morpho/topic whitelist/完整blockNumber transactionIndex logIndex hashes/removed/去重/范围验证；未确定response不能提前填cache空。cache在处理失败后不能消费完造成重试漏事件；原cachepop1000失败再fetch1000行为须证明不重复已输出和不漏。错误/截断/重复冲突fail closed，[]真实已完整response可为零。分块再拼完整结果，禁止缩市场/HF频率。
4. 真实ConnectionGate HTTP408经3相同payload后只ALL_RPC_ENDPOINTS_EXHAUSTED，外MC3函数字符串匹配未二分；反例mock actual _post_keepalive=(408,b'timeout')、8calls结果payload3334B×3相同。需要保留结构化原因到调用层（status/errorcause/method）并在确属408/504/编码limit时split，不把所有预算/429/归档/验证错当split。真实gate路径集成mock验证，不直接mock gate.rpc_call抛'408'代替。失败要快速返回而非等待endpoint30/60/600秒突破时间片；总block attempt硬界（不能每chunk3树×8→无限）、elapsed包含ratewait+HTTPtimeout；实际_post_keepalive timeout/deadline随remaining设置，不是前循环8s检查但HTTP15s/hostwait一分钟仍硬声称8s。429共享hostendpoint冻结600s，其他进程新gate必须读取同份pause，不仅当前对象backoff；这个pause能mock跨instance核，无绕ban换IP。
5. baseline-vs-prefetch测试当前只是排序缓存，没有跑baseline/process_block/MC3/B0/fee/output；必须同fixture两路径端到端，含empty块价格变化HF跨阈值、多同txlogs、receipt正gas/L1fee、同块多市场、分块失败不能提交部分新state。baseline若本来有失败副作用要明确修/记录，不拿字符串一致假因果。单bundle正常保留不强制50call五包，所有stateTag同block，必须确认全部needed decodedsuccess才commit，不能默用旧price当成功。
6. ACTIVE_HARD_BOUNDARY_ARCHIVE_GAP >=4000需真实headfresh，gap前durable先写再cursor；_just_jumped_gap目前仅一块且未持久，gap已落/cursor成功后重启会False，后来某market首次postgap更新可能误uncensored。持久gap boundary/每pos firstpostgap chain baseline，未曾观察到postgap健康→变坏不得宣称真实B0；gap前仓位HF不能连续接。bootstrap新增positions原ifabsent保护保留，API值不能覆盖新chain。mock crash在gap和flag间、cursor后重启、多个market稍后首次刷新都censored正确；旧合法连续链上B0仍不误censor。
7. 查run/heartbeat：无freshhead时UNKNOWN/UNKNOWN_STALL，不能用陈旧head自报0；要能停止/budgetexhausted出清；proactivegap无失败hard4000及persistbeforecursor保留。source总体限速endpoint<=1rps/host<=1.8rps不放宽，不新HTTPjsonbatch超过3项。
首轮RAW报告理论“32块1/32”只是有backlog时理想：追head每次进来仅1新块，to_b=head可能range=1，并非稳定空块1.03125RPC保证。本轮模型按可用backlog长度，逐host实际竞争/receipt开销列清，实跑UNKNOWN；两机旧版实际11:53→12:23新机lag3–20，U26D572–705/+125、drpc新增errors8，这些已证不能偷换所有机都差。二级不会部署首轮candidate，本轮仍禁止实际长跑/网络。
交付：最终source/testhash/blob/diff+实际命令输出保存DATA，REPORT<=40行逐项反例修复/未完成UNKNOWN；全tests一次合适复跑后不冗余重复，真30min PASS仍未证。两轮不足按协议部分接受收口，不第三轮同spec。
反造假原文：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。结论为负是可接受、甚至预期的结果，不要粉饰。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。

## 一级12:56Z补充（仍属在跑P1第二轮，不开第三轮）
- 一级实测U26D：12:48HB、12:54cursor继续推进/lag572；drpc免费eth_call约84KB出现408，导致约20min才写HB与fresh_watch误报。这是一级实测，二级旧9请求小单call诊断不能否定它。
- 必须每个poll循环都写heartbeat，包含真实head/lag与head获取时间；正常、head读取失败、408分包失败、429暂停、budget停止、GraphQL刷新失败均写。不要仍用if time-last_hb>=10s去限制每poll HB；hourly_summary可独立保留节流。推荐poll起点/结束finally统一HB，长单RPC和catchup仍须bounded返回，不以HB更新伪造处理进展或fresh。
- 408用真正ConnectionGate._post_keepalive路径的约84KB aggregate3输入测试：返回408后必须看见后续更小payload，保留blockTag/原结果顺序与全部市场；不让cause被ALL_RPC_ENDPOINTS_EXHAUSTED抹掉，不以直接mock rpc_call='408'替代真实路径；两端共享原host限速/429暂停/key2禁不变。
- 增加实际run(max_duration) mock至少多个poll，时间<10s也每轮HB，有新head/head失败/408/停止；raw记录HB数量、head/lag、last_success处理进展与状态。源码两轮不足仍部分接受，不第三轮。
- 这是新增验收硬项；二级核当前run仍有10s gate，不能因此提前PASS。若三级交付遗漏everypoll，三级停止后由二级<=30行小修补无条件HB并做必要入口复跑，留修改来源，不改仍在写的三级源码。
