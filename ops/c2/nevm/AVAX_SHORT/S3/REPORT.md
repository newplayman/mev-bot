# AVAX SHORT S3: 离线全量汇总审计报告
- **状态与输入**: 脚本 `summarize.py` 退出码 0，全离线无网络。S2指纹: `full_summary.json` (d91ad210...), `full_txs.jsonl` (35a07f41...)。
- **全量候选**: 3,186 笔 (全部 `status==0x1`)。`missing_tx` 2,878 笔 (全非循环，非套利机会缺失)，`missing_receipt` 0，`missing_gas` 0，`missing_value` 2,878。
- **标记与排除**: `lp_op` 候选全量 158 笔 (循环中仅 29 笔，严禁混淆)；原生支付全量 1 笔 (循环中 1 笔)；初始 `excluded_or_unknown` 2,908 笔；定价前初筛合格 278 笔。
- **循环 308 正交分解**: 308 = LP独占 29 + 原生支付独占 1 + 两者重叠 0 + 正交合格 278 (验证和严格为 308)。
- **地址审计**: 行内无 EOA/Bot 字段，严格标记为 **UNKNOWN**，绝不凭空伪造。
- **Gas 与纯 WAVAX 子集**: 假定配置地址及 18 位精度(链上未验证)。初筛合格 278 笔 Gas 为 **0.54787204 AVAX**。
  - 循环纯 WAVAX (225 笔): 毛利 0.87864613 AVAX，Gas 0.42712094 AVAX，毛净差 0.45152520 AVAX。
  - 合格纯 WAVAX (222 笔): 毛利 0.85446355 AVAX，Gas 0.40017966 AVAX，毛净差 0.45428389 AVAX。
- **边界与事实定性**: 83 笔非 WAVAX 循环收益严格为 **UNKNOWN** (非 0)；未经历史定价严禁认定任何 USD 实现收益；全窗/我方净收益保持 **UNKNOWN**。
- **阶段3 证据隔离**: 历史扫描 17,937/21,622 (82.96% 局部) 506 笔失败费 (1.388643 AVAX) 归属未证明，严禁全量扣减于 WAVAX 子集。
- **产物与 SHA256**: `summary.json` (`d70f65fc82b8fd095482444ec5fedf51d354f34e92e7fb152df72b991f284ab4`)，`cyclic_and_eligible_subset.csv` (`07a30abe1cf6fb4c4e252b5bf0b7536267138bc965d89547a82ff9aaa4166ee0`, 308行)。

二级实际复跑：输入双SHA核对通过、CSV SHA不变；本目录summary.json复跑SHA为 dae128425bb7652d993d64026dbaebd12023d614838795acaa547a1a72509730（仅生成UTC改变）。上文summary SHA为三级原交付版本。
