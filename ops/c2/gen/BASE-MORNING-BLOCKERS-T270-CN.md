# Base 晨间技术阻断清单 T270（非运行授权）

本稿不形成可执行的用户原文：当前技术前置未齐。后续只组一份 t2-c112 原文，逐项钉 commit/source SHA、部署manifest/config/命令/输入路径，一级审后本人贴；LIVE始终off，不带任何签发/重连许可。

| 项 | 已有证据 | 尚缺/准确止步点 |
|---|---|---|
| gen/非签名S0版本 | cf73eb9bc3ca6301046842e2e35bad9ff39fb8ae；T260非作者第2轮102/102、20SHA/12raw；T268实paid profile/EIP1898/RTT | 七业务SHA见下；原型全路径影子部署manifest/start_pipeline.sh路径绑定、保护offset/cache/gap及回滚包尚未冻结/真机演练。不得以此文启动生产。 |
| 30市场身份 | T257固定B52654112，30/30单scale公式price精确；T268 B双源header同 | T272两paid已取得49地址B/L运行时hash且全同，T273非作者C三raw已验收。fix3=1ed7b354ae31fdb988cf30090109480c95f5e2ce已一级及非作者范围收口，T281逐市场30历史B manifests已实核，**49 code证据消费项：一级T277已裁A按现scope接受code identity；T279已实收末轮非作者书面及复跑，code identity按A包级条件接受；部署/资格包级双源header+原raw SHA硬闸仍须实际预飞**；代理实现/配置epoch、round freshness、当前B依赖仍须真实证明，缺证市场UNKNOWN不进执行。 |
| sender/S0引用一体版本 | 找到t2实现bc548cf03（三文件源码可hash） | 尚未将t2本人交付最终SHA、独审/指定回归、与cf73合并manifest及新机真实只读全路径凭证合成一个冻结版本；不得将找到commit当最终已审版本。 |
| 实时输入 | 新机observer按既有裁定停；U26D曾严重陈旧；原3块/6秒/30秒闸仍严 | 没有当前合格sealed head/observer→trigger→S0的真实输入闭环；本次只有历史B数据与传输测试，不证明实时资格。影子即使获准运行，也须把UNKNOWN记因，不以零候选推市场无机会。 |
| continuous | T249旧六次尝试/h上限退出；bc548新增closed_state身份适配 | bc548:121为内存deque，:128重连官方WS，:129每次成功握手重置退避，:161实际sign_event，:181-186只捕HTTP4xx/一般except；未见逐连接审计或跨重启永久CF/4xx禁用。历史六次原因不可恢复。**晨间建议continuous保持停，不读key/不签名/不重连feed**；要恢复须t2窄修并审新SHA及明确连接授权。 |

晨间一份原文未来必须分清：只准部署新S0报价/监测进程和无签名影子；原LIVE_STOP/钱包/资金阈值不动，sender不启动；continuous默认不重启。新S0部署只在精确旧PID/旧源SHA/新SHA/配置与保护文件核对全PASS时执行，失败不盲起/不自动换源。若需要任何影子签名/读取key/新feed连接，另在同一原文里明确列范围，不能用broadcast=false代替许可。

当前结论：有条件准备部署包的工程证据，但还没有可供本人批准直接执行的完整就绪包。七文件独审已过，不再派第三轮重复审；缺口以补真实输入/身份和部署接线证据解决。

## 固定源码SHA（完整64位）

- `cf73eb9bc3ca6301046842e2e35bad9ff39fb8ae` `ops/c2/gen/scheme_a_t234/gen_c112_base_shadow.py` SHA256 `d6bd5c4c52160e3f6f499675d7ecb9e684443e697f0671c96543a701beb0bab8`
- `cf73eb9bc3ca6301046842e2e35bad9ff39fb8ae` `tools/base_liq/research/scheme_a_registry.py` SHA256 `fc6c3415ec837ebff3cb5f426ddc456c9a7f4c3ffbfb3af79d51926ca2c7ddb4`
- `cf73eb9bc3ca6301046842e2e35bad9ff39fb8ae` `tools/base_liq/research/scheme_a_candidates.py` SHA256 `27eb425a110aa637de61730e6918f6a576a8f0787812f33ca99cdf033b08b028`
- `cf73eb9bc3ca6301046842e2e35bad9ff39fb8ae` `tools/base_liq/research/scheme_a_head_source.py` SHA256 `035da36a4daa6403827ea326e080a9dc9f4fd8cbbdd5b1cc72df878939e6981b`
- `cf73eb9bc3ca6301046842e2e35bad9ff39fb8ae` `tools/base_liq/research/s0_candidate_loop.py` SHA256 `6b476b04fc3d287f7f908a451dd3f4d5d6d2c75d805c3dc69c72d0db5afab7bf`
- `cf73eb9bc3ca6301046842e2e35bad9ff39fb8ae` `tools/base_liq/research/position_pricer_b.py` SHA256 `f45ef97547d56e9d4038a2b7d68da3c483a8bd77c5fca98b2c18c29f2cf1546f`
- `cf73eb9bc3ca6301046842e2e35bad9ff39fb8ae` `tools/base_liq/research/schema_validation.py` SHA256 `eba6195e7747c45f1962d7669cb87d9f7990f30c091c48edb9c278f1c0c3feca`
- `bc548cf03` `tools/base_liq/research/s0_continuous.py` SHA256 `1a3c2d7e9063d9fdb5fb2ca5049a9aa5afd3d0f080e8a1916ea72b6ee725cd3b`（t2候选来源，未当作最终冻结）
- `bc548cf03` `tools/base_liq/sender/observer_fresh_gate.py` SHA256 `32aa1a785916fb32fb1fd08cf4d54d8a1e8c8e6eb17348408c5850a1a0379839`（t2候选来源，未当作最终冻结）
- `bc548cf03` `tools/base_liq/sender/sender.py` SHA256 `aced7f97e704b85ec943da202fc462b20e9c616340f51234ad36b4aac0dc8521`（t2候选来源，未当作最终冻结）

独立agy2 high72072仍在做离线源抽核；其结果另追加，不用未交报告充当前述事实。

## T272更新（2026-10-15T23:31Z，原历史缺口口径由本节更新）

- codehash原证已通过仅付费两次EXTCODEHASH获取：B52654112/L52658792共49地址hash全部相同，40CU/$0.000012，免费0。此事实替代“尚未取得任何codehash”；不替代代理配置/epoch/round/全路径缺证。
- 新消费阻断：冻结registry loader只认eth_getCode原件，对三参state override/52word批量返回没有入口。须窄适配真实batch证明，禁止把eth_call响应重标getCode或假造bytecode；范围见T274。
- publicnode共享ban至2100仍原样，一级明确这是生产guard状态；archive误归类事实纳入晨间给用户本人决定，二级不改不删。S0 23:25Z仍processing为一级只读事实，不将旧stderr当新增封IP证据。
- 原晨间三级盘点72072于600.89s被自有controller按期中止，仅worker.log 19字节error: interrupted，无REVIEW/SAMPLES/READINESS。此次独审不成立，root已有源码SHA/行证据保留；不把缺交付当业务修复失败，不为凑数重派。

T273更新：非作者81083已交书面/独立脚本/三原raw切片；root新唯一路径机械open(x)复跑43正向判据通过，3样本及49两点hash事实C验收ACCEPT。只收敛codehash数字抽核缺口，fix3 adapter/t2版本/代理配置epoch/round/实时输入/新机全路径等前置不自动放行；见REPORT-T273。

T276更新：一级已交fix3=1ed7b354ae31fdb988cf30090109480c95f5e2ce；仅registry+指定测试，T272原件接入112回归一级已抽核。非作者agy2 high87727已实际启动/20min硬截止/双wake；当前待独审，不把一级抽核或原C数字验收充当B审。已知两hash word互换B自身不可辨、L仅诊断的限制保留。

T277更新：112回归/3样本新helper/14拒例实过，首轮HTTP500无终稿；原REJECT夹具越界与error消息误判已根核纠正。时间戳同改合成例可过但未证IRM影响；五行裁题待一级。源码不变，末轮high95690补书面，49code消费暂待审。

T278更新：一级已裁A，不扩业务码、不称validator自带独立header信任锚。包级强制比对B number/hash/timestamp双源原件+T272四req/resp SHA；离线封存组件原包过/5篡改拒。组件还未生产接线，整包预飞/LIVE不放行，见REPORT-T278。

T279收口：fix3=1ed7b354a非作者末轮书面/真实3样本/14拒实证已核并按一级裁A接受。49code identity消费项收敛，不能转成运行资格；独立header的包级强制预飞、固定B逐市场registry装配与其他实时前置继续。

T281：30批准市场历史B RAW_LOCAL manifest经全部原raw/hash映射及冻结helper重跑30/30 VERIFIED，根抽3市场实链；此历史点材料项已收敛，转下一“跨路径可移植证据/源码暂存包”。当前freshness/代理配置稳定与round/实时输入/t2整合/真机全路径/生产运行原文仍不自动通过。

T283：T282原材料两包20源/287原证SHA与历史30/30接受；其CHECK漏T272原raw硬钉且包外canary误放，不能作为可移植预飞闸。T284同任务第2质量轮仅修pack/check工具，0RPC/业务不改，整体暂存组件仍待过闸。

T285：T284已修T272原件SHA与包外读取，root两包7imports/30历史/20源287证均实过；残余os.open写flags误归读，严格工具资格未通过。按v3升T286 luna xhigh首轮≤10行工具修复，业务与原实时前置不变，仍未新机预飞/运行。

T287：T286最终portable组件已根验收，checker2d926809…/两stage20源287原证/7imports/30历史registry通过、两pins篡改拒/实际hook13项通过。只收敛本地组件缺口。T288补代理epoch-round证据矩阵/请求草案，T289审t2bc548+整合SHA及不可执行manifest草案；当前源与新机fullpath不自动PASS，生产仍停旧态。

T290（01:56Z实核）：新机HB age42041.5s/cursor52642151/gaps9；U26D599177活/cursor写入新但HB age7590.9s、cursor52658007距自报head1421。均不满足30s/3块；真实链头UNKNOWN_NO_RPC。实时源仍BLOCKED，不能将历史data_fresh=true/包验证PASS当LIVE资格；不重启不换源。

T292：T289部分保留23局部测试/23源清单；首轮书面角色/未来时间戳与“schema值不同”概括已拒。T293末轮非作者补真实gen→S0→sender合同trace及实际audit driver，当前不可按别名映射直接写钱码或部署，正式发布/实时输入/全路径仍闭。T288只计划未落五产物，T291同任务第二质量轮已派，缺证仍UNKNOWN。

T294：T291矩阵268/268字段核同，独立计30市场/25oracle/12proxy/12aggregator/59非零feed出现；四抽样2条伪错数字拒。两轮agy未全过，T295按v3升luna xhigh作者材料首轮修正确raw样本与补证上界；不第三轮B独审。原请求草案不可执行，当前epoch/round/新鲜源仍UNKNOWN，不因此开LIVE或抓RPC。

T296：t2两轮B独审按实际部分收口，不第三派。23局部tests保留，root固定模块来源后真实finalize→template→candidate到严格consumer被schema/block/source三层拒；完整合同不兼容尚未修。六静态差异不是六个全量实跑，trace synthetic局部非完整预飞。A gen真证据bridge范围待一级裁，不碰t2/生产/资金。

T297/298：T295四corrected raw样本与24call/480CU/$0.000144本地模型预算提案已根验，未获窗口执行许可、双源L头仍UNKNOWN。T294误称嵌入原JSON字节也错已撤回，实际只两decoded数值错。一级T296已裁A由原sonnet fix4接完整真实证据桥，gen三业务三测试，c2不重复派；T298独立只读补生产启动脚本/保护路径manifest，未启动任何新生产进程。

T299 fix4：一级已抽核0e2fcae2ca8e8950ae45a667fb2a683fa812492d/120-0-0/5文件+574，bridge已有合成链真实consumer完整接受+20/30负例；非作者首B审待实核。新版仍不是可运行钱码：①SCALE_FACTOR单常量填多槽语义待t2属主确认；②多非零feed无完整round证据暂UNKNOWN，不外推30全准入；③真实unsigned_tx provider未实现，属t2钱码须用户在t2-c112本人授权，没provider必须UNKNOWN。t2两消费者SHA仍1a3c2d7e/32aa1a78，不改sender/continuous；生产启停/真钱不在本次独审范围。

T300：T298只读元数据12路径及已知PID实核，生产watchlist仍cbec/candidate仍627；启动script及offset路径可作为部署前重核基线。原manifest假1ed完整SHA/旧fix4未交状态/自造>=63/120秒阈值不采，root更正清单只草案。配置/cwd/保护语义仍UNKNOWN；新0e2 gen portable组件也尚未重封，旧T287只1ed。T299 fix4独审实际15458在途，三项t2残余不自动消失。

T301：fix4=0e2fcae2ca8e8950ae45a667fb2a683fa812492d新B首审离线收口：固定120/120、root选五5/5、20UNKNOWN/30真实consumer拒、3历史raw已核。只synthetic传输实函数链，非真实新机全路径。三残余及当前freshness/epoch、unsigned provider继续阻断；多非零feed不统称代码必拒，同聚合器多槽未获准入证明；source_audit复制alias不等物理dispatch独立证据。旧1ed portable包须重封到0e2，不重开业务第三审。

T303：0e2 fix4两可移植历史组件已收口，各346库存/20源287原证/7本包导入/30历史通过，checker5f6a09b5仅metadata变更、AST同行为。两seal及固定命令在rootT303新原件；旧包DEPLOY-DRAFT/READINESS文案不用于生产。隔离pins篡改只使pins失败/registry30仍过，0RPC。新机当前完整全路径、freshness/epoch、scale多槽/多feed证据/unsigned provider仍阻断。

T305：T304超时只脚本，root机械运行后原件事实收：30市场12proxy/12aggregator/59非零槽；distinct聚合器1/2/3=11/9/10，19市场缺其它round、29为跨市场缺证出现非唯一RPC。三scale原raw10^16/10^24/10^6，t2源码对六槽scale仅正整数/一致性，不参与乘除；待属主确认重复全局标记语义。当前30/30仍UNKNOWN，11结构可表达不等可发送；无来源冷成本公式不采。0RPC，下一unsigned provider用户写码scope草案，不动生产。

T307一级T305裁定：scale语义项已接受并收敛，不再列未决；映射表SCHEME-A-FIELD-MAPPING-CN.md明确官方单常量重复绑定/禁独立乘数，未来t2运算前须改约定。19多feed UNKNOWN/11单feed补当前全证再判，30当前资格未过。unsigned provider草案T306交一级审后并入晨间用户在t2-c112本人原文；不代批不执行，其余运行前置保留。

T308晨间草稿已由c2-gen统一起草交一级逐SHA审，路径base-morning-merged-t308-20261016/USER-PASTE.txt。provider/CLI及当前资格尚未齐，显式硬前置；只申请窄写码+自闸后隔离record-only，不开LIVE/不重启旧S0/continuous/observer。新24RPC/30min小窗为待审申请，不沿用旧消费窗口/不reset账；没有当前全路径trace不启动。所有技术阻断未被文稿消除。

T309：T308原文06355eef…一级03:35Z终审可交用户/确认gen接线，原文保持字节。尚无本人在t2-c112贴出依据，不执行其任何部分。晨报必须提示observer/continuous已停，实时源不新鲜即BLOCKED，影子大概率无法启动；恢复付费observer由用户另定。24新小窗仍先trace/一级审上界，不因草稿终审自动发RPC。

T310/T311：用户04:35两原文已贴且明确paid observer可重启恢复；一级04:36已落INBOX。gen<=35行接线非签名high12672在途，provider由t2自身写。observer候选0e2新closure/现账/配置argv/成本由high15957只读取证，起跑前ESCALATE一级核；目前仍未启动。真实source暂缺不是永久停线理由；不能绕原publicnode ban/重启continuous/S0或拿旧controller批准。

T326/T328/T329/T330：observer付费首启2.51s在GraphQL共享限速读时DIVERGED停，旧guard/journal不改，cursor52669902/gaps10留证；20CU/$0.000006。一级已准gen读取复用冻结严格canonical validator≤4行，T330 high89657在途，后独审/target0RPC/一级新包。helper998子集46测试与单fixture字节golden接受，真实CLI单参与provider前态fingerprint/quote-position绑定及reader来源仍未闭，不称整包可运行。

T331/T332：GraphQL033候选短返回静默/启动吞错/坏pause重置/跨实例模拟120>60h反例成立，6原绿不能放行。T332 tier2 luna xhigh修两原文件离线，独立于T330读取修复，不阻塞其单独新包；观察器仍停。
