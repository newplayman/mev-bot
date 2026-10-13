[ESCALATE] R2只读stage性能10min窗口达标，但吞吐低于链速/源码部分接受/两次无响应，未自动部署。
UTC 2026-10-13T15:49:17.099768+00:00；PID45928/guard46601已退出。source实验blob660fce901fbcd79d8cb5dfdd0b758b7d9bcd3aff/SHAf33c83affec4010ed138d3a537bd98d5f0682ebc5c1dde8bc63e6a1a379b4396，未合ART/部署。
二级30行native wrapperSHAed80bb97d91d8da9c571023adaf40c2ad5c95c7af8808f997fe323ad8e80d109；start15:22:56.303241Z，elapsed684.501563s，含bootstrap/双端receipt，720s/RSS300未触发。
21样本15:23:19.616812—15:33:57.512613Z/span637.923602s；lag2→96/max96，全<150；cursor+225/head+319，处理.352706812块/s，链.500059880块/s；gap0/state_backlog0/RSSpeak50.03125MiB。
10min性能谓词PASS，但lag持续上升，30min稳定<150仍UNKNOWN，不能把短窗口达标说成吞吐达标或两机生产验证。
本stage350PRE/350UPDATE；同原2000池339起，总689PRE/689UPDATE、余1311、ID无漏/key2zero。348个HTTP200真实body哈希匹配；另2个NET RemoteDisconnected明确status0/response_sha256空字符串，无响应raw，不补造空文件/不伪HTTP200。
无响应attempt589：publicnode getLogs payload588B；613：drpc eth_call payload79371B/calls190。是已计账网络错误而非非空raw哈希篡改；独立严格raw文件全覆盖谓词因此未全过。
双端抽验tx0x17ab76ebeaff8bc77ed957c03c95c748a40b9a1674c5384606a053702dd34add/块52557826/hash0xcffa70fa…4e35c6/type2：drpc单receipt与pubBlockReceipts块/tx/hash完全匹配，gas248552/egp6457471/L1fee54839926117一致、正值，Morpho地址/topic0x52acb05c…aa09/logIndex436与getLogs事实吻合。
本stage234个处理块/130个Morpho事件块/210logs，无实际清算被当前样本观测，清算异步恢复只mock验证，不声称真实清算费用路径PASS或该时段全链0清算。
末heartbeat worker_alive=true写在停止join之前；实际PID退出已核且日志无thread_leak warning，不能把HB这个字段当终止后仍有worker，也不能将idle测试泛化所有阻塞退出。
物理瓶颈：drpc eth_call228成功均2.165119s/max4.054534/总493.647240s（占阶段684.5s约72.1%）；payload78859B×189、79371B×35、81355B×8；全state大bundle常188/190calls，当前不是timestamp-only空请求，不能虚称空块跳RPC可省这些。
其它成功：drpc head84均.415976s；pub getLogs19均.530854s；pub ethcall7均1.567461s；独立drpc receipt1/.45154s/pub整块receipt1/1.831207s，n1不外推倍率。
候选残余仍是同步MC刷新/backlog未重放/坏queue继续/事实durability及B0兼容未完全接受（前REPORT-R2-ACCEPT）。05:55预授权原针对完整接受且阶段通过版本，13:52指定728bddb3；本f33实验既非同版也未完整接受，当前不据局部性能PASS自动换U26D。
15:46只读实核：新机2684789/S02133741/908277在，HB15:46:04Z/cursor52558504/lag0/gap1；U26D599177在，HB15:38:18Z、cursor52557798/head缓存52558275，跨机fresh参考差约706块（不是独立即时链头）。Mac新机主源/U26D备份保持。
证据/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-log-cursor-20261013/r2/stage-run/{manifest,parent-summary,independent_receipt}.json、samples/resources/runtime；累计原池observer-perf-p1-stage-20261013/run-20261013T1338Z/runtime/http.jsonl及raw/，按PID45928分组，别把共享池增长当本phase数据。
下一独立新性能实验STATE-RPC-TRANSPORT-BENCH agy medium59834/guard62649 PPID1，deadline16:05Z；只准备大请求gzip/紧凑编码probe与mock/原raw分析，禁止改observer/旧queue/HB残余，非同spec第三轮。root核后≤20次真实transport比照沿原689/2000池，不reset/私有限速/付费key2。
一级需接收本阶段与残余后决定是否接受候选部署；二级继续独立transport实验，不停等、不向t2-c112发资金指令。S1费用账本残余已REPORT-T024升级，授权原文未发。
