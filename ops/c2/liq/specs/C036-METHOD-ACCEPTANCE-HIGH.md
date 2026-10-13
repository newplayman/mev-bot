unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C036口径验收：两次medium断连后升flash-high

medium64909与同档重试88260均Remote end closed connection(code2/grpc)，无代码/报告/测试交付，只有PROGRESS.txt STARTED。依一级06:42Z“medium重试一次，再失败升high”及PROTOCOL末节，本轮gemini-3.8-flash-high；不是第三轮代码返修，前两次没有可验实现。截止08:30Z。先用小CSV直接交分层摘要与逐笔基准，再按需处理缓存；不要把时间花在规划或无输出后台代理。
工作树 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-c036-stream-stage5-20261013；分支liq/c036-stream-stage5-20261013；交付 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c036-method-acceptance-high-20261013。现在立即写一个进展文件（输入存在性/当前阶段），然后直接用terminal执行；**禁止Task/Agent/后台子代理/后台shell、禁止只做计划。工具返回≤4000字符，不cat任何大cache。**

输入目录 D=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c036r2（全部只读、cache-copy.ready已写SCP退出0）：
- bursts.csv(3.5MB)、REPORT-C036R2.md、scan_progress.json、scan_resume.log。
- audit/{chain-sample-0631.json,native-trace-sample-0633.json}：二级新链上3个不同大额+负例，最大两笔native净−80ETH/−66.7ETH不是毛利；b274原生净0/USDG+8101.149355/另一token净0；a557库存流出200万WALLET。
- receipts_cache.json 3,447,191,847B、candidate_txs_cache.jsonl 444,345,794B；工具不能显示大文件，不能json.load整对象/读全candidate list进RAM。
- 原C017人口 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/r046/w3_1012/population_1012.csv。二级核：该**过滤人口**在事件块86729116–86745520碰两个池的只有16行、profit_usd合计25212.5669865199684；不能硬凑23。核原始candidate/receipt里的完整事件人口，解释过滤/口径差异，缺证写UNKNOWN。

只问一个问题：这些缓存支持怎样的**分层、去重、UNKNOWN不填0**频率/金额结论，已知NVDAx3L事件能复现到哪一层？
1. 先从小CSV与二级链证给一份可复核修正摘要：15,680/26.59天只候选活动率；各验证/未验证/未知计价覆盖；旧候选频率×验证子集均值及年期望作废；同tx跨pair去重。native未核的ERC20正流入不能当已证利润下界。不要等大数据步骤才首次交付。
2. 写独立后处理脚本+小夹具测试，原scanner不改/重跑。完成16行过滤人口与宽窗2301(43候选/原26标记/旧34.4k)的已知差异；按完整hash、块范围、两个PoolId核真实事件。能完整复现原23笔/$25.2k则提供逐笔证据，不能则列实得人数/金额与缺项，不无条件写“完全复现”。
3. 仅在必须时用流式JSON reader在U26D专属目录~/mev-research/liq/c036-method-acceptance-20261013离线筛**目标hash/范围**与去重摘要，nice10、单≤3GiB、合≤6GiB；不安装工具/不SSH amd/不RPC。Mac只小夹具/编码(<300MB)，大缓存计算不能在Mac跑。先测试流式reader再用3.3GiB缓存，不把解析内容输出工具。
4. 抽3个不同大额的事实直接引用二级chain/native JSON，标明来源“二级链上抽查”，不伪称你新查链。两最大native兑换剔除；a557负例拒；对手毛额/净现金流/我方可达/q/年化分开，未证UNKNOWN，无脚本年期望。
5. REPORT-C036-METHOD-HIGH.md≤35行；附audit-summary.json、benchmark-1012.json、unknown-coverage.json、修正R046可并入文案及原始测试/处理日志/退出码。三阶段分别标实证/候选/UNKNOWN；partial交付可接受，伪造数或把UNKNOWN当0不可接受。

git add仅自有脚本/测试，英文commit liq: correct C036 cached evidence accounting；不push/delete/reset/forcepush，不改其他分支。临时/输出只外置盘。不资金/钱包/私钥/签名/feed/生产服务/~/rh/18.191.158.48/路由器，不改AGENTS。再次断连/失败直接交真实错误与已有部分，不自行换codex/模型或派子代理。先写一份真实partial报告再做后续步骤；已证少量也有价值，未执行不许写完成。
