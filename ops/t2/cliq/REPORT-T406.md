[ESCALATE] T406 MIN_OUT 08:07前首报：真实3块池出币3%扣减，不是<=0.01%取整

2026-10-16T08:04:41.226348+00:00。T399作者仍在途。根从其诊断参数独立只读家庭节点重放3条并留完整原raw，另3条健康，共6logical；状态与环境均同N，minOut=0诊断变体，不冒称原calldata逐字节重现。

N89901027/89901083/89901213：池0xc2ab809642fc8bcb6e1efc9f9721a3c3f84b37f3转代币0x378a50eac56f45fb74e4ce7f1962dbca33515c14给真实执行器，transfer参数与随后同trace balanceOf(EXEC)净增对比，3/3 withheld精确floor(gross×3/100)，300bps。比如首笔gross1980962114233216927396/net1921533250806220419575/差59428863426996507821。

三次顶层均UniswapV2: K回滚；回滚前临时WETH transfer参数不算实际末腿输出/利润。T399当前sample_diags把它当actual输出、把末腿min_out_leg硬设，根不接受这些字段。首个MIN_OUT确切腿与每腿本地误差分布待作者交付/后续核，不推广成所有token永久税率。建议先把该token相关路线置研究拒绝并修税模型/完整swap证据，再谈容差；不直接改生产宇宙/钱码。

停止后最终nodestate文件全量322候选/320 MIN_OUT，320/320路线含该token；比一级早先快照320/318多2条，因取样终点不同，原件保留。不能仅凭含token把320条全部归因，独立trace仅n3且同一税token样本。

原件AMD/data2/liq-minout-root-sample-20261016T080259Z，3response SHA fee128ce/c789abdd/b7e6c528（完整见extract.stdout）；脚本/日志见ops/c2/liq/t406-minout-root-raw-sample-20261016T080259Z。0实盘机诊断重活/0签发/影子不重启。
