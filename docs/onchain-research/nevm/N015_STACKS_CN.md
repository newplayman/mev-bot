# N015 Stacks 首次严格验收拒收

- [DONE] medium恢复rc0，源15c7156e73e4143be962a4264788c36cf24c1b33，子树干净；首档实际实现失败，high接续冻结修复。
- 二级实跑verifier：17pages/209details SHA复核、3自测PASS、输出13cycles；RESULT记8，不一致。
- 生产函数不检查至少2真实DEX；无DEX赠款出100/回110仍cycle反例复现，严格检测拒收，不合通用代码。
- 三raw SHA/sender/success/fee_rate与vault gross独立重算：STX净397171/102218/865594micro，仅合约账本delta。
- 三签名者gross空、三笔sponsored=true且同sponsor；vault所有权/beneficiary未证，不能把vault流量和fee归签名者。
- 旧8strict/220464673.7microSTX日净/top1及设施报价不采；全链/实际DEX/owner归属/日净/可达UNKNOWN。
- flash-high首次45min只用冻结数据，修唯一gate和13vs8、完整events/时间窗、失败成本与sponsor归属；允许raw-only+UNKNOWN交付。
- 证据N015/STACKS/QUOTA_RESUME/T2-MEDIUM-FAIL.json、T2-RAW3-VERIFY.json、T2-VERIFY.log、HIGH/STARTED.json；REPORT-T047。
