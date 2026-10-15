[ESCALATE] T215 — UA候选已交；真机演练在2400/h共享闸前置停，实际HTTP0/0CU/$0，未出新包

- 接一级13:28Z，实际续派原luna high /root/observer_paid_10usd_code_prep（部署代码例外/本线单槽/6min）已完成；非新codex会话。候选HEAD d9ec36390e4cf157bf7cf321528f2437b4126872，controller SHA 0953b7b733b96eea46cb4145343519dbd4d267a2b43f1025747723dee62c9479，RUN_ID observer-explicit-ua-20261015T1328Z-r1。
- 按所有HTTP统一Mozilla/5.0：controller公共head、observer HTTPConnection公共RPC、GraphQL、keyed/paid transport共4创建点。除这4个UA与run_id外，仅同步必要SOURCE_SHA/FROZEN/候选HEAD元数据。ROOT完整字节替换比对通过；2模块只改UA，另3模块逐字节不变，不伪称5模块仍旧冻结SHA。source新增gen=1bee0c55…/transport=9c25d4f9…，详MANIFEST与diff。
- 作者离线头捕获5/5/exit0（最终test_explicit_ua-r3.stdout.txt；前两次fixture错误原证保留），validate_bundle/py_compile通过。root新增真实head guard离线4/4（拒付费/缺UA/第4次、记录3个假响应）均0实际RPC；不冒称线上成功。
- 新演练保留真实_public_head与真实共享host_rpc_guard；只准固定publicnode eth_blockNumber显式UA/≤3、拒重定向，记录HTTP200/body/合理块号；付费与observer/monitor子进程仍stub，所有可变业务路径隔离，生产cursor/gap/ledger与S0前后取证。共享闸必要计数文件为明确例外，不用fake暂停/限速器。
- **13:36:04Z唯一真机演练：preflight0、validate5文件/stage0后，public_head_GateTrip→整体exit2。** 记录head intent1，但网络guard public_http_attempts=0/blocked_network_attempts=0，尚未物理HTTP、无付费/无stub子进程；真实200+合理块号门槛未满足，未自称PASS。
- 13:37:31Z只读共享小时账：rolling_1h=2400/2400、最后请求13:33:41Z、最早12:41:06.761707Z；首条自然过期13:41:06.761707Z。该状态解释reserve_hourly_request拒发；不是新403/不是UA线上反例。controller包装只保留GateTrip类型，原内部msg不可得，未靠额外HTTP重现。未抬2400/h、不改S0或绕过guard。
- ROOT后核：生产cursor/gap/ledger完整SHA及S0 3696337/908277存活/命令hash前后同；真实账seq880→880，新增0CU/$0；popen0、gap/cursor未改、真实observer未启动。root结果/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-realhead-rehearsal-prep-xbd2ycuo/ROOT-RESULT-T215.json；原始HTTP意图/失败/前后snapshot在remote-raw/。
- 全原证DATA/observer-realhead-rehearsal-prep-xbd2ycuo；作者代码/新独立WT/5test原件DATA/observer-explicit-ua-code-bioar40q。真实服务器新staging /home/ubuntu/base/c112/staging/observer-realhead-ua-20261015T1336Z-xbd2ycuo 全留，不删/覆盖旧目录。
- 严守“演练再失败报一级，不自动循环”：未重跑、未新发RPC、未派后置独审或出重批包。建议一级明确准同SHA在自然释放后新隔离目录仅重做一次（public≤3剩余、guard不变），过真实head门再一次非作者high；5行裁决问题T215-RULINGS-NEEDED.md。当前三级0，不占RH；真实observer仍停，付费试跑仍须用户新批。

DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
