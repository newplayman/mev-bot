# PROBE-LITE v4：一级2026-10-13T16:49Z，23:30Z前ESCALATE
交t2-liq父窗口协调codex gpt-6-luna high，发送/签名资金代码例外。本单仅实现真实可用的future发送接口+mock单测+新机只读dry-run，绝不签名/发送/启动feed或控制器/碰节点或生产锁/移除STOP/读取secret正文。不是开批指令。原位保留所有文件和偏差记录。父窗口可SSH新机做只读验收，三级沙箱SSH失败不重复绕行。
读取当前独立WT wt-liq-probe-lite-final-20261014 的 v3源码与 tests，修当前永久无signer/transport、第一笔费用结算恒UNKNOWN、EIRA只能统计的问题。所有旧库存200/单笔100/收盘换币声明作废；代码仍独立≤150物理行，不藏旧controller框架到helper；offline analysis/tests/report不计行数。如严谨实现无法满足行数，交具体diff/真实缺口ESCALATE，不能只作拒发框架称可发送。
真实signer采用现有依赖或eth_account，运行时仅在LIVE、所有新旧STOP、预算/nonce/NTP/单wallet flock闸后读取探针key路径，编码者不打开key。所有加载签名/广播函数可mock，dry-run不得import/触发真实signer。签名交易chain4663、type2、from/to唯一probe EOA0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A，value0/data0x，动态official estimateGas ceil×1.3≤60000；maxFee≤50000000wei/priority≤1000000wei，不裁失败估算。签名from必须核EOA。
三route显式单选，从现有C020 fund-static-config.json读取URL/auth类型/文件引用，rh_official none、eira_az3 header_file、BR bearer_file；只在LIVE闸后运行时加载鉴权（dry-run不读credential），API重用r011提交协议可看源码但不import重框架。验证预期host与RPC method/params，不默认回退，不改现有凭据/路由/校验。如EIRA特殊提交RPC结构不明从C020源码证据取，不伪造测试。
请求UA明确probe-lite/1.0；每submit恰一次，error/HTTP非2xx/JSONRPC错误/timeout/receiptUNKNOWN立即停，不重试/换路/跳nonce；receipt只读有限轮询，不调用私有route读链。新机dry-run估算官方1次（若v3已经一次成功、候选v4只改mock发送可引用v3estimate但新源码只读路径有变则另一次明确新轮；不重复probe刷IP）。记录RPC方法计数、SHA、NTP、key/sign/broadcastfalse。
费用依一级16:49Z实证：gasUsed已包含gasUsedForL1；总feeWei=gasUsed×effectiveGasPrice，绝不再加l1Fee。首笔StageA用EOA余额前后差=feeWei（同期间无其他入出、共用wallet锁与journal证据）；差不等/字段缺/外部转移/UNKNOWN停并保留预算，不把故障当完成。附官方依据 https://docs.arbitrum.io/how-arbitrum-works/inside-arbitrum-nitro 和一级实证引用，不假称真实收据已在本任务发生。
CLI --stage A：恰1笔rh_official，成功receipt/status、fee余额差与nonce对账后持久标A_PASS；--stage B --route r --count20 --interval30：必须同信封A_PASS，三路顺序显式、无自动连路。统一state跨重启/码/route记录已付+UNKNOWN worst保留、计数≤100/固定72h；本信封总gas≤1USD，全部探针共享日≤1USD及10/16前累计≤3USD，既有支出作为只读carry不可reset。未知价格/预算/账本覆盖/未决nonce拒。probe预算不能混V2日3/48h6。
LIVE默认false、STOP默认active，不能本单将文件改成允许真实发送；future实际运行仅用户本人贴信封后在t2-liq执行。每笔签发前再核STOP，锁必须旧probe-wallet.lock互斥C006，只有已授权发送路径取锁，本dry-run仅只读。
持久append-only每笔sendUTCns+mono即实际HTTP调用前（sign完成后，不把签名前时间当send）、route/hash/nonce及原响应脱敏、receipt block/index/gasUsed/gasUsedForL1/effectiveGasPrice/fee/Stage与收尾核验；不输出raw签名/key/header/bearer。错误后pending保留，重启fail-closed；完整chainId/type/noncehash。
offline script：读取既有长录制，不开feed/不解密secret，以真实txhash取首次recv ns/seq/frame及receipt block/index；同录制因果trigger→opponent arb pair按2/3/4腿，与各route send→feed p50/p90及我方实际feed→decision→send相加输出msgap表。缺因果/同钟/boot域/缺口UNKNOWN，不用任意邻近tx做代理真实反应，跨hostmono不可相减。支持输入fixture与已有record格式decode取hash；未发送数值UNKNOWN不阻塞工具本身测试。
mock测试：真实adapter可注入不签名；三route配置引用/鉴权NONE/header/bearer分别正负例、不串路；A收据余额差一致/不一致/转移未知、B无A拒、三route顺序、gas/72h/100跨重启/UNKNOWN留账、STOP中途、状态字段缺/None、dry-run sign/key/auth/readRaw次数0、无secret/raw签名日志。原13tests语义修正为费用已知，不能删测试。输出实际原始日志。
交ops/t2/liq/REPORT-PROBE-LITE-V4.md≤40行、源完整SHA/wc/test命令exit/新机只读原输出/未决安全缺口。主树C020-FINAL-USER-AUTH-TEMPLATE.md末节探针授权草案由c2写，请提供字段与v4SHA记录，不去覆盖旧v5历史/自己贴用户。两份最终授权一级审后给用户，真实发送留后续。

## 一级2026-10-13T17:23Z裁定（优先于共享carry/trace依赖）
probe信封自有账本总gas≤1USD即可，删除共享carry/共享账本原子更新的激活依赖；历史累计约0.064USD，余2.94USD>本信封1USD，因此本信封内不会越10/10累计3USD。仍跨重启/route/改码同一append状态不reset，UTC日≤1也由总≤1自然覆盖，不恢复旧共享重型链路。
StageA严格：balance_before_wei-balance_after_wei == receipt.gasUsed*receipt.effectiveGasPrice，同时latest/pending nonce after == before+1；缺值/不相等/外部转移或未决=>UNKNOWN并停，不依赖debug_traceBlock/trace_block。不要把receipt status1直接等价A_PASS，必须等式与nonce都成立。
修完由可SSH的t2父窗口再执行新机只读dry-run一次，新的candidate SHA/UA/estimate方法计数、NTP与key/sign/broadcastfalse存原始输出。三级不SSH新机、不加载实际key/auth secret、不签发；随后c2复核定稿信封原文三route并ESCALATE，越快越好。

## 一级17:28Z终审必修（其余已通读认可）
提交后receipt改有界只读poll：300ms一次，总monotonic deadline15s，RPC timeout必须受remaining约束；仅receipt读取可重复，submit仍恰一次，不切route。先null后有成功收据PASS、始终null到deadline UNKNOWN/pending保留两测试必加。完成父窗口新机只读dry-run一次新SHA→c2定稿信封ESCALATE，不真实签发。本轮其它已审条款不范围漂移。
