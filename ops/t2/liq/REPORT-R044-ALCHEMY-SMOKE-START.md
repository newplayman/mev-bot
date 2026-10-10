[DONE] R044 Alchemy包根验收并部署核SHA完成，900s冒烟已启动；尚未PASS，不声称研究完成。
版本bfc9c9e9f4b3e47558e045850b7e1de5a0a687a5，tracked clean；沿用engine SHA d3430b5002964365c476582d60bb9ab1eadec9146039e0867133f2d86cd2e7f3，不改引擎/不出新二进制。
根实际复跑gate15、A acceptance17、bridge fake9、controller4均PASS；不是采信执行器判词。
A判据bridge逐块logs完整交付>=95%、空块0条ledger、无未补gap；engine事件完整性/bootstrap成功率单列无门槛。
jobs_failed缺失记UNKNOWN；缺窗口/预算损坏/429/超限failclosed。
Ohio密钥文件stat权限0600，仅控制器在Ohio source；gate读取RPC_RH_ALCHEMY_HTTP，不把URL放argv/报告/日志。
Ohio15个runtime工具SHA全部一致、binary d3430b50一致；18600/18601启动前空闲。
新run 20261010T182357Z-alchemy；目录/home/ubuntu/ohio_research/r044-shadow/run-20261010T182357Z-alchemy，旧两轮run/包/原始输出全部保留。
启动UTC 2026-10-10T18:24:54.418226+00:00；本地controller55549/独立守护55550，Ohio engine 560852 alive=True。
实际gate启动证据{}。
900s有效观测、总墙钟timeout1800+kill10；bootstrap额外有界900，不用模型持续盯PID。
共享12rps/冒烟12000元素/正式100000硬限，全部bootstrap/bridge计入，429或超限锁存即停并notify，不换端点不重试。
CPU/RSS每10s全生命周期，连续3次>80%停；本轮不自动多轮重跑超预算。
根控制器在smoke exit0后独立重算ledger覆盖、missing与请求预算，写ROOT_RECONCILIATION；PASS先notify一级再7200s正式影子（outer8100）。
正式退出后仅报待对账，收原始decision/对手N..N+3/B离线分析另按剩余预算执行，不宣称利润或命中率。
本版不含hook模型；旧tax UNKNOWN；不签名/不发送/不加载私钥/不碰Ohio~/rh。
完整证据T001/R044-ALCHEMY-SMOKE-START-EVIDENCE.json；根控制器与原模板保留于T001。
