# 第二次同档实际执行；不再等待方案确认
本任务所有只读采集已授权。禁止只交计划/“请审阅后继续”；不要使用Task/Agent/子代理/后台模型任务，单一模型在前台完成文件创建与工具执行。首轮本地OUT及AMD目标ROOT均不存在，未交付采集器；这不是节点健康暂停，也不是权限审批拒绝，计档1第1次不达标。本轮gemini-3.8-flash effort high/档1第2次；再次不达标按v3升codex luna xhigh，不可第三轮agy。
立即先写新OUT里的collector.py和run wrapper（不要先长篇调研），做仅本机socket白名单与append-only留存，然后真实采集。2分钟内先有实际脚本，单次执行不超过18min，保留游标可由root安全审后续跑；不要私放后台计算或后台子代理。若时间不足，先交脚本+已完成原响应+RPC ledger+已知cursor和唯一续跑命令，不丢进度。不是要求为了时限假造齐活。
健康裁决T289覆盖下文旧“异常退出”：syncing非false或headage>30s暂停数据读，每60s复查；连续2次正常恢复；连续异常>15min才终止并报。暂停/瞬时抖动不计质量失败，阈值/速率/次数帽全不放宽。
首轮只有模型自述，无可核raw，不引用其中自报链头/72tx/槽值作为真实输入；重新读实际源或已留raw（SHA核同可复用）。仅家庭127.0.0.1:8547，无第三方/新feed。新增请求要有原bytes，不把curl摘要当原件。原首轮ROOT若出现新文件先保全并核，再只补缺失，不删除、不覆盖。
本单不得扩大工程范围，R2所有写只能新OUT。下面是原任务完整范围，原output路径被本轮新唯一目录替换；原范围中“第1次”以本开头第2次为准。

# T283 K1缺状态与税证据真实只读补采
禁止rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir自动清理/Delete File/覆盖重建；仅新唯一路径追加，临时目录mkdtemp或Rust keep()/into_path()只建不删。禁宽ps/args/cmdline/environ/搜索或转写凭据；只按已知PID查pid/ppid/lstart/stat/comm。禁key/secrets/真实钱包/签发/部署/LIVE/STOP/生产锁或服务/节点~/rh/AGENTS。AMD续写只/data2，nice10/≤4GiB/-j2；不在sender/Ohio节点编译或跑agent。只用已知SSH d3-111-claude，不扩权限，不派子执行器。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
model gemini-3.8-flash，effort high，档1/第2次。agy2已accept-edits，必须实际执行交文件，不只出计划。最多20min一个短单；长计算保留游标/脚本/已知PID交root受控续跑，不丢后台任务。SSH本身可用，应用网络按各单允许清单拦截，禁止第三方网络。
基线B：d3-111-claude:/data2/liq-g2-stageb-20261015T211921Z；MANIFEST.json SHA5377539c637c763b7cb7a5aa543fcaf8df0005ad19074de24e485a47c875679c；统一lock8bb786b517160b43030ea28ff18503d933b0202cdba5f753c70d3abc6584a22b；原语g2_stage_a_runtime4318178eede9d83577fba0e12b5c1c15a291527609e4044b4f3d67a1e910c633。先SHA核，原ROOT和旧证据禁止任何写。T27847bf8c31+A1–A4c3224f10以及一级INBOX21:40裁为范围；可读本工作树ops/c2/liq/INBOX.md末节。
一级已抽核M1/M2离线接受：55事件/42提交42不同块17重块/13拒，41事件逐wei对齐0差，search p50251us/max337us，runtime原语未动，strace仅loopback/UDS，SIGKILL4×3和12反例；这些是待独审对账事实，不能先采信。M3仅3/53有N−1诊断找回，生产税未知仍Unsupported。88770401的3%候选未验证，不计盈利，>1%异常单列。

这是实际采集任务，不只写spec。只允许AMD上的http://127.0.0.1:8547（家庭192.168.3.111 RH archive），RPC读eth_chainId/eth_syncing/header/receipt/getCode/getStorageAt/eth_call，以及必要只读trace，不访问外部端点/官方feed/Ohio备用。采集器socket allowlist必须只允许这个IP:端口；不复制key，不读secrets。
输入 /data2/liq-g2-stageb-20261015T211921Z/out/M3/k1_state_request_list.json SHA101eb4ea0a818316bba3f0917701d160c4413ad0df3cccf4623bb6ab93553187，有50个N−1请求。先核chain4663(0x1237)。按本单一级明确健康闸：执行层head age>30s或eth_syncing!=false即暂停采集并报实际值，不自行引用旧历史例外放宽。只读RPC≤5rps保守起，无次数帽但记录logical请求/字节/错误；启动及每60s复查健康，不拖追块。
1. 先复用已有原响应缓存SHA、缺的再采；所有请求/响应原字节(含blocktag)新唯一/data2 OUT顺序追加、SHA/时间/方法/HTTP/逻辑id一一对应，禁止覆盖或delete旧响应。所有状态按各自N−1固定块号，不用latest替历史。
2. 50请求逐笔登记完整/不完整。先取9笔pools_known=false的receipt，以Swap emitter/logIndex+PoolManager事件标PoolKey枚举路线和池；不解竞品packed calldata。receipt触及不等于生产REVM脏集合，不混口径。若数量不是9报告实际。V4 pool=0零地址是sentinel，不能当池；从已知Initialize/PoolKey原件恢复身份，未知hook/identity显式Unsupported，不虚造。
3. V2按已证布局核reserves（不能盲用slot8在变体），token0/token1/factory/fee来源；V3 slot0/liquidity、fee/tickSpacing、bitmap/ticks覆盖实际报价窗口，状态范围不足单列，不给空数组充完整。V4无hook按确证PoolKey/PM/storage layout读slot0/liquidity/ticks；未知布局/证据不全留UNKNOWN。
4. 对宇宙涉及代币建立税证据索引：真实eth_call+stateOverride模拟transfer、比较sender/recipient前后余额，或可审核code/storage证据。不得因为普通ERC20 ABI/无transfer事件扣税/decimals/一次未调用就填税0。若用override，明确只覆盖必要balance/nonce、不覆盖会决定税的状态，保存代码hash/固定块/金额/方向/调用者与完整前后响应；上下文依赖/无法成功模拟/余额来源不可信即税UNKNOWN。0真实签名/交易发送。仅证实范围内税为0才能供生产注册；跨时间/金额/白名单条件范围明示，不外推所有情境。可先交状态和缺税列表，勿为凑清零写结论。
5. 产出适配S作者的STATE-INDEX.json（tx/N−1/pool/state字段/raw路径/SHA/完整性/税证明引用），RECEIPTS-INDEX.json、TOKEN-TAX-EVIDENCE.json、RPC-LEDGER.json、REPORT-CN.md≤60行、collector源码+运行wrapper/真实stdout/stderr/exit、完整manifest。采齐给root转S复跑M3，自己不改B代码/不跑签发。需要长跑则20min检查点交已采真实数+续跑游标/命令；不把退出0当采齐。

本地唯一OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-k1-state-tax-capture-r2-20261015T221939Z/evidence-20261015T221939Z；AMD新唯一ROOT=/data2/liq-k1-state-tax-capture-r2-20261015T221939Z。原件路径/SHA与实际命令输出必须交付，最终不要只说计划。

20min交实际执行结果，不要请求再次确认。原后台Task等待不构成交付。
