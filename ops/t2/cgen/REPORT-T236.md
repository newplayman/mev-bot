[BLOCKED] T236：dRPC提供商实时余额/月账不可核；本地当月账已只读对平（0付费）

2026-10-15T18:01:57.816900+00:00。执行一级17:53只读核一次要求，未生成/修改任何token、未读取任何key文件、未发付费或链RPC、未改生产。官方统计接口为 https://drpc.org/api/metrics/json?range=month，须专用Statistics API Bearer token（不是RPC URL的key），来源[官方Web/Statistics API](https://drpc.org/docs/web-api/overview)。官方range=month是否UTC当月/滚动月仍需按账户响应与账期核，不能自行当UTC月账。

当前会话没有可调用的用户登录浏览器工具；Mac仅检查已知凭据目录/DRPC环境变量名，没有stats凭据；新机只读metadata仅见既有drpc_base_free_url(0600)，没有stats/metrics/billing专用env引用。没有读取该RPC key尝试冒充Statistics token，也没有发可预期401的无凭据探测/创建新token或登录钱包。

因此**提供商真实余额=UNKNOWN、提供商真实当月CU/$=UNKNOWN**，未宣称已查到或用$10预存倒推实余；缺已登录账页/专用统计凭据会使此子项无法完成，已报一级，可由拥有该账页能力的一侧只读核，不需要让用户再批准本线写码。

能证的最新本地读数：2026-10-15T17:59:27.182461+00:00，生产付费账seq1109/rows1109，SHA 1ba808fc44b10f1074ecded61c03d026e214e837a8752b214d6b6433bd012852，末attempt 2026-10-15T14:15:32.507632Z。2026-10本地drpc_paid attempts=595，11900 CU，按现模型$ 0.0035700；当日4580CU。不是提供商发票/账户总开销，不能替代真实余额与月账；与T217旧锚一致，原账没写没reset。

原证 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/drpc-account-readonly-t236-pe7zm4fx：SSH-READONLY.json/LOCAL-CREDENTIAL-METADATA.json。字段只保只读目录metadata和账本摘要，无secret值。月预算不阻gen6057/t2并行实施；真实余额不明不得据旧估算跳过<$2停/运行前查账，近底线直接报一级，付费试跑本来未授权。
