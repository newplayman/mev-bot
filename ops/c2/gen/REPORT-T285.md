[ESCALATE] T285 验收T284：材料与原缺陷修复接受，低层写标志漏判仍拒；按v3升档

- worker29188实615.72s退出/产物齐。root双stage346清单、20源git字节和287原证逐一核同，7imports/30registry均实过。包内实际CHECK a507fdd56fe0…；顶层02643…仅多日志，不能与控制SHA混用。
- 原缺陷已真实修复：新完整变体重绑manifest/重算inventory后，pinned raw篡改与proof raw篡改均inventory过但pins拒；前者registry仍30VERIFIED，排除fixture失败冒作拒例。包外canary/旧WT/socket/process/delete真实hook全拒。
- 残余真实反例：捕获实际checker注册的sandbox_audit_hook，调用open(path=src,mode=None,flags=O_WRONLY|O_TRUNC)被放行；根只模拟审计参数，没有实际打开/写文件。普通mode=w正确拒，说明低层flags漏判。当前不能称严格禁止越界写/完整工具PASS。
- worker自写counter g用测试替身hook，a/b旧fixture未重绑路径且清单仍错；该PASS判词拒。多处反例脚本open(w)/wb也不能按禁覆盖验收，旧版本全保留。原工具无删除核心调用，不声称真生产副作用。
- root原件 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t285-root-accept-ihj7952n (RESULT/RUNNER/四次stdout)。0RPC/paid/key/生产，源码未改。
- 两轮agy同工具质量未全过，按用户v3转档2/model gpt-6-luna/effort xhigh/第1次T286。仅≤10行实际hook写标志/强制exclusive，派生包重封/原业务0改；OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t286-portable-tier2-attempt1-_r7i1dut，实际PID随后记录，不开第三agy。
