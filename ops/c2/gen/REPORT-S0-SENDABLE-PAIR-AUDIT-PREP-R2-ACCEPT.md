[DONE] 两质量轮部分接受：只合诊断采集器，达标/可发送放行能力未交付，不做第三轮。

- high97931已退出；原源9402a8f4/test2d7ad686与清单复算一致，二级14tests/0.012s OK，但独立counterexamples.json证2秒coverage仍PASS；NaN利润/坏market参数/0x00 calldata/错receipt块/缺hash/gas/L1fee/负priority仍3/3 PASS，故不能接受其完成声明。
- 已证部分：正gas类型拒绝、原始重复去重、wrong tx拒绝、prefix变阻断、半尾不推进、无删除fixtures；全量经济学/真实calldata/事件级身份费用/连续全日覆盖/持久schema计数仍UNKNOWN。原配对函数也不可单独充当放行判据。
- 二级小修<=30行（源码17行+测试10处约27行）：字段存在只作diagnostic_fields_present，可发送恒False；有候选target UNKNOWN_DIAGNOSTIC_ONLY；未核连续覆盖不能CALM_DAY_PASS，缺链上时间不能CALM_WINDOW_OK。三个坏样本现已验证qualified0/ready0/matched0，不把未知当真实可争事件0。
- 最终14tests/0.012s OK；调整后最初一项旧NOT_MET期望失败已留证，改成诊断UNKNOWN后复跑通过。final counterexamples已复核全日未知和坏fixture0已验证pair。前后台都无RPC，S1预算未动。
- 最终源码SHA f40c0559145a32ce1ca5519f2af925d5c30c4634197c510c4710fcdd83e7629f / blob5b40bd2244d2dccd8968f1f89e9bdb7fc19f1646；testSHA9c6f2c19d7ee06d706d686ed6957d1f52ddad8baf72a825b0af2653fdd3ba6e9。
- 证据DATA=s0-sendable-pair-audit-20261013/r2/parent-review，tests.stdout原复跑/ tests-final-corrected.stdout /counterexamples.json /counterexamples-final.json /manifest-final.json。WT保留，合ART只offline诊断，不部署生产、不LIVE。
- 根目标仍NOT_MET/UNKNOWN；生产338positions与approved30交集0已由独立全量快照证明，但历史缺口不能当零清算或平静日；本工具无法把未来candidate计为真3条，届时需要逐条人工独立证据验收，不再第三同spec。
