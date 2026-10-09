[DONE] T-030 BlockRazor RH feed接入、回滚与独立比较设计已交；只调研、不连接/部署

最终采纳T030-logs/correction-agy40/CORRECTED_PLAN_CN.md的更正边界，证据索引research-agy40/sources.json。首轮RESEARCH/STEP_PLAN/CHECKLIST/CLI中的换IP、代理、备用出口等建议全部REJECT并撤回，原件仅保留审计，不作为执行依据。二级抽查官方Node-required指南、角色已有REPORT-T017版本证据及修订关键段；AGY修订实际CLI exit0。未Node SSH、未连接任何feed、未读鉴权值、未购买、未服务操作。

产品选择：Nitro应采用Node-required（Standard或Ultra），官方声明按高度连续交付；Direct可能在拥堵时跳中间块，不作Nitro替代。公开接入说明采用WSS、鉴权token位于URL路径，逻辑参数为 --node.feed.input.url；实际值只从节点受限配置文件引用，不能进入argv/日志/报告。官方指南：https://docs.blockrazor.io/streams/node-stream/robinhood-chain/sequencer-feed；Ultra：https://docs.blockrazor.io/streams/node-stream/robinhood-chain/sequencer-feed-ultra。购买/订阅由用户自行决策，发送服务既有key不假定具有feed权限。

当前基线来自既有REPORT-T017：镜像v3.12.1-70fa99a，两个并列primary为OFFICIAL_PRIMARY与OFFICIAL_DELAYED，未设secondary-url。源码tag仅解释机制，不替代运行验证。紧急清零证据记录nitro409016有3条存量官方连接；其余直连为0。官方RH说明多个primary按sequence去重、secondary为严格备用：https://docs.robinhood.com/chain/run-a-full-node/。

替换草案（当前不执行）：用户订阅且服务商明确Node-required非节点客户端许可、限连、鉴权与断流恢复后，先做单一受控客户端测试；冻结当前安全配置与数据挂载信息，确认当前Nitro版本受限配置文件解析和token日志隐藏，校验拟替换的feed条目及chain4663/sequence/连续性。拟用已核订阅WSS配置取代指定primary条目，backup安排须单独裁决；保留其他Node/L1/数据目录参数。配置schema、热更新、免重启凭据注入均未经本任务实测，不提供可直接执行切换命令，不碰~/rh或生产配置。只有后续另行用户授权服务变更及可恢复条件成立，才由授权操作方在维护窗口应用并核sources_connected、head推进、gap、reconnect、最新块年龄。

回滚草案：保存原配置原件，变更失败则停止后续操作并交一级评估；在许可的维护条件下恢复原安全配置、核SHA/挂载、由授权操作方执行恢复与同步验证。目前官方403，恢复旧URL不保证重新连接，rollback_ready=false；官方解除封禁且恢复条件核实前不承诺低延迟实时回滚，更不得重启现nitro。严禁换IP/代理/新机器/IPv6绕过。断feed可能影响实时性，但不能断言节点永久失联或排序器停出块；L1路径可用性本任务未实测。

比较设计：待订阅和规则确认后，只启一个受控Node-required客户端，基准用现存nitro的本机8548 newHeads/已有日志，不新增官方连接。候选收到完整frame时先打同机monotonic戳，再解析sequence/message及块/txhash；对应本地块事件按hash对齐，保留负时差、缺失、gap/reconnect/drop和队列/解码阶段，分别报告coverage与P50/P90/P95/max。预注册采样时间与最低有效样本、观察完整性门槛；无权限/限连未知则实验BLOCKED。Direct若另行批准只作探索，不能外推Node-required。newHeads减raw-feed时差含Nitro执行/块聚合/PubSub，不是两源纯网络传输差；无法据此分离官方网络与节点处理。没有做性能或收益结论。

待确认：订阅产品与独立客户端许可/并发上限、token配置载体与日志隐藏、Node-required实际schema/chain4663、压缩协商、sequence补盲与断流恢复、官方封禁解除及恢复条件。资料中的Direct样例chain4663不是Node-required运行验收。其他价格/宣传速度只属供应商文档，未由本线测量。原修订稿仍有“旧连接是唯一同步生命线”“必然断连”等绝对措辞及示例ws://，不采纳：当前只保留连接事实与回滚未就绪判断，候选固定WSS。全部服务/配置步骤只计划，现禁令保持。

交付：T030-logs/research-agy40/sources.json；T030-logs/correction-agy40/{CORRECTED_PLAN_CN.md,correction-check.json}；日志agy-research-40min.log、agy-correction-40min.log。二级未重复全套研究，仅读来源/报告关键片段，最终判词以上述范围为准。

更新时间：2026-10-08T15:35:33.595294+00:00

---
历史进展与REJECT记录：

[BLOCKED] T-030 首轮文档研究已交；绕过封禁建议REJECT，AGY限定更正中

用户15:12Z明确授权BlockRazor RH sequencer feed接入方案研究。执行器AGY gemini-3.8-flash-medium前台2400s，spec T030-specs/research-agy40.md，日志T030-logs/agy-research-40min.log。交付目录T030-logs/research-agy40/，范围是权威文档、Nitro参数支持、配置替换/回滚草案、订阅后独立受控客户端比较设计。只访问公开文档网页，不连接任何feed、不探鉴权、不订阅购买、不改Node/生产/密钥。

当前nitro保留官方旧连接；官方403条件下旧URL不能保证回滚重连，严禁现在重启nitro/docker/systemd。未知认证/schema/限连/版本兼容项如实UNKNOWN，待用户订阅和后续授权后才考虑执行。

更新时间：2026-10-08T15:17:05.601348+00:00

首轮证据 sources.json/RESEARCH_CN.md 已落盘，Node-required与Direct语义由二级抽查官方文档支持；但STEP_PLAN/CHECKLIST/CLI建议独立出网IP/代理等绕过，违反紧急禁令，不能采纳。已派T030-specs/correction-agy40.md（同AGY前台2400s，log agy-correction-40min.log），新目录correction-agy40/；保留原件。最终须撤回绕过建议，只认可官方解除封禁作为旧feed重连的前提，rollback_ready=false；不把Direct测试外推Node-required、不把newHeads当原feed戳、不声称当前源码tag等于部署版本。不连接任何feed/Node。
