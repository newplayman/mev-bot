unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
同任务第二质量轮agy gemini-3.8-flash-high：首medium81138质量失败1次，升档理由如下。截止2026-10-13T22:00Z，不派下级，不做第三同spec。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-g1-stream-source-diag-20261013@519d8938
ART=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g1-stream-source-diag-20261013/r2
RAW_PARENT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g1-stream-source-diag-20261013
必读ART/SPEC-G1-STREAM-SOURCE-DIAG-CN.md与RAW_PARENT/REPORT-G1-STREAM-SOURCE-DIAG.md/endpoint_probe_summary.json/probe_endpoints.py，二级counter parent-review/first_frame_counter.js/json/stdout/exit。
首轮真实免费握手mainnet/sepolia各83binary frames，SHA匹配、两base.org WS405。实际raw把每binary压缩帧直接加一个newline拼接，probe用json.loads(binary)导致UTF8 parse error，字段全False却报告“无字段/事件需全EVM”。父node内置zlib.brotliDecompressSync(raw,{info:true})首frame已成功：mainnet consumed709 decoded2097,index0,base.block_number/timestamp,metadata.block_number+prev_flashblock_id,diff.transactions；Sepolia consumed2192 decoded7901,index8同字段。字段False是未解码UNKNOWN不是不存在；不要重采样掩盖原错误。
本轮仅OFFLINE已存bytes，禁止网络/WS/HTTP/RPC/SSH/安装依赖/任何源码生产改动/钱包/key2/签发/付费/删除/提交。RSS<300MiB，decoded总hardcap16MiB，runtime≤60s，fixture持续外置，不删除raw或失误证据。只向DATA交报告/解析driver/派生证据，首ART误报告由二级最终更正。
1 使用现成Node zlib（无需装brotli）按engine.bytesWritten恢复每Brotli stream真实消费长度，验证之后精确一byte换行分隔、0重复跳过/0漏字节；每frame恢复offset,len,decodedSHA/json字段，并核帧数=83/83或明确损坏UNKNOWN。不可splitlines切binary导致漏帧或凭source演绎实际payload。
2 实际全frames统计block/payload_id/index范围、index0timestamp关联、tx数量、receipts/logs字段是否存在；rawtx可本地RLP解码to/input并keccak得到txhash，无需完整EVM即可识别待确认transmit调用意图。没有logs不能识别真实执行event，必须区分调用意图/成功event。用现成node/python crypto Keccak或已有依赖，不SHA3冒充Keccak；没现依赖则标UNKNOWN，不装/联网。用已冻结feed地址或明确未有审定feed名单，不能把任意transfer当oracle；本轮零canonicalRPC，不声称真正canonical一致/提前量已证。
3 如83帧无transmit只能记此15s有限窗未确认，不推断Base无事件。不新增生产raw infrastructure直接依赖：官方Overview明示该stream是nodeoperator用途；我们只读诊断不等合法应用入口或生产可用证书。官方文档v0.8 metadata.receipts移除作文档证据，实际字段另以已解码帧证明。不能因无logs推断“必须全EVM重跑才能看到to/selector/txhash”。
4 纠正policy：已批付费触发是“免费端点报错 OR 存在HF<1.03”，不是AND；≤$20/月/提供商硬cap+alerts由用户开户设置才接入；没有核所有free app-provider不可说“必须Alchemy/官方绝无免费应用WS”，当前只证两base.org WS405，第三方合法应用免费档可用性UNKNOWN。不开户/不要求用户提供secret/截图，不创造新approvalflow。F-R3/参数/65min/G1新增⑥依最新裁决，R5manifest不动。
5 补完整actual commands stdout+exit、driver SHA、first/raw SHA不变、WTclean；实际方法与原证时间区分，没有逐frame收时则recvUTC/提前量UNKNOWN。报告<=40行、字段与入口证据表、独立可复跑driver；两轮后部分接受，不第三。
