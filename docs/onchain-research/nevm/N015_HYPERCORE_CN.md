# N015 HyperCore 冻结缓存复算

- 本次只离线复算三组已缓存 HyperEVM transaction/receipt；未发 HTTP/RPC 请求。
- 签名者严格循环判据：成功 receipt、同一签名者对 USDC 有实际转出和转入、净额为正、Swap 事件数≥2、合约中间 token 净额绝对值≤10 raw units。
- 复算结果：三笔 USDC 签名者转出均为 0 raw units；转入为 48,825 / 0 / 0 raw units；strict 合格 0/3，空集合标记 DEGENERATE。
- 交易浏览器：[tx1](https://hypurrscan.io/tx/0xf33d1b41c8b3d8b1e7fa4a4d100d3a230a93ac5aa0a04b2cf14f6d45a0c8137a)、[tx2](https://hypurrscan.io/tx/0x75f6b0d52c5ed48ba0482fddd343b7bbdcc56adae76372bc3e86f6a01249c15e)、[tx3](https://hypurrscan.io/tx/0x6c574d1b14bf8253d15f07e2e0aa68f697d01cee64783c11c03f4e999a07c6e1)。金额和签名者依据缓存交易与 Transfer logs 独立重算；合约借还路径的受益归属 UNKNOWN。
- 原始缓存 SHA256（tx/receipt）：tx1 `2887d69f31f2f6d4cfbb8af658d14be142346281b8472eae3c1a9b04fe946ba5` / `f6d6b79762eb6ca00e9e48381ceda868beac33ef8f25b2b592b4765b506f62ab`；tx2 `884088c8539e61e8b1903d0a3435c5cb0276443d621a640cfdb56c569890abb9` / `7331b7859027992bcf0bbb743a57837df18dc3cc8105190bfe2818a903864954`；tx3 `419a14aadc144a6ee0e2c6352292c2f59004fd27adca347e4d07a118539f4fd6` / `acbad3b54a23dc4b91dbe256b8f6a0b859b58b1c5e002832fe6e0a2b29c7b009`。
- gas fee 按 gasUsed×effectiveGasPrice 计算为 154021352554377 / 84468361310886 / 52458004043079 wei；tip、同签名者失败交易笔数与费用 UNKNOWN。
- USD 净额 UNKNOWN：缓存价格快照不在交易窗口，不能作为已实现净额定价；未定价 3 笔。日化公式为窗口内已知净额/(窗口秒数/86400)/抽样率，本次严格集合 n=0、覆盖分母未知，禁止计算。
- HyperCore 盘口快照不代表一小时已实现套利；HyperCore↔HyperEVM 如引用只能标非原子报价差，时间对齐及转移摩擦 UNKNOWN。
- 公共端点免费不等于执行成本为零；我方可达净额和覆盖比 UNKNOWN。分类建议：待一级裁决；负结果可接受，不因收益门槛关闭。
- 复算脚本：`python3 tools/onchain_research/n015_verify_receipts.py --self-test`；测试包含内存反事实数据变异，判据从 false 翻转 true。

二级限定验收：三笔receipt/tx SHA、实际签名者A流出/流入、gas乘积独立复算PASS；运行--self-test exit0，变异仅内存合成。脚本字段小修为实际Transfer总出入量（原三例数字不变），仅此冻结三例账本可用，不能当通用严格检测器。dust位于合约账本、非签名者全资产证明；总体与日化UNKNOWN。分类建议低成本待命，待一级裁决。
