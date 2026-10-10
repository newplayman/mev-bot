[DONE] R044冒烟资源要求已纳入A实际spec，flash-high同档补充重派；尚未冒烟或取得CPU/延迟样本。
每10s记录rh-engine增量process CPU（单核100%）/2vCPU归一化/整机busy%、RSS与逐decision block-arrival→ready ms的窗口n/p50/p90/p99/max/UNKNOWN。
连续3样本CPU>80%保守判持续超限；先停本次研究进程，原件保留，缩watchlist约半/约四分之一后由根再跑900s，最多2次缩表重跑，仍超限BLOCKED。
縮表保持两腿+tri3观测子集、每轮count/SHA/excluded/coverage全部记录；2h使用最终PASS集合，不更改生产输入/服务。
已有ff85a942仅recv_ns及结束汇总hist，新增最小shadow仪表捕获block本地arrival与decision ready同源MONOTONIC；不使用整秒blocktimestamp或异步flush时间伪造ms。
实际RPC或bridge状态到达时刻≠排序器真实出块时刻；缺必要时间字段写UNKNOWN，0decision采样窗标DEGENERATE。
429/额度不触发缩表重试，仍锁存停止并notify；总RPC≤10rps及零发送/签名/钱包私钥不变。
A有效PID18309 /独立守护18310（ps核活），旧16465因追加一级要求被替换，不记失败；B有效16542不变。
两任务失败计数仍0，准备deadline16:04:35Z保持；mandatory首行不变。根验采样器/仪表测试和pack再启动冒烟。
证据T001/R044A-RESOURCE-SPEC-1520.md、R044A-RESOURCE-DISPATCH.json；冒烟≤25行报告必须披露所有采样/缩表轮次。
