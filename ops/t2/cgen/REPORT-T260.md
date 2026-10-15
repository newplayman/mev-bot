[DONE] T260 T258 fix2非作者第2轮离线验收ACCEPT（不含实机qualification）

- 2026-10-15T21:18:09.264460+00:00：79849真实退出，709.45s；非作者书面REVIEW/RESULT/10样例/固定driver原输出齐。冻结cf73eb9bc3ca6301046842e2e35bad9ff39fb8ae、独立WT干净；102/102、0fail/err/skip/network，exit0；root核20源SHA全同、原3市场12raw SHA/地址齐，新增删除调用0。原driver未扩大discovery。
- R4：public/duck unknown/paid错标皆启动拒；原T255反例修后rc2/heartbeat stopped_scheme_a_rpc_identity、0请求。R5：实际PaidRouterRpc由build_paid_rpc核类型/profile/原账；只eth_call/blockNumber，getCode/header/getLogs不进入paid，四计费模块原字节同。CLI/pipeline实际选择在本轮scope中审过，不能只以标签扩cap。
- R6：public7请求x1.005纯间隔6.03s>6故UNKNOWN；paid6请求间隔下界3.5714286s。保守6*RTT模型最大单RTT0.4047619048；.400→5.97143s过/.405→6.00143s拒。原6s判据保留，不把一级约数.405用作放宽总墙钟。独立断言只属离线，EIP1898/真profile/网络RTT尚待实际测。
- 明确B/C证据边界：6个真实样例（旧3缺vault/scale、新3缺blockhash/codehash）保留UNKNOWN；4synthetic不冒充真实。真实全30price原证见T257，不能混作完整registry/LIVE PASS。
- root验收JSON /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t258-fix2-independent-omcr4mdg/ROOT-ACCEPTANCE.json。T256-R2上界已获一级批准，独审前置现满足。T259 driver/manifest/mock仍在途，核过后root即按唯一命令执行，不重复请批、不启生产或WS。
