# N015 Cardano 有限UTXO/费用验收

- [DONE] high源910e025e，未跟踪test_yaml.py保留；原自测3断言+3真实排除验证exit0。
- 二级16原始HTTP SHA实核；200UTXO/200info缓存去重计数，样本总fee39488964 lovelace重算。
- 三例总input-output=fee166821/170605/207477；首输入地址净差-2166821/-2170605/+372000 lovelace仅样本地址账本。
- 有限接受原始UTXO/手续费，不采ADA-only盈利+已知validator出现作为完整2DEX/全资产循环证明。
- 200样本未检出不等于全链0；deposit/mint/collateral/owner与完整失败成本缺证，strict总量/日净/可达/成本覆盖比UNKNOWN。
- 低成本待命仅建议待一级裁决，完成后接Neo广覆盖，不导入通用检测/网络采集代码。
- 证据：CARDANO/HIGH/T2_ACCEPTED_RESULT.json、T2-RAW3-VERIFY.json、T2-VERIFY.log。
