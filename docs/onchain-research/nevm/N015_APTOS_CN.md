# N015 APTOS 有限验收

- [DONE] LIMITED_FROZEN_ACTOR_FEES_ACCEPTED；源提交 `449c9b20`。
- 范围：冻结actor窗口57笔，51成功/6失败；费用3848880/1619280 octas。
- 核验：3raw sender/status/hash/gas匹配；离线正1负5；未实现完整Move资产解码。
- 全链严格候选、毛利/日、已知净额/日、可达净额和执行成本覆盖比均 UNKNOWN。
- 缓存总费用不是已证套利签名者完整成功+失败费用；不用于计算套利净额。
- 缺 owner/受益归属、原生资产/借还或实际DEX证明时，保留 UNKNOWN；合成用例仅验证判据可翻转。
- 定向缓存/等距抽样不外推全链零；价格不在窗口内不作真实USD估值。
- 三档建议：低成本待命（研究建议，待一级裁决）；免费观察，暂无执行收益证据。
- 证据：`ops/t2/nevm/N015/APTOS/LUNA_MEDIUM/T2_ACCEPTED_RESULT.json` 与 `T2-VERIFY.log`。
