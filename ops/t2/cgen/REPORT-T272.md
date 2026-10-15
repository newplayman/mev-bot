[DONE] T272 一级批准paid-only两次EXTCODEHASH实跑完成，0免费；只证明两点runtime身份

- 依据：本会话一级T271裁决，原free51取消；2 paid/≤40CU。只新隔离stage工具与冻结router，无部署/生产启停/钱包/签发/WS；共享publicnode永久ban完全未动（含保护SHA）。
- 先用离线固定opcode解释器检查1295字节meta3批量布局：49地址顺序/偏移全部核，输出52words/1664B；合成hash只做布局测试，非链原证。运行时仅NUMBER/TIMESTAMP/CHAINID/EXTCODEHASH及PUSH/MSTORE/RETURN，无SSTORE/CALL/CREATE/SELFDESTRUCT。
- 2026-10-15T23:28:50Z–23:28:51Z实际2eth_call/HTTP200/UA Mozilla/5.0/no redirects；第一次B52654112用已核blockHash0x981d80034d78000d03cdc6ed6a899074d05398b780e12465b76c3e4744c6f527与requireCanonical true，第二次latest在同一次输出中取L52658792/时间1792106931/chain8453。B时间1792097571与T268原header一致。
- dRPC本次已实证state override+EIP1898组合支持。虚拟地址只注入本次模拟代码，不部署链上；每返回1664字节。两物理RTT0.149684/0.039682s。
- 49个codehash全部B=L，0差异/0零hash。rawB SHA37f6fa54c38bbece1c3d8ae55628d1b88b67f8ba222e74dda19366034cd2d8b9；rawL SHA362cf55958245bebe4996247353fdd308020ff8741c389ff2daeaa561f889a4b。完整请求params/override代码、响应原文、物理审计、解码均在runtime，不把结果改成eth_getCode。
- 原账seq1387→1389，两新增drpc_paid/eth_call各20CU，40CU/$0.000012；本地累计$0.005250，日10180CU/$0.003054。账后SHA201aa18a0f1ee77f0e025df391872ec442b074d91fdd706ccc10d3b865a2f9aa；原账前缀独立SSH重核留ROOT-LEDGER-AFTER.json。7保护SHA（S0六项+ban）前后相同。
- 边界：L blockHash未读=UNKNOWN（免费0，未额外eth_blockNumber/header）；只证明B、L两点运行时代码相同，代理implementation/配置完整epoch及整个期间未变仍UNKNOWN；不作LIVE完整准入PASS。
- 新发现的消费接口阻断：cf73 scheme_a_registry.py:135/143/170只接受两参、单word普通eth_call，:242仅以eth_getCode raw生成code identity。本次三参批量hash原件不能直接塞入现有manifest，不能伪造method=eth_getCode。窄适配范围另交T274，不擅改业务码。
- 非作者C抽核三地址/独立解码已派T273 agy2 high81083，当前在途，不冒充已审。root原始重算49对比/三样本见ROOT-RAW-RECHECK.json。
- 原件 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t272-paid-extcodehash-zzuoxfy0；唯一实际命令、配置与工具SHA见SEAL-FINAL.json/START.json。已结束，2预算用满，不自动重跑。

后续T273：非作者C三原raw抽核已实际交付并由root新路径复跑验收ACCEPT，仅两点runtime事实；原文中“在途”现由REPORT-T273更新，非fix3业务审或LIVE资格通过。
