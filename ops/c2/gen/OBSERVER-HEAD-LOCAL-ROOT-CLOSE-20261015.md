# T154 Observer head 第二轮证据收口（局部，未准部署）

原source SHA 525444bd2036ed654ed4c2b5586ceb7ade4a036b34c21bd7c2b120bc8a810d58；probe.log exit0、三case与RESULT一致。源码write_heartbeat原函数经虚拟时钟执行：catchup模拟0/5/35s，HB age分别0/5/35s；35s时head_stale=true/data_fresh=false。run调度是手写测试序列，并未抽取原AST；每case只有1个head请求，4/9/39s是模型整段耗时，不能称实测两次head间隔或完整producer通过。

由现有计费常量重算：head硬帽21600*20=432000 CU/day，按$0.30/M CU得$0.1296000/day；三方法硬帽(51790+21600+21610)*20=1900000 CU/day，$0.5700000/day。硬帽不是实际所需吞吐或完整恢复需求，全需求与新刷新实现仍UNKNOWN。现源month $10比批准month $17更严，不改钱码；仍受预存$10/余额<$2/50%80%告警。实际提供商余额未新核，不能把配置常量$10当当前余额；所谓$8与14.04天仅在未扣费等额外假设下的模型，不用作部署判据。

worker原REPORT中的zsh.30等是货币文字被shell展开损坏，保留原件，金额以此计算记录与RESULT为准。新机observer保持停止，LIVE 3块/6s/30s阈值不变，不取24链预算、不使用key，不申请未审完整方案试跑。

一级02:25Z节流：暂停S1代码轮与observer设计轮，等待用户决定试跑/额度；本轮只收口现有产物，不新派。
