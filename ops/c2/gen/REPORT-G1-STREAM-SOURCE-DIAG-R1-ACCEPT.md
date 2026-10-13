[DONE] 首轮已验：有界接受免费WS握手与raw，载荷结论REJECT-1；已升high第二质量轮只解现有证据。

2026-10-13T21:22:25Z。medium81138已退出，WT基准519d8938/clean。真实串行4次WS握手：mainnet/sepolia raw流各83binary帧、接收333856/136159B，约16.40/16.44s；base.org mainnet/sepolia WS各405，未建立连接或发subscribe，不推断其他provider不可用。峰值RSS按原summary38.6875MiB，零链上RPC/key2/token/付费。四raw SHA二级全匹配，文件大小分别333939/136242/80/80（前两各含83人为newline，不同于payload字节数）。

首probe json.loads(binary)均UTF8解析失败，因此has_block/index/timestamp/logs False代表未解码，不是字段不存在或无transmit。二级用现成Node内置zlib.Brotli解首frame：mainnet消耗709B、JSON2097B,index0,base块/时间/metadata块/diff.transactions；Sepolia消耗2192B、JSON7901B,index8，metadata块/diff.transactions。counter exit0原stdout/JSON保留，原raw未改。未解完整83帧前不称字段/事件全查。

首报告“无logs只能全EVM、必须Alchemy、官方绝无免费应用WS”证据不足：RLP可离线解to/selector/Keccak txhash，调用意图与成功event要分开，不能据两个base.org405排除所有合法免费provider。应用应走支持Flashblocks的订阅接口，raw官方用途为nodeoperator；握手可读诊断不等生产资格，不能擅改observer。官方字段/schema依据 https://docs.base.org/base-chain/api-reference/flashblocks-api/flashblocks-api-overview ，实际记录另以解码证明。

首付费触发写成“免费错误且HF<1.03”错误，用户已批OR。本线BASE-RPC-DUAL-TRACK-PLAN-CN.md仍原OR，不继承错误。用户开户/提供商硬cap/alerts前不接入付费。原报告保留DATA/REPORT-G1-STREAM-SOURCE-DIAG.md，ART版本已标未验通过，不作为G1证书。

第二质量轮high89092/原生guard89088，22Z截止；只offline现有bytes，恢复stream边界/完整帧字段与RLP调用意图、完整stdout/exit、WTclean。不新增WS/RPC/安装/生产/删除，decoded16MiB/runtime60s。G1⑤维持PARTIAL/流来源未接入，真实transmit+canonical+提前量仍UNKNOWN。两轮后部分接受，不第三同spec。

原证DATA/g1-stream-source-diag-20261013：endpoint_probe_summary.json、4raw、probe_endpoints.py、worker-detached.log；parent-review/{raw-sha-audit,first-frame-counter}.json、first_frame_counter.js、first-frame-counter.stdout/exit。G1六项资格、R5冻结manifest不动。另S0 medium81129在跑，未收到交付。
