# 方案C设计/实现范围审阅包 T220（交一级报用户批；不含运行授权）

设计 [SCHEME-C-DESIGN-T220-CN.md](SCHEME-C-DESIGN-T220-CN.md)；成本 [模型](SCHEME-C-DESIGN-MODEL-T220.json)；[伪差异](SCHEME-C-PSEUDODIFF-T220-CN.md)；[非作者复核root记录](SCHEME-C-NONAUTHOR-REVIEW-T220-CN.md)；[机器清单](SCHEME-C-DESIGN-APPROVAL-MANIFEST-T220.json)。设计SHA33f0b305…；S1基线ff7810b5/caebbbf1、observer gen基线1bee0c55；实现SHA尚不存在。

建议用户批准的具体范围：按方案C准备新版本。observer去逐块public header，保日志格式/冲突/缓存及HB/STOP，cursor照常推进、数据标UNVERIFIED；sender只对实际候选签前核一次独立header/hash/parent，不能Optional跳过。所有原3块/6s/30s、合约/身份/费用/STOP/日月帽保持。当前0RPC、未修改任何生产或发送码，observer仍停；这不是开LIVE/重启/新付费试跑授权。

|项目|结果/改动估算|
|---|---|
|observer公共稳态|0 RPC/h（严格付费3方法/无fallback、feed off、receipt queue无公共drainer、无新增主动探测条件）|
|trial controller|每轮public head≤22；watch30s节奏名义120/h，observer/monitor目标≤200/h；真实全局cap仍2400/h|
|付费基线|1,728,980CU/$0.518694日，日帽1.9M/$0.57、月10、余额2和告警不变|
|每候选新增|免费逻辑RPC 0或1；MC3由5子调用→6/7，同一次外层eth_call；不接observer付费key/新增paid为0|
|observer改码|只gen：约15–40增删行；其余4冻结模块字节不改|
|sender改码|sender.py约50–110行，可选pure fresh_gate 0–25；controller/manifest元数据5–15；指定测试约100–200，均只是估算|

核验机制：独立header(B).hash = observer logHash(B) = final MC3@N blockhash(B)；同一次MC3的blockhash(B−1) = header(B).parentHash，且0<N−B≤3、原H/C/时间/费用/STOP闸全过。B==H只在已有H header来源确实独立且新鲜时才复用，否则新增1次独立public读。6/7严格ABI解码、原runtime keccak与原5槽保留。该证据只覆盖当前候选，不将整段历史伪记VERIFIED。

用户需知的成本与可用性：月10不能支持基线全月24h（30/31日需15.56082/16.079514）；T217最后本地余额估算9.996430，至余额2约15.416满负荷日，实时余额UNKNOWN。候选RPC实际延时/full_submit上界未实测；新增负载可能触发原3/6秒拒，不能改大期限。无日志/oracle-only候选或旧字段缺hash时只能拒，当前占比和候选传递覆盖UNKNOWN。

设计非作者agy high书面意见：ACCEPT_DESIGN_WITH_PREREQUISITES；root核3份原始数据、16成本/槽数比较。两轮封顶：首93888无交付拒，末97860实117.54s/SUCCESS并交书面意见。root拒其final HB与停因混用、未测候选数当0/DEGENERATE、IP/ASN当额外强制独立性证明三处判词，核心设计与原闸未放宽。审查原件与root收口完整保留。

进入实现/运行前仍必须完成：

1. 实现前离线盘点当前候选字段和hash来源，核无日志/oracle-only覆盖。若拟扩大来源或改S0适配，另列范围，不能自造字段或假定全覆盖。
2. sender改码只能经t2-c112 codex，按本次指令仍需本人在t2的原话；二级本轮未发写码/启用指令。实现后新SHA、manifest/run_id冻结；原0953单次试跑批准已用尽。
3. 按B类，引用合约原不变量复核原件、一次非作者high实现审、真机完整只读路径演练：public读真实，paid/签/发stub，0真实签发/0资金/不动S0；覆盖错hash/parent/同源/缺字段、0/1/3/4块、6秒/30秒边界、STOP、6/7 ABI、dry/send共用闸。当前没有新代码，不可能已完成这些真实演练。
4. 全过后才出新“试跑/版本”审阅包交一级报用户；设计批准不等于生产重启、付费运行或t2真钱放行。生产observer保持停，全部旧证/gap/账本不删不重置。

本包只请求批准设计及实现范围，未写可执行资金命令或代用户传授权。真机实读演练尚未执行，本轮0RPC与后续需真实public验证两阶段分开，不能混称全套B通过。
