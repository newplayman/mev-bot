# 第二次同档实际执行；不再等待方案确认
本任务所有只读采集已授权。禁止只交计划/“请审阅后继续”；不要使用Task/Agent/子代理/后台模型任务，单一模型在前台完成文件创建与工具执行。首轮本地OUT及AMD目标ROOT均不存在，未交付采集器；这不是节点健康暂停，也不是权限审批拒绝，计档1第1次不达标。本轮gemini-3.8-flash effort high/档1第2次；再次不达标按v3升codex luna xhigh，不可第三轮agy。
立即先写新OUT里的collector.py和run wrapper（不要先长篇调研），做仅本机socket白名单与append-only留存，然后真实采集。2分钟内先有实际脚本，单次执行不超过18min，保留游标可由root安全审后续跑；不要私放后台计算或后台子代理。若时间不足，先交脚本+已完成原响应+RPC ledger+已知cursor和唯一续跑命令，不丢进度。不是要求为了时限假造齐活。
健康裁决T289覆盖下文旧“异常退出”：syncing非false或headage>30s暂停数据读，每60s复查；连续2次正常恢复；连续异常>15min才终止并报。暂停/瞬时抖动不计质量失败，阈值/速率/次数帽全不放宽。
首轮只有模型自述，无可核raw，不引用其中自报链头/72tx/槽值作为真实输入；重新读实际源或已留raw（SHA核同可复用）。仅家庭127.0.0.1:8547，无第三方/新feed。新增请求要有原bytes，不把curl摘要当原件。原首轮ROOT若出现新文件先保全并核，再只补缺失，不删除、不覆盖。
本单不得扩大工程范围，R2所有写只能新OUT。下面是原任务完整范围，原output路径被本轮新唯一目录替换；原范围中“第1次”以本开头第2次为准。

# T287 T283追加续批：6连续块真实历史输入补采
禁止rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir自动清理/Delete File/覆盖重建；仅新唯一路径追加，临时目录mkdtemp或Rust keep()/into_path()只建不删。禁宽ps/args/cmdline/environ/凭据搜索转写，仅已知PID安全字段。禁生产key/签发/部署/LIVE/STOP/生产锁或账本/服务/节点~/rh/AGENTS。AMD续写仅/data2，nice10/≤4GiB/-j2，代码agent/编译不在sender/Ohio。只通过已知SSH d3-111-claude，不派子执行器。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
model gemini-3.8-flash effort high，档1第2次，实际交付，不只计划。20min检查点；长采集交游标/已知PID/命令给root续，原件保留不删除。本线已有T283补50K1状态/9receipt/税证任务，不重复那个人口；本次是独立续批。一级另派sonnet写真实WS客户端与影子binary，不重复写客户端。88770401未验证，>1%异常单列，不计已验证利润。

用户/一级明确本单仅家庭节点只读。仅AMD http://127.0.0.1:8547(家庭192.168.3.111 RH archive)，collector socket白名单锁此IP:port，0外部RPC/官方feed/Ohio/签发。chain应4663/0x1237。健康：headage>30s或eth_syncing!=false即暂停并交原值，不自行放宽；启动/每60s采health，≤3rps保守起逐请求记账，节点落后恶化即降/停。不碰节点进程/配置。
本单不重复50K1/9receipt/税证，只补连续块88142047..88142052，各块fullblock(eth_getBlockByNumber true)+完整receipts(优先eth_getBlockReceipts可用则一次，否则逐tx)+每笔debug_traceTransaction prestateTracer。所有standard0x0/0x2逐tx收，ArbOS内部0x64/0x6a如tracer不支持保留类型/错误，不默默当空成功。
起点固定88142046两池：V3 0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca的slot0/slot4；V2 0x8803c117ccae7b5146297876c2a25df135141c4d的slot8。兼留两池0/4/8原槽可读值，按真实布局标语义。代码/token/fee/identity来源按原fixture核，不能用V2槽喂V3。
从6块prestate逐tx触及汇总首触账户，采其在起点88142046的nonce/balance/code；不能把后续块prestate里的账户值冒初始父块。需要的storage槽亦区分初次观测时态与初始状态：不能把未来写后槽注入父态；若无法由原trace证明初值，按父块getStorageAt补对应槽或标缺口，交S决定，禁止空补0。所有块hash/parent链、tx顺序与receipt block/idx绑定。
先复用已存在且来源SHA可核的原响应缓存，无缓存则真实采。单响应≤16MiB、总原始响应暂设256MiB软检查点（非用户总预算），触达则保留进度并报root，不自删/裁断JSON。逻辑RPC无次数帽，实记录数/方法/字节/错误/elapsed/rate，不用retry风暴。明确每tx prestate response完整性，0新receipt不能声称已采齐。
交fullblocks/receipts/prestate/account_parent/pool_parent逐条请求+响应原bytes+SHA，CONTIGUOUS-INPUT-INDEX.json精确block/tx/trace/blocktag/账户槽source，RPC-LEDGER/HEALTH/collector源码+可受控续跑wrapper/真实stdout/stderr/exit+manifest。参数actualOUT新/data2唯一。20min先交真实进度，长跑需给root审脚本前台续；不私起无人管后台。采完转现S作者验证增量，你不改C/B代码、不跑真钱链。

本地唯一OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-contiguous-family-capture-r2-20261015T221939Z/evidence-20261015T221939Z；AMD唯一ROOT=/data2/liq-contiguous-family-capture-r2-20261015T221939Z；真实dispatch由controller保存，不伪造模型PID。

20min交实际执行结果，不要请求再次确认。原后台Task等待不构成交付。
