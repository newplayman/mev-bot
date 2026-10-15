[ESCALATE] T269 已批49 getCode分块窗口首请求403，0/49；按硬线结束

- 一级本轮明确批准每块≤实时余量−5、累计≤49且总free≤60，其余护栏保留。2026-10-15T23:17:48Z真机启动余量24，块上限19；host_rpc_guard原子reserve传max_cap2395，仅对本工具更严，未改共享2400/h配置。
- 唯一实际请求publicnode eth_getCode(0x05c84a58fe042275b37db038baacd15f410c7bb0,B52654112)，显式Mozilla/5.0，HTTP403/JSON-RPC -32602，原文明确Archive requests require a personal token。
- rawSHA9a9c4cad7278f824736e3f2579d619b818ecf0c17cab024fb739e1cb63fe82e8，152B；CALLS/PHYSICAL/RESERVATIONS/DISABLED与SUMMARY一致。驱动永久ban base-rpc.publicnode.com并终止，不再请求/不切端点/不转paid。
- 本窗1free/0paid，49 codehash完成0；含T268累计4free/3paid，免费总帽60未用尽不构成可重跑授权。账SHA cd9e7c90…与S0六保护文件前后全同，未启停生产/签发/读key/WS。
- SSH父进程exit0仅表示证据finally保存；业务停因ForbiddenTrip，不标PASS。完成通知缺status证据字段已发现，root直接验收无漏接；新ARTIFACT-READY.json留证。
- 结论：49项仍UNKNOWN。原EIP1898和RTT成功证据不受本403倒推否定；不能由此推定其他方法/端点可用。后续替代来源或新端点窗口需一级裁，不自行绕过永久停。
- 原件 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t269-getcode-chunks-510qq7g5；manifest/COLLECT/seal与所有原始输出只追加保留。
- fix2非作者结论已T260 ACCEPT(离线范围)：79849第2轮102/102/0网络，20SHA+3旧市场12raw；T268追加真实paid profile/EIP1898/RTT三样本。无需重复派第3轮。
