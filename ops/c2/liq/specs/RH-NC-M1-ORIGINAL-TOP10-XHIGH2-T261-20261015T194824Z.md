# T261 NC-M1 原普查Top10；第二档 gpt-6-luna xhigh 第2次
禁止rm/unlink/shutil.rmtree/os.remove/TempDir自动清理/覆盖重建/Delete File；产物只追加新路径，临时目录mkdtemp只建不删。禁宽ps/cmdline/args/environ，已知PID只查安全字段。禁key/secrets、钱包生产账本锁、STOP/LIVE、签名/发送/部署、新官方feed、节点管理/路由/AGENTS修改。socket必须白名单拦截，仅允许明确家庭节点地址，禁外部端点/代理/key2/key3。不得派子执行器。
来源：一级2026-10-15T19:46Z裁NC-M1，用户需要“NC是否可拿”的证据答案；本单第二档codex exec gpt-6-luna xhigh第2次，第一次T253已修方法但分类缺口大。若本次不达标，按v3上报一级派sonnet-5.5 high，不自动第3次。结论为负可接受，禁止把UNKNOWN硬填0/硬分③。
工程/产物只在家庭研究机别名 d3-111-claude 的 /data2 新ROOT（实际Intel E5-2686v4，即正确机器）；nice10/≤4GiB。Mac worktree只控制，不在Ohio节点或发送机编译/跑agent。

## 范围钉死
仅原普查Top10 NC，不做其余20随机、不扩人口、不外推$/天、不实现NC。冻结上一轮Top10 hash集合：/data2/liq-nc-m1-xhigh-20261015T192452Z/out/rows.jsonl 中stratum=TOP10；须回原普查来源核这是否原NC Top10，并交hash清单/来源字段/排序依据。若与原普查Top10不同，列差异并用原普查口径，不静默用NC并集替代。上一轮population218是有选择研究并集。
基准修正代码/原件只读：/data2/liq-nc-m1-xhigh-20261015T192452Z/{candidate,input/cache,out}；最终manifest 4234186b6b4d29917bf1125fc50dd2ad6f7f88786b7240a9d218066a945c3d69，源码/输出24SHA已根核。报告上一次8/22只是作者分类不是完整独立净流验收，不能引用为本次已证结论。
原响应缓存：/data2/t1-fastline-capacity-20261015T100509Z 与 /data2/t1-slow-capture-sim-20261015T093612Z 的requests.jsonl/resp，原普查相关输入在这两个源下可读。优先0新RPC；若缺决定资金分类的证据，允许只向家庭自建RH归档节点127.0.0.1:8547（在d3-111机器）的只读RPC补充，≤3rps，记原request/response/SHA/bytes，禁外部或Ohio回退。先核chainId=0x1237；正常健康syncing=false且head age≤30s；若不健康停止新读，保留缺口交上级，不假造证据。不要把整日链重新扫一遍。

## 必须实际做
1. 复制必要源码/公开缓存到新ROOT，原件保留，先核旧manifest。逐笔独立净流脚本：receipt Transfer + WETH Deposit/Withdrawal + callTracer原生value含顶层tx.value，排回滚子树，delegatecall不可当新value转账，wrap/unwrap不得双计；明确受益人/EOA/执行合约控制边界，不能把无控制证据的地址并成主体。按gasUsed×effectiveGasPrice扣实际gas，Arbitrum gasUsedForL1不再加一次。首笔含4337和亏损反例。
2. 逐笔从原始trace/receipt给①普查假阳性(净≤0/4337非套利)、②库存清扫(初始库存/用资缺口有证)、③真零本金闭环但解析失败(逐时借入→本金使用→偿还及首尾同币、非库存，指出解析器缺哪种结构)的证据。仅期末净正不能分③；仅没有初始余额也不能分②。需要本金证据时从已缓存trace逐步重建最低资金需求/借还事件、必要时家庭prestateTracer补到该tx精确前态，不能用N−1冒充块内index>0的tx前态。
3. 不得仅把10笔全写UNKNOWN即交“完成”；尽力补齐可改变分类的缺证，列每笔究竟缺什么及已执行补证命令；无法补齐则本次NOT_DELIVERED，保留真实缺口由一级升档。证据不足仍必须UNKNOWN，禁止为了完成要求编分类。
4. 只汇总③已证笔数与真实$合计、所需解析能力；若③为0要区分“10笔均有反证、无③”与“尚有未判样本、只能证实③下界0”，后者不得冒充回答。美元必须有同历史块的可核价格源/原件(如家庭归档上链价格或已验收历史报价)，旧常数ETH=$2430没有历史价格证据，禁称真实$；若缺美元证据明确原币和金额缺口，不编汇率。不外推日额、不bootstrap偏置研究并集。
5. 可独立复现的入口，输入10hash+原响应，阻网离线重算即出逐币gross/net/gas/分类与③汇总；不是读取RESULT再打印。独立抽核至少3笔，原件SHA、原币单位、净额与报告对账；原始stdout/stderr/exit、SOURCE-MANIFEST、diff、逐笔CSV或JSONL、10笔报告须全齐。对照测试：自有本金往返与真借还同终净额、4337、回滚/delegatecall、ETH/WETH去重，均实际跑。

反造假三条（逐字执行）：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
20min检查点；硬业务截止2026-10-15T20:40:00Z，尽量20:30前交。模型gpt-6-luna/effort xhigh/档位2/本任务第2次。不得仅交计划。实际ROOT=/data2/liq-nc-top10-xhigh2-20261015T194824Z；精确Mac控制worktree=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-nc-top10-xhigh2-20261015T194824Z；报告ROOT/out/REPORT-CN.md、RESULT.json、rows.jsonl、manifest.final.json、原命令记录。
