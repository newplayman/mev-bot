[DONE] R045u 两轮部分接受；候选ebe2d287；0 RPC/0交易。
根复跑8 passed in 0.19s；两次生产全量四产物SHA均与冻结交付一致，raw3完整Transfer净额/gas独立复算。
333唯一tx/872事件与T差值0；315/333与已列Swap topic共现，仅关联。
325/333日志净零，3/333 both（token各+1 raw单位），5/333 UNKNOWN（4-topic或坏Transfer形态）。
原330净零撤回；canonical Transfer坏格式不再静默删账，根反例3inbound-only→3UNKNOWN。
未知tx的CSV零值为占位，CORRUPT_TRANSFER_UNKNOWN不是零流量；不得据此统计净收益。
tx.to：313 no-Transfer/9 both/4 netzero/2 outbound-only/5 UNKNOWN；tx.to身份不等于套利执行者。
188对手地址，103 registry pool候选重合；190token，145 registry token重合，无primary部署证明。
333tx累计gas 7304208752454000 wei；与token raw隔离，无USD净利/余额/trace结论。
已测success/failed、坏logidentity、不同to/gas及冲突payload隔离；fixture与真实产物分开。
限制：gasPrice回退仍存在；零/负/非canonical数值及所有receipt变体不宣称普遍fail-closed。
限制：根反例测试依赖外置固定fixture文件；缺失会失败，未做可移植内嵌重构。
两轮后部分合入事实，官方ABI/余额变化/税/rebase/内部原生转账/经济意图UNKNOWN，不做第三审。
