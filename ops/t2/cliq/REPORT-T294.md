[ESCALATE] T294 连续块raw已核可交S；采集器拒收且不续跑

AMD ROOT /data2/liq-contiguous-family-capture-r2-20261015T221939Z
根核本地/AMD1133响应SHA与字节0差，9,237,444B；1133请求按确切编码重建SHA0差、RPC错误0；ledger504ba0aa、index576a2d23。
6 full blocks 88142047..52，72receipt/72prestate，tx/idx/hash/parent链0差；父46的162账户各nonce/balance/code及541槽、两池3固定槽实际raw齐。不是引擎跨块已通过。
违规1 LIQ-T291-CURSOR-REPLACE-20261015：collector:125 os.replace覆盖CURSOR并移除临时路径；源码拒收，不再运行。
违规2 LIQ-T291-HEALTH-EARLY-RESUME-20261015：:168-171首次healthy即恢复，未等第二次；两窗分别提前读168/169条dataRPC。瞬时抖动不计质败，忽略恢复规则是实现不合规。
原raw不因采集器缺陷抹除，单独核证接受供只读回放；字段code_len是hex字符数、代码真字节请从eth_getCode raw取。cursor空completed_traces不作72齐活证明。
证据 ops/c2/liq/t294-contiguous-data-intake-20261015T224200Z，已补逐响应SHA清单；原作者manifest仅计数摘要，不冒完整清单。
请转现S作者用此原件做连续parent→prefix验证。本线不为已采齐数据另派模型修复禁止重用的collector；0新RPC/签发/节点改动。
