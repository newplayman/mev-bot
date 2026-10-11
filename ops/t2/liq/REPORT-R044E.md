[DONE] R044E 两轮验收后部分接受：已证日志统计合入，可修因果比例 UNKNOWN。
三级 c3e90c06；根6项测试通过，真实离线重跑 summary 逐字段一致，11 pinned输入/11输出SHA核验，3类raw逐字核验。
tri 不完整行34,298；metrics34,308，records_truncated10，差10，不补造尾行。
缺池状态16,456；窗口未初始化16,362（SLOT0_CALL_FAILED: MULTICALL_SUBCALL_FAILED）；缺市场引用1,480。
涉及391池，唯一block-cycle-pool key24,328；逐行/池/cycle关联CSV保留。
源码候选tri_runner.rs生成门槛：缺引用、缺store状态、V3/V4窗口未初始化；运行binary/source对应仍UNKNOWN。
V3 bitmap/超窗口/V2 reserves/税/decimals细分、初始化前与运行中失效仍UNKNOWN，日志不足以强分。
bootstrap按真实metrics读取：10,948成功＋460失败＝11,408，失败率4.032258%；失败pool/tx映射UNKNOWN。
冻结RPC本地读取52,509行，error1（样本DEGENERATE），缺params/job关联，不能把460摊派给具体交易。
D516主桶仍是相关证据；tri同窗共池380/516，同路线证明0；全部FN636的tri同窗关联441。
三类raw：line1缺ref、line1486缺state、line3562未初始化；raw_json/行SHA/池元数据保存于raw_cases.json。
输入缺失或SHA不符实测fail-closed；真实反例覆盖共池非同路线、全局失败不归因tx、缺因果证据不提升可修。
根小修stdout bootstrap_failed改读取实际metrics，避免重新写死460；summary统计未改动。
已证明可修：source0、engine0、both0；tri行UNKNOWN34,298（100%），D516也全部UNKNOWN。
因此家庭节点能补/engine需改比例均未能量化；0%是已证下界，潜在0–100%不作预测、不相加。
39个n<5原reason分层标DEGENERATE；UNKNOWN不表示状态源或engine已被证伪。
证据T001/R044E-ROOT-ACCEPTANCE.json、out/r044e/data/；0外部RPC，原始包与输出保留。
R044F离线准备因Gemini额度阻塞；无构建产物、不重试换模型；预案保留，家庭节点及2h影子未启动。
已更新TASKS/状态板并notify一级；本题无第三轮审。
