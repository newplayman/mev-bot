[DONE] T-016 用户A/B 30/30成功上链；原始记录/30回执复核完成，发送路径差距另见T-027

## 最新交付（覆盖此前不可用/节点阻塞结论）

BLOCKRAZOR Ohio已纳入SEQUENCER/EIRA/BLOCKRAZOR三方A/B与默认关闭的并行广播候选。零真实交易，用户认证值只在节点进程内读取，不写入argv/本地/日志/报告，未改密钥文件。鉴权差分：无认证空params发送401，按官方Bearer后400/-32000，节点内部分类为参数错误而非认证失败，方法路径到达参数校验层。无认证health也200，故不能把health当鉴权证据；未证明有效raw接受/传播/落块。远端是send-only，chainId4663由节点8547确认，远端chainId未实测成功。

|BLOCKRAZOR区域|health n/HTTP200|DNS P50/P95 ms|TCP P50/P95 ms|TLS P50/P95 ms|health RTT P50/P95 ms|
|---|---:|---:|---:|---:|---:|
|Ohio|30/30|0.598/1.241|0.301/0.502|2.241/2.650|0.575/0.651|
|Global|30/30|0.637/4.741|1.224/4.331|3.737/4.806|2.500/3.193|

AB冻结75db3a0a，58/58 release tests+clippy通过；包35e2faa7…1980，父级1486文件精确对账，实际无密钥dry exit0，10笔4/3/3、fee上界14907000000000 wei不变。最终配置5899405c…b52添加P4_WINDOW到每次发送guard。广播冻结834b5105，userinfo拒绝补丁后13focused、三种clippy及Darwin default/live构建通过；70/0/1全sender属于前一4b6快照。两个工作树clean、均已push并核远端SHA，独立抽验通过。BR只允单个provider、强制Bearer和>=5秒发送间隔，缺/空认证fail closed；AB等待后重查STOP/进程，广播BR过限只跳该端点，其余继续同raw/hash/nonce，默认关闭。

P4窗口后来解除，834b5105 nodegate attempt1按预批在独立/data目录nice19执行，实际exit0：33项均符合预期（含2项oracle缺applied_jobs的预期exit1），f1/f2 legacy SAME、run3/run5 legacy确定性与block-final A/B六文件一致、default符号检查通过。72条健康记录max head lag1.111s，根盘max62.69%、data max56.89%；无生产启停/部署/真实交易。节点Linux default rh-engine SHA 1de99ac7733376c684d8975784eae3e47bdd0be756635dd2776f2d982f2e4baa，actual build-info test_bypasses_compiled=false/features=[]；这是只读闸门二进制，Node live广播未运行。

- 端点证据：T016-logs/endpoint/20261008T075242Z-results/parent-validation.json、blockrazor-auth-parent-validation.json、blockrazor-local-chain-check.json。原采样末尾Content-Type错误exit2与单项补测exit0均保留；remote历史累计818行。
- 工具/广播证据：T016-logs/ab-tool-0744/parent-final-validation.json、parent-final-user-command-validation.json；broadcast-update-userinfo/parent-final-validation.json；independent/FINAL_BLOCKRAZOR_ENDPOINT_REVIEW_CN.md。
- 节点证据：T016-logs/independent/node-gate-834b5105a45639a9259691e0a6c4735ef7f321c8-parent-results/parent-validation.json、results.json、health.jsonl、actual-node-binaries.json；同SHA attempt1 gate log/exit与源码archive manifest。

最新用户一键命令：T016-staging/ab-tool-0744/USER_COMMAND_CN.md（最终config.three-endpoints.final.user.json）；广播配置：T016-staging/broadcast-0744/broadcast.config.three-endpoints.node-env.json。命令仅交给用户审阅账户独占/guard后自行执行，本线未运行该helper或任何live路径。T016本轮全部交付完成，等待INBOX。

## 以下为历史证据与修订记录

T016 源码已提交到独立分支 `r20/rust-p4-send-multi`，commit `95a864facbd70906e239f579f09178b30e545525`；提交后工作树 clean，父级已push并核远端ref。实现默认关闭；显式 live opt-in 复用单一已签名 raw 交易，以固定 worker/有界队列并行发送，只有严格匹配响应才确认成功，全部失败时保留原 ambiguity/halt 路径。配置先校验公开结构，全部 live 闸门和 LiveKeys 检查后才读取环境认证或 key 文件。key 文件只接受当前用户拥有、权限安全的普通文件，以 nonblocking/no-follow 打开并限制 4096 字节。

最终命令、真实退出码、日志 SHA、源码 SHA 和 release 产物 SHA 在 [commands-exits-final.json](T016-logs/broadcast/commands-exits-final.json)，实现限制与端点证据在 [IMPLEMENTATION_CN.md](T016-staging/broadcast/IMPLEMENTATION_CN.md)。补齐真实 panel 夹具后的 rust release tests 也按原命令复跑 exit 0（phase3 8/8、engine_tests 14/14；首轮缺夹具失败保留并解释）。当前 SHA 的 sender test-mock all-targets、sender default/test-mock/live clippy、engine default/test-mock/live clippy、engine live armed gate 27/27、default 与 live release build 均 exit 0；两个独立 release 产物 build-info 显示无 test bypass；各自明确扫描 5 个产物/35 模式，0 违规。早期 31 命令中的 12 个失败均保留在索引；只有具备匹配后续命令证据的项目才关联关闭结果，其余不作已关闭声称；engine full test-mock 160-pass 是 logger 阶段快照，未冒称 final 环境密钥延迟解析变更后的全量复跑。

广播代码实现验收的loopback TLS测试仅用本地假RPC/permit；父级另按T016授权进行了节点只读端点测试，没有读取真实signer私钥、签名发送或部署。Eira 只读探测确认 chain id 4663、空参数方法返回 `-32602`；BLOCKRAZOR只读为HTTP400、空params发送方法探测HTTP401，认证与广播兼容性仍未确认。T023 在 sender.rs/types.rs 有独立重叠，本分支未合并其改动。一级独立审阅及 node gate 由父级继续处理；本报告不代表这些外部步骤已完成。

分支 `r20/rust-p4-send-multi` 最终SHA `95a864facbd70906e239f579f09178b30e545525`，基线int5c，clean且已推送/核远端ref。本地default/live release与build-info均exit0、test_bypasses_compiled=false，显式5产物35-pattern符号检查零命中；sender47项mock及所有集成、default/test-mock/live clippy、engine live armed27/27均过。engine完整mock在logger快照160项通过，此后只是配置迟读/私有文件边界变更，受影响tests复验，未冒称最终SHA重新执行长run3全套。完整矩阵初始31命令12失败留档（lockfile/provider/fixture/lint等），最终索引逐项关联后续输出。

一次完整mock中的并发测试曾ID49/50失败，原断言未放宽；最终完整serial harness通过但内部50次race仍并发。父级基线同一测试首次+10次通过；原因未确定，不称基线flaky。最终95a864固定SHA在独立target连续10/10通过，另真实loopback广播8/8、env早闸门1/1通过；首轮49/50失败仍保留，原因未定。

节点闸门预批已尝试：`launch_node_gate.py --sha 95a864...` 实际exit78，首个节点动作检测到P4_WINDOW，gate_started=false，未SCP/解包、未节点构建/回放/RPC。源码本地git archive逐文件核SHA，归档与前置证据位于 `T016-logs/independent/t016-node-source-95a864facbd70906e239f579f09178b30e545525-attempt1.*` 和对应preflight.log/preflight-exit.json。节点33项闸门及Linux产物尚未完成，不能复用T011旧SHA通过结果。

当前广播草案 `T016-staging/broadcast/broadcast.config.eira-sequencer.node-env.json`：EIRA + 现用sequencer。BLOCKRAZOR退出当前组合，原草案只作未验证历史；补好后由主脑通知本线补测。

最终Rust fixture失败项补证：tracked generator及tracked输入按实际命令生成ignored panel（生成日志 `broadcast/matrix/panel-fixture-generation.log`）；原Rust release命令复跑 `rust-release-test-after-panel-fixture.log` 实际cargo_rc=0，phase3 8/8、engine_tests14/14及其它组均过。没有杜撰JF稳定矩阵；最终索引SHA256 `e39d8d75b7c41b1ce05742629cf8bffefc6c990c7ec86870d433b6bc4977ab29`，父级逐条实核当前16命令日志SHA/exit、6源码SHA、两binary SHA并实际执行--build-info。父级证明 `broadcast/parent-final-validation.json`。

两candidate独立报告 `independent/FINAL_ENV_REVIEW_CN.md`，同目录final-focused/race原始命令输出；两份父级远端ref日志。当前EIRA+SEQUENCER配置不修改冻结source/worker归档；新增root配置与说明单独见两个 `CURRENT_COMBINATION_CN.md` 和 `T016-logs/current-combination-parent-manifest.json`。root新增AB草案实跑dry退出0，transactions=10/worst_case_gas=278140/worst_case_fee_wei=14907000000000/key_read=false/network=false，见 `ab-tool/parent-eira-sequencer-dry.log`。

## 待一级协调（无部署/交易放行请求）

1. T024维护结束且一级按既有流程退出P4_WINDOW后通知本线：按已预批的同SHA新/data目录、nice19、独立target续跑33项节点闸门；当前没有节点Linux binary/gate通过证据。现有source/gate本地包及失败前置不覆盖，重试使用attempt2。
2. BLOCKRAZOR按一级本会话批复暂不可用；用户补好现有0600文件后由主脑通知补测，URL/key继续只在节点进程内，不进入argv/log/report/git。
3. 当前候选默认关闭；若未来要集成T023/部署/实盘启用，另走一级与用户流程。此报告不放行任何真实签名发送。

## 补充T016 本轮执行（用户续令）

已重读INBOX补充，仅NODE process source /home/ubuntu/rhlive/secrets/send_endpoints.env，变量值未导出。既有EIRA链4663、方法空params -32602；BLOCKRAZOR此前30次只读HTTP400、空params发送HTTP401，按一级批复暂不可用、补好后再测。当前正在补测新文件，不把旧401当新鉴权成功。

本轮072457探针未创建结果目录，health RuntimeError，probe exit2、端点样本0；收集器尝试scp不存在目录exit1，原输出保留，已改launcher只在目录确实创建后收集，未删除任何内容。072727只读诊断固定代码LOCAL_HEALTH_LAG，根盘61.87%，Nitro PID2932125；T024在072544重新开始DEBUG重试。072925只读复核lag1.091s/RTT1.617ms通过。073000探针39行（EIRA冷30均4663、暖9），实际exit2护栏RuntimeError，结果已逐项复算并标partial；未放宽guard。

具体用户配置和一键命令已写 `T016-staging/ab-tool/config.eira-sequencer.user.json` 与 `USER_COMMAND_CN.md`。read RPC用节点loopback；账户公开地址和signer文件引用取自T013/T015既有证据，不读取私钥，用户运行时会核key地址/chain/nonce/STOP/进程/预算。owner guard仍需用户核对，--owner-exclusive是用户独占声明，不能由marker不存在证明。默认10笔、gas最多278140、含保守预留的fee上界14907000000000 wei，实际估算超gas cap或nonce不等即停。该配置本地dry实际exit0/key_read=false/network=false，父级记录在ab-tool/parent-user-command-validation.json。

命令由用户审阅后自行执行（本线不运行；P4_WINDOW/维护未结束时helper会拒绝）：

```sh
bash '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/node/T016-staging/ab-tool/stage-and-run-user.sh' ubuntu@18.191.158.48 '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/node/T016-staging/ab-tool/config.eira-sequencer.user.json' --live --ack --owner-exclusive
```

普通模式随机轮转EIRA/SEQUENCER不同nonce；需要同一signed raw/hash/nonce并行实验时由用户在末尾加--fanout-identical。包含feed hash到达、receipt qb+N与块内index，无真实落块结论。源码eae46b9f已54tests/禁redirect/独立4抽跑；广播95a864fa独立8+1与race10/10；均已push、不部署。

## 本轮补测最终结果

|端点|冷连接n/成功|DNS P50/P95 ms|TCP P50/P95 ms|TLS P50/P95 ms|只读RPC P50/P95 ms|
|---|---:|---:|---:|---:|---:|
|EIRA|30/30|0.615/1.619|0.411/0.461|4.366/4.989|0.555/0.641|
|BLOCKRAZOR|30/0|0.600/3.376|0.403/0.504|2.225/2.380|未验证|

EIRA当前文件30/30返回4663；本轮另一次空params eth_sendRawTransaction实测HTTP200/-32602，表示方法可识别，并未发送任何raw tx。BLOCKRAZOR改为遵从文件中的合法HTTP认证头（拒绝传输控制头/换行）后，30次只读仍HTTP400，空params发送HTTP401；无链/鉴权成功证据，不能纳入A/B有效候选。错误响应RTT P50/P95 0.589/0.702ms仅属错误响应。未输出认证头名、URL/key、NOTES/METHODS值。

证据：073000 EIRA30冷/暖9（health guard后exit2、partial）；073330结构检查拒绝0请求，原因INVALID_AUTH_CONFIG为探针原先固定头名限制，已改用HTTP字段名语法与传输控制头禁用，不改健康护栏；073725 BLOCKRAZOR31行采样正常exit0；073907 EIRA一次方法检查正常exit0。上述source/launch SHA、raw rows/P50/P95都已父级实核。当前全历史采样累计722行（651历史+39+31+1），其它拒绝均0行；没有任何真实交易。后一轮5健康记录Nitro PID2932125稳定、max lag0.701s/RTT0.779ms、根盘max62.01%。健康停止与T024重试时段注明，不把部分暖样本当30次完整结果。

落块A/B具体命令已就绪为USER_COMMAND_CN.md，用户先审阅owner guard/账户独占与费用，P4/维护结束后自行运行。默认比较EIRA+现用SEQUENCER，10笔；BLOCKRAZOR待主脑通知修正后再补测。既有广播节点gate仍实际P4_WINDOW exit78、未通过；本轮不重复启动重闸门，不部署、不启动生产进程。

## 用户资源策略更新

用户已明确额度不是约束、三级可充分并行，先前省额度/合并派活提示作废。当前最新只读预检仍P4_WINDOW在位，节点根盘/data低于85%，未启动任何研究RPC或重闸门。证据 `T016-logs/resource-policy-node-preflight.json`。T016 nodegate仍待维护结束，已有EIRA/工具/广播成果可供一级继续决策；资金及真实执行须按具体运行授权与限额。

## 用户补填后与07:44Z官方合同更正（进行中）

074242Z仍按原文件认证头进行31次零交易采样，probe实际exit0，cold 30次HTTP400、空params方法HTTP401；不能据exit0声称接口通过。父级逐项复算通过，证据`T016-logs/endpoint/20261008T074242Z-results/parent-validation.json`。该批cold DNS/TCP/TLS P50/P95分别0.627/1.345、0.351/0.550、2.220/3.441 ms；错误HTTP响应0.610/0.808 ms不代表有效RPC发送延迟。5条健康检查PID2932125稳定，最大lag1.106秒、根盘62.15%以内，累计历史753行，零交易。

节点内只输出结构布尔值的诊断证实AUTH_VALUE现已非空，但原文件认证头不同于官方Authorization。未导出任何值。最新INBOX 07:44Z优先：BLOCKRAZOR是send-only，`eth_chainId`不支持；链状态走8547；使用文档Bearer格式、Ohio/Global `/health`各30次，方法确认只用空params或文档，绝不生成signed raw。参考[官方方法](https://docs.blockrazor.io/transaction-submission/transaction-sending/robinhood-chain/eth_sendrawtransaction)、[保活](https://docs.blockrazor.io/transaction-submission/transaction-sending/robinhood-chain/health-check)、[区域](https://docs.blockrazor.io/transaction-submission/transaction-sending/robinhood-chain/endpoint)。测量正在进行；已派三级给AB加>=5秒发送间隔、统一Bearer，以及广播BR过限跳过且保持其他同raw端点立即发送。候选默认关闭，不部署。

### `/health` 实测与鉴权边界

075242Z Ohio/Global各30/30 HTTP200，DNS/TCP/TLS/health P50/P95(ms)：Ohio 0.598/1.241、0.301/0.502、2.241/2.650、0.575/0.651；Global 0.637/4.741、1.224/4.331、3.737/4.806、2.500/3.193。7次健康sidecar Nitro PID2934059单轮稳定、max lag1.072s、root62.85%；两轮之间t2-p4维护重启，不能声称跨轮PID稳定。父级重算60行计数/quantile/health通过，文件`075242Z-results/parent-validation.json`。末尾附加本地chain调用因缺Content-Type而JSONDecodeError、原始exit2保留；不重测60样本，独立只读补项HTTP200/4663 exit0，`blockrazor-local-chain-check.json`，未来脚本修正不覆盖旧SHA。

075524Z零交易对照：无认证与有认证 `/health` 都HTTP200，因此该接口**不证明鉴权成功**。Bearer空params方法HTTP400/-32000，单靠code不能区分auth/params错误；继续只在节点内部将错误文本分类成固定布尔，不导出文本。链4663来自节点，远端不支持chainId，方法支持的公开依据为官方文档，尚无真实接受/落块证据。累计远端样本816行（753+60+3），另chain只读1次，不把其计入远端样本。

### 鉴权差分补测最终结论

075629Z初次语义检查被健康护栏拒绝（exit2、0请求）保留，未放宽健康条件。075709Z后续探针实际exit0、两次EMPTY params：无认证HTTP401；节点内按官方格式构造Bearer后HTTP400/-32000、auth_invalid_error=false、params_error=true、method_not_found=false。原消息仅节点内部分类，不进日志/报告；该次鉴权通过至参数校验层，方法路径可达，不代表有效raw接收或落块。证据`T016-logs/endpoint/20261008T075709Z-run.log`、同时间exit/launch JSON；独立审阅`T016-logs/independent/BLOCKRAZOR_PROBE_REVIEW_CN.md`。当前remote样本累计818行，0真实交易。

BLOCKRAZOR Ohio可加入三方候选（SEQUENCER/EIRA/BLOCKRAZOR），send-only属性保留；chain4663由节点8547返回，远端不支持eth_chainId，不能标成远端chainId实测。用户A/B工具与广播新增官方Bearer与>=5秒发送间隔正在验收，候选默认关闭、旧冻结产物保留、不部署。

最新节点gate前置已发现P4_WINDOW不在位，磁盘与无并发cargo/rustc通过；834b5105 attempt1已按预批启动，独立/data目录、nice19、P4/根盘85%/head lag2s持续guard。此前P4拒绝为历史记录，不能作为当前状态。最终工具75db3a0a与广播834b5105已clean并push，独立复核通过；等待节点闸门实际结果，不部署。

## 新冻结三方候选与用户命令

AB最终75db3a0ad1c22758d64a028705fb6c93c62d3aa0（r20/rust-lprobe-endpoint-ab），58/58 release tests、clippy与格式/shell检查通过，已push并核远端ref/clean。包35e2faa7…1980，父级与git archive精确对比1486文件；源码/11条worker command-log hash/helper pin均实核，父级实际三方dry exit0，10笔4/3/3、key_read=false/network=false、fee上界14907000000000 wei不变。最终用户配置SHA 5899405c16ab5edf4d9c1787e3d71e27591a4652bd7e5dec58c058bc9ae09b52，仅比冻结示例追加P4_WINDOW per-send guard，另一次实际dry同样exit0。该JSON由helper单独计算/传输核验SHA，源码包manifest所指旧示例保留，不冒充已变更旧包。证据ab-tool-0744/{parent-final-validation.json,parent-final-user-command-validation.json,commands-exits-final.json,parent-remote-ref.log}。

广播最终834b5105a45639a9259691e0a6c4735ef7f321c8（r20/rust-p4-send-multi），834新增拒绝env/literal URL中的实际username/password，在Ohio覆盖前验证；当前13focused/三种clippy/双release通过，父级当前source/10条command log/binary SHA与实际build-info复核通过，已push并核远端/clean。上一4b6c8b42的70 passed/1ignored全sender与armed-gate回归保留，不能把它写成834全量复跑。Darwin default19b2baae…/live8b139186…，test_bypasses_compiled=false；不是Linux部署产物。四次初始fixture编译失败及cargo home配置失败保留，修正后相关命令实际0，未改健康/风控断言。证据broadcast-update-userinfo/{commands-exits.json,parent-final-validation.json,parent-remote-ref.log}。

两个候选均只允单个BR provider、缺/空/Bearer空token拒绝，统一固定Authorization Bearer；官方URL先验再内存派生Ohio，用户密钥文件不修改。AB强制>=5秒且等待后重查STOP/活动发送进程；广播BR冷却期记rate_limited并跳过该端点，其余立即继续同一signed raw/hash/nonce，不重签/换nonce/重试，默认关闭。独立四项loopback抽验与静态复核通过，FINAL_BLOCKRAZOR_ENDPOINT_REVIEW_CN.md。标准url crate对空@会规范移除，父级实际rustc执行验证url-canonicalization/result.json；非空username/password仍拒绝，不扩展无凭据原串边缘情况。

最新用户一键命令（只准备，本线未执行）见`T016-staging/ab-tool-0744/USER_COMMAND_CN.md`，覆盖此前EIRA双候选命令；配置为`config.three-endpoints.final.user.json`。广播配置`T016-staging/broadcast-0744/broadcast.config.three-endpoints.node-env.json`。具体命令：

```sh
bash '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/node/T016-staging/ab-tool-0744/stage-and-run-user.sh' ubuntu@18.191.158.48 '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/node/T016-staging/ab-tool-0744/config.three-endpoints.final.user.json' --live --ack --owner-exclusive
```

用户仍需审阅账户独占guard；该声明不由marker缺失证明。同一signed tx三路并行可自行增加--fanout-identical，仍10笔与既有费用cap，不能由receipt归因获胜通道。不改资金/ARM/STOP/生产服务，不部署。

补充重读核对 2026-10-08T08:36:26.526231+00:00：本会话再次提示的07:44Z条款均已由以上最新交付覆盖；本轮只核对既有JSON/证据，不重复节点探测，不执行用户live命令。Ohio/Global POST health各30/30、Bearer鉴权差分、单BR>=5秒与三方配置均一致。

放行续令对账：任务全局attempt1为95a864节点前置P4拒绝exit78；全局attempt2为最终834b5105，在08:04:24Z移除窗口之后完成33项gate/exit0。launcher路径按SHA独立编号，因此834路径显示attempt1，不更名既有证据。该轮首条health 2026-10-08T08:21:01.876551+00:00，末条 2026-10-08T08:31:44.285786+00:00。补测/三方一键命令均已完成且输入未变，不重复构建；编号对账证据T016-logs/independent/T016-attempt-number-reconciliation.json。

## 用户补充：30笔均衡版（2026-10-08T09:22:06.439415+00:00）

[DONE] T-016-30：本地实际dry exit0，SEQUENCER/EIRA/BLOCKRAZOR各10笔，seed随机配对交错。仅修改 max_transactions 10→30、max_total_gas 278140→834420、max_total_fee_wei 1000000000000000→3000000000000000，其余字段逐项相等。BR源码≥5秒+20ms裕量/等待后复查与40笔硬上限不变，沿用75db3a0a及原helper/源码包。

实际dry worst_case_fee_wei=44721000000000（0.000044721ETH）、worst_case_gas=834420、key_read=false/network=false，30个不同nonce。配置SHA256 `0b8b4e0101bbcf02bfbebd8dddaead4dfb44d5ae60d4bd35c87971b8c10a4121`。本轮无节点helper/部署/签名/发送。证据 [parent-30-balanced-validation.json](T016-logs/ab-tool-0744/parent-30-balanced-validation.json)、[parent-30-balanced-dry.log](T016-logs/ab-tool-0744/parent-30-balanced-dry.log)。新配置 [config.three-endpoints.30-balanced.user.json](T016-staging/ab-tool-0744/config.three-endpoints.30-balanced.user.json)，默认用户说明入口已更新为30笔，旧10笔配置与说明另保留。

用户一行命令：
```sh
bash '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/node/T016-staging/ab-tool-0744/stage-and-run-user.sh' ubuntu@18.191.158.48 '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/node/T016-staging/ab-tool-0744/config.three-endpoints.30-balanced.user.json' --live --ack --owner-exclusive
```

## HTTPS 紧急修复实际验收（2026-10-08）

冻结提交 a10433e65c580abf5d6d4413bfc21a177f8d1326，分支 r20/rust-lprobe-ab-tls，工作树干净。reqwest 启用 rustls-no-provider，构造发送 client 前安装 ring；Cargo.lock 更新，无 aws-lc-rs。广播候选834b5105原已有TLS及ring，无需改动。

父级实际复跑61项测试全部通过，clippy -D warnings exit0；本地 eira-url-key 30笔 dry exit0，10/10/10、gas cap834420、fee cap3e15保持。新增 ignored regression test_tls_smoke_real::production_binary_tls_smoke_against_real_endpoints，调用非cfg(test) CLI。原HTTP mock/dry验收遗漏TLS能力，旧版就绪结论已撤回。

节点新目录 /data/t016_tls_a10433e65c58_20261008T100604Z，nice19/jobs2、源码/target/tmp/CARGO_HOME全部/data，根63%/data60%、P4_WINDOW不存在。release --locked 构建与节点默认dry均exit0。二进制SHA256 010a5da8cb62f193b4f896e88377e21cf3c2ddd0805ca25ab7ae349a477efd49。

实际 --tls-smoke exit1：
- SEQUENCER：HTTPS200、6ms、rpc_response失败；独立零交易只读复核 eth_chainId 返回JSON-RPC -32601（方法不存在），无法取得chainId。
- EIRA：HTTPS200、chainId4663、5ms、ok=true。
- BLOCKRAZOR：Bearer POST /health，HTTPS200、3ms、ok=true。
所有输出仅别名/状态/枚举，key_read=false、transactions_sent=0。鉴权文件仅节点进程source，未读私钥、未发交易。

[ESCALATE] 原要求SEQUENCER eth_chainId=4663与该发送专用入口实际能力冲突。已请求本会话裁决：是否允许SEQUENCER用有效JSON-RPC -32601证明HTTPS，并另用节点RPC验证4663；尚未批准，不放宽或伪造三方通过，不交付最终用户命令。

源码包SHA256 112c846ca5d7869340c85292792608958cb361f132800fea5f10c31a60147f85；helper已更新commit/bundle pin、保留PATH修补并在用户签名前先TLS-smoke；旧helper复制归档，原文件均保留。helper bash -n exit0；由于严格smoke尚未全通过，用户入口仍未就绪。

证据：T016-logs/tls-emergency/{parent-tests.log,parent-clippy.log,parent-dry.log,node-build-smoke.log,parent-validation.json,node-exit.json,bundle.json}。

10:16Z本会话裁决已授权SEQUENCER send-only合法RPC验收，并追加SEQ/EIRA eth_sendRawTransaction ["0x"] 方法层检查。root实际零交易预核：SEQ HTTP200/error -32000/typed transaction too short；EIRA HTTP200/error -32602/参数解码类。均非-32601，仍需新版同client集成冒烟exit0；未读取私钥或发送真实交易。

## 10:16Z裁决落实后的最终交付（2026-10-08T10:24:18.191810+00:00）

当前唯一推荐源码 `7e123500096feb42bcf0c676876a9fb10661f7f9`，分支r20/rust-lprobe-ab-tls clean（未push，冻结git archive交付）；取代a10433e6的旧严格SEQ判据。TLS rustls-no-provider+ring与Cargo.lock保留，广播834b5105已审有TLS，不改。旧ESCALATE已由本会话裁决解决。

父级63tests、clippy -D warnings、本地eira-url-key 30笔dry均实际exit0；节点/data新目录release --locked build、完整DRY_PLAN、同client --tls-smoke均exit0；ignored非cfg(test)生产CLI回归显式执行1/1通过exit0。

节点目录 `/data/t016_tls_7e123500096f_20261008T101945Z`；二进制SHA256 `b9a1eb624535f1321c6872e377da24e7ec19a9b82d5c00bb1631b79de28e17ec`，根63%/data61%，P4_WINDOW不存在，nice19/jobs2，CARGO_HOME/target/tmp/source全部/data。

实际三方smoke：SEQUENCER HTTP200、合法RPC eth_chainId -32601（send-only已批准）、空字节方法探测 -32000/typed transaction too short，ok=true，40ms；EIRA HTTP200/chainId4663、空字节-32602/invalid_params，ok=true，7ms；BLOCKRAZOR Bearer POST /health HTTP200，ok=true，16ms，不额外发送。节点8547独立只读chainId4663。原响应core JSON保留在raw_response_redacted，非白名单自由文本及未知字段清除，未反射URL/key/header。

30笔随机交错10/10/10，BLOCKRAZOR≥5s+20ms；gas cap834420、fee cap3e15 wei，worst_case_fee `44721000000000 wei`（4.4721e13 wei / 0.000044721 ETH）；40笔硬上限及其他闸门保持。

冻结源码包SHA256 `843cd9fd6fbbc1a6d5343782d47b503b56fd5fd57db1baac60295c8cf4273134`；eira-url-key配置SHA256 `75e654b483de5026aef61fc6485b1ca5b436f2a32e759a7cdbcf4c3ecb4aa8ae`。helper已pin新commit/bundle、保留PATH、全部构建缓存/data，并在用户签名前强制zero-tx smoke；bash -n exit0。旧源码包/配置/helper/文档复制归档保留，不删除。

用户一行命令（由用户执行；本线未运行livehelper、未读私钥/签名/真实发送）：

```sh
bash '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/node/T016-staging/ab-tool-0744/stage-and-run-user.sh' ubuntu@18.191.158.48 '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/node/T016-staging/ab-tool-0744/config.three-endpoints.30-balanced.eira-url-key.user.json' --live --ack --owner-exclusive
```

最终证据：T016-logs/tls-emergency/parent-validation-method-probe.json、parent-tests-method-probe.log、parent-clippy-method-probe.log、parent-dry-method-probe.log、node-build-smoke-method-probe.log、node-production-regression.log。T026已排后，按既有24h TTL的目标应在10/8 12:00Z后真实首探，当前未重刷/不部署。

## 用户A/B结果最终收尾（2026-10-08T11:00:50.196671+00:00）

用户在10:44–10:46Z执行冻结版本7e123500，原件 `/data/t016-lprobe-ab-7e123500096f-20261008T104209Z-94759/runs/run-20261008T104423Z.jsonl`。已下载至T027-logs/ab-user-run-20261008T104423Z.jsonl（SHA `955ea8dd3d003e97ca8f2588a3a3d416f4d36e64172f2af5ca0a8000a139755e`），30个唯一hash、nonce201–230连续，主脑确认完成后nonce231；没有censored。root另经节点8547逐笔只读复查30张receipt，全部status1、block/index/hash/fee一致。实际费用 `12705378000000 wei` =0.000012705378 ETH，不是利润；本线无真实发送/签名，用户交易由用户执行。

口径：发出=start于reqwest Request.send()调用前的responses.send_start_mono_ns，等于trigger_feed_arrival+send_delay；没有socket写完戳。feed为独立工具直连官方feed的首次hash识别frame时间，端点响应为完成HTTP+JSON读取。下表P50取通常偶数中位数、P90取nearest rank=第9个/n10，与主脑表一致；可复现脚本同时保存linear type7（EIRA105.603/SEQ144.806/BR133.796ms），两种P90不能混用。

| 端点 | 落块 | 端点响应P50/max ms | request开始→feed P50/P90/max ms | 块内idx P50 |
|---|---|---|---|---|
| EIRA | 10/10 qb+1（trigger口径） | 70.973/147.860 | 91.767/104.046/119.614 | 3.0 |
| SEQUENCER | 10/10 qb+1（trigger口径） | 74.655/309.670 | 97.529/124.237/329.928 | 2.5 |
| BLOCKRAZOR | 原trigger QB不可比；10/10 receipt=首次自交易feed块 | 1.105/3.425 | 80.731/132.811/142.662 | 4.5 |

BLOCKRAZOR更正：第一笔trigger→send6.300ms，其余9笔4204.793–4745.830ms（中位按全10笔4336.985ms）；原receipt_qb_delta分布1×1、41×1、42×4、44×1、45×1、47×1、48×1，旧quote在限速等待前生成，所以这不是发送后落块延迟。10笔真实发送间距均≥5秒，最小 `5.021747s`。原件没有“发送时AB当前feed块”或wire-write块号，因此不伪造BR的实际qb+1。三方共同可比较：实际request开始→feed时长、receipt−首次自交易feed块号（30/30=0）、块内位置，原trigger QB只对未跨块等待的EIRA/SEQ20笔有意义。

为给BR一个有标注的旁路口径，取同机T017常驻观察器的“发送时最后已观察主feed sequence”作为共同代理qb，三方分别 EIRA7×+1/3×+2，SEQ7×+1/3×+2，BR6×+1/4×+2；发送→下一旁路feed块首次到达提前量P50 EIRA96.766/SEQ101.273/BR55.817ms。**这是共同观察代理，不能称实际排序器send QB或证明qb+1比例。** 同一receipt块的旁路feed比AB到达P50约5.3–5.6ms、max31.4ms，边界附近足以使代理qb偏1块；不能把此列和原trigger列混用。旁路982行冻结，466feed/467head/48metric/1health、0error，30个receipt block/hash均匹配；明细与切片SHA见T027-logs。

样本边界：n=10/端点，约46秒、随机配对交错、不同nonce/发送相位；不是同hash三路fanout，也不是与第二轮同时受控比较。即使单端点10/10成功，在iid假设下0失败的单侧95%失败率上界仍25.9%；不能据此声称全时段成功或某通道确定更快。EIRA较SEQ median仅低5.761ms、BR较SEQ低16.798ms；不同相位/服务路径与限速约束无法分离。

第三轮建议（只写，不部署）：
- 单端点若以成熟集成优先，保留已验证可发的SEQUENCER并先补真实socket/HTTP观测；本次数据不支持必须替换。EIRA本次尾部max119.614ms低于SEQ329.928ms，可作为对照候选，n10无法保证持续尾部优势。
- 候选可用既有834b5105的fanout-identical，SEQ+EIRA发送同一signed bytes/hash/nonce，独立有界超时、首个合法接受结果；不改签名、nonce、STOP/额度/条件。30笔轮流A/B不是此并发模式的性能验收，生产部署/真实验证另需一级和用户按原闸门放行。
- BR免费1/5s：若全局发送令牌不足，**立即跳过本笔BR**，SEQ/EIRA照发；不在热路径排队等4秒、不推迟整个fanout、不重签、不另增nonce、不补发过时交易。失败尝试也按消耗令牌保守记；上次BR尝试不足5秒或限速状态未知则skip，记录别名/原因；需要同实例全局单调时钟/原子令牌和跨进程账户独占。

重算与证据：T027-logs/analyze_ab_and_r2.py（actual exit0）、ab-and-r2-analysis.json、ab-node-receipt-validation.json（30只读RPC、0发送）、parent-results-acceptance.json、ab-concurrent-feed-window.jsonl。本结果没有确认实盘sender根因；详见REPORT-T027。
