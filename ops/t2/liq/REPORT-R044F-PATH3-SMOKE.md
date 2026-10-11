[BLOCKED] R044F路径③单次100元素冒烟 UNKNOWN_STOP，未重试，未启动影子
1. 返修37991c1a，根7 passed(0.09s)；10包SHA/冻结watchlist SHA与91池selector元数据核过；限定客户端离线实现部分接受。
2. 根Ohio部署20261011T045107Z，上传SHA复核通过，单次真实运行exit2；目录/home/ubuntu/ohio_research/r044-shadow/path3-20261011T045107Z。
3. 请求100元素（含chainId/syncing/head三探针）、10HTTP批次、峰并发7，100唯一ledger ID；HTTP200=10、429=0，所有inflight已收尾，无重试。
4. wall 2.440s，尝试吞吐40.98元素/s；批次RTT p50 567.23ms/p99 570.94ms，n10小样本且方法混合，非实盘/纯传输延迟。
5. chain0x1237，家庭head85329074、目标85568977，仍追块差239871；syncing为对象非false，head_state_ready=false，不放行在线shadow。
6. raw响应91个JSONRPC result/9个execution reverted；其中V3 slot0有26个6word、46个7word，V2 reserves10个3word，另logs6+metadata3。六word缺本地可信ABI，不能猜完整状态。
7. 严格验证遇short state后UNKNOWN停止，ledger保守计success3/error97是批次未通过完整校验，不等于97个RPC revert；9个原error及所有raw已留存。
8. 尝试吞吐说明批量可减单RPC往返成本；不称100状态PASS、全bootstrap完成或状态问题已修复；未测命中率。
9. Ohio研究目录5份现存rh-engine均SHA f076752d…d39d88，与指令d3430b50…e7f3不符；原binary身份未复核通过，正式影子另阻塞，需一级确认正确文件。
10. 两轮限定部分合入，未穷举返回hex/metadata所有畸形或并发磁盘故障；没有通用fail-closed承诺。旧Darwin回放缺params仍记录，不用本次冒烟冒充已回放。
11. 根证据T001/R044F-PATH3-ROOT-ACCEPTANCE.json、out/r044f/path3-smoke/（100ledger/10raw/budget/summary）；0交易/0Alchemy，未碰密钥、节点服务或路由。
12. UNKNOWN后按授权停下、不新run重试；等一级对6word ABI、9池revert及binary SHA作下一步裁决，期间可继续独立离线R045s。
