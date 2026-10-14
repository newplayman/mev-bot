[ESCALATE] T101：R10真实新机dry-run因缺prior-spend gas账再次BLOCKED；一级13:40准停R10转独立lite，不开R11。

实际UTC 2026-10-14T13:42:14.379195+00:00。冻结9ed4bc2c61d34bf0a1b1c3272a030162993049b2 / sender062e8adf2087d521c942f1bf29fe9cf264b2ca9dfee510748b66a070d1c04d06；最终182/OK原rawSHA6e6c6e336177d9f3da573c1f7388e81468925ceba6d1a767990517d55e58f3ee与五反例已核。agy17241独立离线ACCEPT_OFFLINE，抽跑5/OK/exit0，全8矩阵6正例lag4+2预期failclosed/实际min1.150214；任务已退出。
新机stage /home/ubuntu/base/c112/staging/s1-smoke-r10-final-20261014-85646534，17pin manifest d569c15de127cee99a2423a36bbbdbb8bd0fa0080c6cef17459a257f6509a597、14旧文件保持，config ad9aeec2固定。0RPC加载PASS/0key/0work writes。真实root r20审计从同stage CLI --smoke --stop-before-sign（无发送批准flag）执行一次。
真实结果：CLI exit2，wrapper exit1；11 HTTP全200，最小起点间隔 1.150077519s>=1.05。R5used76→87/300余213/reservationnull；work始终空。rpc_error=smoke prior-spend ledger is unavailable，真实没有到late signal/健康/最终canonical签前点，sign-lag=UNKNOWN。不是RPC403/nonce冲突/物理间隔失败，也不是完整预飞PASS。不出R10授权原文，不另修R11。
nonce RPC raw81与82按响应SHA独立取旧raw，latest=pending=0x1，分别6a987ddc…/06ff9d3f…；firstproof ec0b5340…原latest/pending1、deploymentNonce0，与新13:40准入基线相等。但lite执行前仍须重新实核，当前值不代替真钱签前读数。
逐请求实测（秒，wrapper opener.open前起点到完整response.read后；包括网络往返，未测socket payload实际写出点）：

|序号|方法|响应耗时|相邻起点间隔|
|---|---|---:|---:|
|1|eth_getBlockByNumber|0.040516|首笔|
|2|eth_chainId|0.040209|2.059286|
|3|eth_getCode|0.048579|2.057809|
|4|eth_call|0.044317|1.150281|
|5|eth_getTransactionCount|0.042804|1.958416|
|6|eth_getTransactionCount|0.065733|1.150182|
|7|eth_getBalance|0.062438|1.150078|
|8|eth_call|0.041666|1.857806|
|9|eth_getTransactionByHash|0.048655|2.058559|
|10|eth_getTransactionReceipt|0.046227|2.058019|
|11|eth_call|0.087598|2.058702|

raw和CLI全闸在 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/r10-final-root-stage-85646534/real-trace.stdout、ROOT-FINAL-DISPOSITION.json、nonce-raw.stdout，原所有失败不删。0key/sign/send依据CLI动态stop计数与运行时deny hook未触发；本轮不是发送演练通过。
一级13:40准独立lite：新唯一gas账，首笔前latest=pending=R4基线1才初始化0，不等拒；dry-run只产初始化proposal不写gas账。R5 RPC账仍87/300，不能抬/重置；不依赖R5 work费用账，只读保STOP/熔断哨兵。新spec已原文写入防删/反造假三条。
实际派活：codex gpt-6-luna high /root/probe_lite_sign_send_draft 完整runtime（真钱代码例外，managed OS PID N/A），core合计<=150/代码14:05目标；agy gemini-3.8-flash-medium PID28422/guard28418 只读baseline证据+离线fixture/stageprep（不写gas账/发送码，14:00）。部署prep /root/observer_paid_10usd_code_prep在跑（部署代码例外，只离线）。总三级3/agy1，无凑4。
observer e5独立medium13042已exit0，39+19必要回归/7counter原证据部分接收，整体LIMITED不能全面PASS。root小counter已否定报告“cache pop后公网fallback”结论：实际catchup第二轮重新paid getLogs，cursor100→102/publicurlopen0，来源 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/paid-mainpath-root-route-counter-5f956cbf。early pop有额外paid重取、启动head异常会failclosed退出/HB无新值，部署监视必须抓启动退出，尚未部署。full paid硬帽95k×20=1.9M/$0.57成立，公共请求/吞吐留运行验收；下一份专门report列root裁决与部署条件，不冒用户已全面批准。
下一项：lite完整源码→独立复核→新机真实只读全path PASS→新SHA原文ESCALATE；observer R10转lite已满足优先前提，仍先审新helper与fullcost再按gapD/10min原授权运行，不占用lite worker。未碰S0/U26D/私钥/钱包/LIVE。
