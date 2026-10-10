# N015 Cosmos 当前验收状态

- [DONE] high严格普查拒收，源f068fbd4；5例离线测试exit0，3原始actor gross出入/fee/SHA独立重算。
- Osmosis例1 inner.sender A out7622884/in7635751，净12867；grantee/fee payer归属仍须区分。
- Osmosis例2 caller本金5617029全回，caller A净0，7925利润留在合约；不当caller正净利。
- Injective通用检测把未成交挂单+无A出赠款算循环，显式反例复现；缺gross/多个正库存/native库存保护。
- 旧strict5/日化18066.4不合；全链严格、日净额、可达与成本覆盖比UNKNOWN，三档待证。
- medium、高档各失败1次，按v2 luna medium45min冻结数据离线修复；独立worktree，无新增RPC。
- 证据：COSMOS/HIGH/T2-HIGH-FAIL.json、T2-RAW3-VERIFY.json、LUNA_MEDIUM/STARTED.json。
