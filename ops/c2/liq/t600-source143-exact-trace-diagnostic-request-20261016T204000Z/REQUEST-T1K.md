[ESCALATE] T600 → T1K：source143精确无override callTracer诊断请求（只准备，0新RPC）

endpoint唯一 `http://192.168.3.111:8547/`（家庭归档）；不使用Ohio/官方feed/新代理服务。27条精确JSON正文已落requests/，完整逐SHA索引REQUEST-INDEX.json；本诊断上限32逻辑、≤5rps，承接T578 carry逻辑6282/raw5659/3571161bytes，计划到6309、即使32全用也只到6314，仍≤25000。余5读只保留预算余量，不隐含新实现地址请求/重试/回退授权。健康读与失败都计入32，不批量隐入更多逻辑请求。若其它同carry任务前进，执行前须核最新carry，不能用旧6282回写覆盖。

主请求 `requests/26-source143-original-final-callTracer.json` SHA `f3ea217a989fd68f44e845c8381a01d88cc98a4c3adcf5aaa0289dd3dfb29434`，2740bytes；id6308，method debug_traceCall，params严格为[原tx,0x5608302,callTracer配置]，第三项只tracer=callTracer/timeout=5s/tracerConfig.onlyTopCall=false,withLog=false，没有第四项、stateOverride、blockOverride、txIndex。

原owner `0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a` → 原EXEC `0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe`，value0，原data1220bytes SHA `670c96f49982736b74797aa36bb71f7f9a1781713a9b9c7f0b146a66d2b94fb9`；N90211074/hash `0x1e72fa084f8b131116dff7cdaf05f7cc539f90d4a1c74bf1590c6f3bec99e895`；minProfit36598387595494、deadline1792167181、maxBlock90211082逐字不改。仅历史tagN，绝不用latest替换执行状态，也不把原minProfit改1或用CD0。原ABI解码与精确三腿路线在DECODED-ORIGINAL-PLAN.json。

其余26请求：chain/head/sync健康3；N header前后2；EXEC code1；三token+三pool code6；六地址EIP1967 implementation/beacon槽12；两个已知历史impl code2。合计27含trace。每个正文都有独立SHA；后续读取若实际impl与历史不符，不把旧impl当当前。没有未知动态beacon/implementation请求自动支出，必要时留缺口报一级，不借32余量扩展。METHOD-WHITELIST.json钉方法/endpoint与禁区。

原件与绑定：SOURCE-DEPLOYMENT-BINDING.json，源1244a476/runtimeadc63869/initcode789a9f87同冻结manifest4c2b5755；已收的原NgetCode响应c9516511解码逐字等于runtime，原N headerfa642ab7 hash/number同source143。deployment-evidence仅作已审描述，链上代码依据原N raw；没有本次重编译源码映射证明，不能夸称重新完成编译复现。

future原件目录 `/data2/liq-t600-source143-trace-20261016T204000Z`（当前未创建）：raw/requests、raw/responses与accounting/carry-append.jsonl，新唯一名/O_EXCL；原始HTTP状态、正文、id、SHA、时间与全部carry逐项留存，partial/timeout/error也记数；原27个请求按index顺序≤5rps、无重试无重采，输出单响应≤16MiB、总字节承接旧上限256MiB。所有生产锁账/STOP/key/签发/服务启停均不触及。

离线验参已实际rc0：27正文SHA/id/白名单/原tx逐字段/原N/完整finalSHA与ABI minProfit核同；10个篡改反例均拒（override、N−1/latest、错owner/target/value/data、隐藏子调用、send方法）。原stdout/rc见offline-checks/，脚本只读本地JSON、0网络。此PASS只表示请求体/预算准备正确，不是trace请求成功或税闸放行。

OBSERVABILITY.md列出源码中现成balanceOf STATICCALL可观察位置：每腿tokenOut前后、回调付款前、若池实现读取则池收到输入前后；区分返回余额与名义日志；缺双边或语义不明记UNKNOWN。不能一概说trace只含名义日志，也不能反向仅凭若干返回数就宣布零税。

停点：等T1K审精确请求与白名单后另行批准执行；本轮不执行任何新RPC、不改消费接口、不放宽税/300ms、不改冻结pins。不将历史诊断冒实时生产资格。
