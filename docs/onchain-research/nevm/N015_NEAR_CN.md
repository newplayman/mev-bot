# N015 NEAR 有限验收

- [DONE] LIMITED_RAW_EXCLUSIONS_ACCEPTED；源提交 `7c12ae10`。
- 范围：3原始tx+receipt树排除；费用2505010015525000000000、868527831720100000000、2116910682556400000000 yoctoNEAR。
- 核验：3raw SHA/signer/receipt费用匹配；离线验证exit0及4变异；不导入通用检测器。
- 全链严格候选、毛利/日、已知净额/日、可达净额和执行成本覆盖比均 UNKNOWN。
- 缓存总费用不是已证套利签名者完整成功+失败费用；不用于计算套利净额。
- 缺 owner/受益归属、原生资产/借还或实际DEX证明时，保留 UNKNOWN；合成用例仅验证判据可翻转。
- 定向缓存/等距抽样不外推全链零；价格不在窗口内不作真实USD估值。
- 三档建议：低成本待命（研究建议，待一级裁决）；免费观察，暂无执行收益证据。
- 证据：`ops/t2/nevm/N015/NEAR/HIGH/T2_ACCEPTED_RESULT.json` 与 `T2-VERIFY.log`。
