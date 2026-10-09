[DONE] T-010（只完成受限核验；没有证明 PT/RLP 可达费后正收益）
证据：公共池第三参数 state override 被接受；匹配 PT 仓位的 Morpho `liquidate` eth_call 返回 `0x`，未取得 repaid/seized 数值。
候选：PT-USR 当前快照 20 仓、90天清算2笔/清算者2；RLP-USDC 8仓、90天1笔/清算者1；均无可用延迟样本。
限制：虚拟 USDC balance/allowance 未按已验证 slot 注入；PT→USR 后续变现与 RLP 同链解包、完整 gas/L1费均未知，日净利不估。
下一步：需核对该 Base Morpho 部署 ABI/返回值并验证 USDC override 布局，再继续可执行清算规模与兑换路径模拟。

| 市场 / 当前仓 | 清算者与近期历史 | 清算模拟 | 可达卖出 / 费后 |
|---|---|---|---|
| PT-USR-25SEP2025 / USDC；20 | 90天2笔、2地址；30天0；延迟 n=0 | state override 参数成功；匹配快照仓调用返回 `0x`（无 repaid/seized 数值）；不构成金额验证 | PT→SY→USR 预览已有 T008 证据；SY backing、USR→USDC 与 gas 未证；unknown |
| RLP / USDC；8 | 90天1笔、1地址；30天0；延迟 n=0 | 未模拟 | Base 池此前 quote revert；官方同链解包入口 unknown；费后额 unknown |

证据与复现：脚本 `tools/t010_pt_rlp_sim.py`，命令 `python3 tools/t010_pt_rlp_sim.py`；实际输出 `override_support_balanceof: status=success request_id=c0ea0007dd6f48d98a887c3b5a7cad4e provider=base_public`、`pt_liquidate_empty_override: status=success request_id=48a0bcf2e51a425a8fa200a9de1716fb provider=base_publicnode`、`liquidate_return=0x`。初次 liquidate 输入账号与所用抵押余额不匹配，保留 raw/meta 并排除；第二次已匹配 T009 冻结链上仓位。每次响应先写外置 `base-research-data/T-010/R019/{raw,meta}/`。

物理 RPC begin：16（base_public 8，base_publicnode 8；Alchemy 0；所有 attempt 均有 shared ledger 记录；预算150，连续全池失败未触发）。request IDs：`7d4e8faa0e7c4ea2bd086e46bd4d0ef9,80da0b84d81e4acc8d540c90f305937d,2538a82c215b477e89a983aca20e19d8,8a534decf172438bbe2b38eb679d094e,1e94a0baf3444608a1a0aee9b906c42b,aff879b9af25412cae0046ceb6584490,d0714473fa3e4f7da87b388064a92978,3f42f215f5984b8f83db07e04d841a47,8f0d2b0e00f647bb89ae475b9edf5e44,a7e13e1d0da346cda01655fee2b54608,61414206d12b4d59b6507a62e6a32b6e,c0ea0007dd6f48d98a887c3b5a7cad4e,091eb7e388004d778f12276acdf71a82,1a35f699298243dbbe5168e726b42317,8b4342e92dc14d4792ec4c7b3aedeeef,48a0bcf2e51a425a8fa200a9de1716fb`。

SHA-256: `override_support_balanceof.json` (final) `57b166dd8656a2d79006b119e1fa1d17a44e64f78b7c36223a83219795247de0`; `pt_liquidate_empty_override.json` (final) `91e043ca8a4eaef5bdcea67bf85d81ff9bbcf2bd3db46e95d8835f78c9dc6bd3`; first mismatched-account raw retained as `attempt1_pt_liquidate_mismatched_borrower.json`, SHA-256 `6cda00d2639999dfe06085786725ca5f745b2355c2fe8aa2f5c3d8a6c7771e58`.
