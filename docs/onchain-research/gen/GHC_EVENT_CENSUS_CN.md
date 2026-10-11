# G-HC 区间事件普查

工具只读访问冻结 GH 数据，RPC 限定 `192.168.3.111:8547` 和 `eth_chainId`、`eth_getBlockByNumber`、`eth_getLogs`。getLogs 单次最多 5000 块，响应读取上限 64 MiB，超时 30 秒。

范围按六个 P3 段优先扫描，再补 P3，最后补 recent 与 P3 的差集；RPC 重叠区块只计一次，窗口覆盖分别记录。全量目标仍是六段 P3 加冻结 head 的 recent 窗口。

topic 由本地 Keccak 实现计算：V2、V3 Swap、Pancake V3 九参数 Swap（本地 `test_gen_g024w_signatures.py` 签名证据）与 V4 Swap。旧采集源 SHA `8429af9a…c6df32` 只查询前三个旧 topic（不含 Pancake V3）；Slipstream topic 未验证，输出明确标记缺口。topic 与 emitter 不证明工厂或协议归属。

规范事件按 `(blockHash, transactionHash, logIndex)` 去重；冲突排除并使相关范围保持 pending。ABI 长度与字段形状不符的记录同样不会计入覆盖。候选仅指同交易、同区块至少两条有效 Swap 日志，不代表闭环套利。V4 poolId 保留在 topics 中，hook 与协议身份未知；USD 量、净收益、捕获均为 `UNKNOWN`。

预算账本使用外置盘累计基线 449 请求、8,509,401 字节；reserve 完成时以唯一 request ID 对应的真实响应字节核账，未完成 reservation 全额保留。全局上限 3000 请求、2 GiB；429 持久停止。

重放校验冻结 manifest、请求参数与 request-body SHA、pre/post ledger、响应 ID/SHA、head/chain 锚点及共享预算；旧请求参数仅在用旧源码 SHA 和 ledger 范围重建后与 body SHA 相符时标为 hash-proven。replay 输出与原始 ledger/raw 分目录保存。

本次离线核实 31 个 HTTP 200（29 个 getLogs），响应 444,050,744 字节；含基线累计 480 请求、452,560,145 字节。覆盖并集 145,000 块；481,744 个事件、49,112 个多 Swap 候选。仍为 `PARTIAL`，P3 与冻结 recent 窗口均有 pending；没有补采 Pancake topic，也未声称完成 7 日覆盖。

输出：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/gh_rh_incumbent/ghc_event_census/final-out`。`--replay` 从原始 evidence 重算，不访问 RPC；经济研究仍待后续数据。

二级最终验收附注（T188）：11 项测试及离线复跑通过；31 原始响应 SHA、参数/request-body SHA 和预算账独立核对通过，两段原日志候选 1607/1784 与输出一致。仅接受原三 topic、145000 块有界事件普查；Pancake 未补采、Slipstream topic 和工厂/协议身份未证，不能据候选数判断套利或捕获率。最终源码新采集路径未作完整在线验收；保守旧请求基线不是精确实际请求数。原窗口期限不扩，不做第三轮修订。
