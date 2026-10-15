# Observer 离线 head 调度与全成本设计审汇总（T167）

2026-10-15T05:51:14.398500+00:00；候选HEAD55617e09bdaf9907730629118444a3a22e29b781，source1a71e88a5f1de88f6ffca401144dfc99f6fdf47b8efce14e9681daf47543a16c。**未部署，未取得付费试跑放行，不是24h跟链证明。**

|情景|head/getLogs/MC3 次数|总CU|美元/日|head/log/MC3 方法余量|
|---|---:|---:|---:|---:|
|正常|21600/21600/43200|1728000|0.5184|0/10/8590|
|含49次启动刷新|21600/21600/43249|1728980|0.518694|0/10/8541|
|另加20历史块22调用|21601/21601/43269|1729420|0.518826|-1/9/8521|

- **已证**：同源码原9测试含12head安全例；head拒零/回退/坏时钟、不伪造last_read_time、stop后不重发。slot0并入既有MC3，新增ABI192bytes，无额外outercall。独立high的真实catchup raw逐块102–121/122–123、cursor101→121→123，socket0；20块请求1/1/20、2块1/1/2。固定时钟仿真不证明真实RTT/吞吐。
- **调度与阈值**：poll_head每4s仅在真正成功返回时更新读取时间，batch/block边界再检查；阻塞RPC仍可能使head年龄超限。保留stop/pause/gaps，LIVE的3块/6s/30s不放宽；UNKNOWN不报新鲜。
- **模型假设**：Base2s/块、2块/4s poll，一日43,200块；bootstrap初始+1800s刷新用49次outerMC3作保守模型。当天块含追平时不得额外再算20块；额外历史情景保守另加完整22请求（包括1head）。一天实际head调用上界与启动对齐尚未实跑验证。
- **全部成本分类**：付费H/G/B/bootstrap/重试均20CU，$0.30/M CU；slot0额外outer=0。清算receipt和canonical block header走公共，不烧paidCU，但占共享限速/延迟；GraphQL非dRPC CU，分页/耗时另计，不能当零时间。
- **硬闸保留**：日1.9M CU/$.57、各方法帽H21600/G21610/B51790、源月$10（比批准$17更严）、本地余额估算≤$2停、50%/80%告警、先闸后key。95k请求只证明费用停止上界，不证明请求需求全部得到服务。
- **未解决**：receipt四次持续失败实测H0/G4/B0、cursor不动，真实ConnectionGate分层路由确认G走paid，模型80CU/$.000024。错误率/重试需求UNKNOWN；G正常仅余10次，不能把总余量8541次当G余量。历史保守情景H超方法帽1次，不能报全PASS。
- **证据**：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-catchup-cost-independent-ae9qlt_m/raw_trace.json SHAa3b31ee1e14d816ee16ce5fa9ccf04b433310122ef805b326bfaa4ad7ff4bf76；exec_meta returncode0、stdout29/stderr0；独审成本表因两次SyntaxError未交，root按raw重算本表，部分接受，不声称独立完整成本ACCEPT。
- **建议与下一步**：先完成公共receipt的有界pending/补记设计，避免失败卡游标并重复付费logs，再向一级交窄实现与反例；新机observer保持停机。生产试跑仍需一级另批且涉及付费额度由用户决定；无新增请求预算已使用。
