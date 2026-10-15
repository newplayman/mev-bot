# T248 NC-M1 唯一质量R2：现在执行只读测量，不再请求计划确认

禁止 rm/unlink/shutil.rmtree/os.remove/TempDir自动清理/覆盖重建；产物只追加新唯一路径；临时目录mkdtemp或Rust keep/into_path只建不删；禁宽ps/args/cmdline/environ，只查已知PID安全字段；禁读/搜索/转写key、secrets及凭据；禁改AGENTS；禁官方feed、新feed、签名、发送、部署与钱包/生产锁/STOP/LIVE/nitro改动。

1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

## 授权与边界
一级18:44明确派此测量；model gemini-3.8-flash，effort high，由agy2调用。只用家庭自建RH归档节点（SSH别名d3-111-claude，本机RPC http://127.0.0.1:8547、chainId4663）；禁止外部RPC/Ohio/官方feed与任何备用URL。工程与新原件只在AMD指定/data2新目录，nice10/≤4GiB、请求≤3rps、单响应≤16MiB、总响应≤256MiB、新logical≤600；历史trace沿已裁数据可用闸：目标块≤家庭节点已同步块−100、eth_syncing非初始重同步即可读；不套实时head≤10s/30s闸。记录节点进度与响应耗时，出现持续追块退化/超时即暂停新读，已有缓存可继续离线。所有读记method/params/原响应SHA/字节与UTC，无原文不得冒证实。
允许业务只读方法eth_chainId/eth_syncing/eth_blockNumber/eth_getBlockByNumber/eth_getTransactionByHash/eth_getTransactionReceipt/debug_traceTransaction/eth_call；运行前给Python采集器加socket白名单只准127.0.0.1:8547，禁止发送/签名方法，拒未列端点与方法；不得把该进程的环境/认证打印出来。SSH仅走已配置别名，不复制凭据。

## 输入及人口
先读仓库docs/onchain-research/RH_SLOW_CAPTURE_SIM_20261015_CN.md、RH_FASTLINE_CAPACITY_20261015_CN.md及INBOX末节NC-M1。已验代码和缓存：d3-111-claude:/data2/t1-fastline-capacity-20261015T100509Z/pkg、stage1c.jsonl、requests.jsonl、resp/；/data2/t1-slow-capture-sim-20261015T093612Z下requests.jsonl/resp与相关人口文件。输入只读，先记录路径/大小/SHA和实际schema，不猜字段。
查明NC人口来源与窗口、去重txhash后按原普查排序取Top10全含，再从其余NC用固定seed=20261015抽20，总样本至少30（原总体不足则全取并DEGENERATE）。保留Top10偏置标记与抽样概率；可多取但不挤占核心任务。0x63e4058e（普查正、真实负）及0x7b254cb6（4337非套利）必须作为纠错锚，不要求写死其结果。不能拿已知池子子集冒NC总体。

## 计算与分类
对每tx用已缓存receipt Transfer、WETH Deposit/Withdrawal、tx.value和callTracer原生value归集地址×币种净流；只计成功调用，排除回滚子树和delegatecall重复value，ETH/WETH归一时避免Deposit/Withdrawal双计；不能把WETH桥换铸烧误作毛利。通过调用/收款/资金关系说明经济主体地址集合，不默认receipt.to的盈余就是EOA利润，不随意把不相关地址合并。分离gas与净流、4337打包/用户操作和普通套利；引用已验净流代码，不复写未经验证的复杂解析。币种税/价格/汇率未知则保留原币单位并标UNKNOWN，不能填0。
类别：①假阳性（经济主体真实净流≤0或4337/非套利）；②库存清扫（必须事先持币、多腿金额不连续且原生/其他币支出解释后仍属于持仓转换）；③真零本金闭环但我方解析失败（资产闭合、无需预持余额有原trace证据，给漏解析点和所需能力）；另设UNKNOWN（主体/trace/FX/存量不足），不能强塞前三类。金额连续比值只能作诊断，不能单凭比值判机制。
每笔保存全txhash/块/idx、原始证据引用+SHA、地址币种净流表、毛利/实付gas/净额和单位、4337证据、库存依赖与闭环腿序、分类判据数值、失败或UNKNOWN理由。
输出各类样本笔数和真实金额；若给$/天，须先给明确观察窗口/总体/Top层与随机层权重以及置信区间，禁止将偏置Top30金额直接乘总体。第③类可回收上限只能用可证资产流和样本权重给区间；证据不足写UNKNOWN，不能把竞品毛利当我方可得利润或授权额度。重点回答NC是否有值得工程的③类，不启动实现。

## 交付与停止
20min短单，先交安全离线适配和≥3真实cache样本；能完成30则提交全量。若需要长采集，将审计清楚的受限脚本与计划交c2，由c2亲自起后台，不自行脱离守护报完成。已存在输出不得覆盖，报告/日志新编号追加；不重复已作废cashflow接收合约口径。
交REPORT-CN.md、RESULT.json、每笔rows.jsonl、population/sample清单、源diff/manifest、原test stdout/stderr/exit和socket/方法拒例；README一条复现命令。尚未完成不能报DONE。独立复核由c2另派，自己不造身份/qualification。


## R1拒收与已经批准的执行范围
上一轮实际PID57036只输出9153B实施计划后退出，工作树diff为空，远端指定OUT不存在；REPORT/RESULT/rows/sample/manifest全部缺失。人口218、缓存齐全等描述没有原件不能采信。本轮是同任务唯一质量R2，不要再次交计划或问“是否确认实施”，用户已明确委派只读测量，c2已经批准本spec范围内实际执行。
立即用可用工具做实际命令/文件读写：先核CWD，在下列精确本地OUT写STARTED.json（任务、UTC、工具能力，不能写假结果），用现配置SSH到家庭AMD读取指定输入schema并核SHA。只有真实工具返回才可称读过文件或远端。如果工具确不可用，明确BLOCKED并停止，不能编造命令返回/人口/缓存覆盖。
本轮目标限30主样本（Top10+随机20），不要额外实现全218总表；未知人口须从真实文件重算。源码优先复用已验pkg净流函数，只增参数适配与分类，不另造复杂通用引擎。必要的小样本先跑3件保存原始回放，再跑30件。实际计时/退出码/本地与远端文件存在都是验收必需。
上轮计划中的规则纠错：存在token净流出不自动列为假阳性；它可能是库存转换，须资产流与价格证据后归类②/UNKNOWN。金额连续比值不自动证明库存；给初始余额/trace消耗证据。缺币种价格不填0，既有主体集合也必须引用可审证据。
长作业由c2亲起：本轮优先执行有界30笔缓存离线分析；若超过20min请交安全脚本+已跑样本与剩余清单，不自己脱离进程后台报完成。最终回复只列真实交付路径/SHA/样本数/UNKNOWN/未完成；不要以实施计划替代交付。

精确CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-nc-m1-r2-20261015T185727Z；本地OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-nc-m1-r2-20261015T185727Z/evidence-nc-m1-r2-20261015T185727Z（新建，不使用仓库原有evidence/）；控制日志=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/nc-m1-r2-20261015T185727Z；AMD唯一OUT=/data2/liq-nc-m1-r2-20261015T185727Z。
