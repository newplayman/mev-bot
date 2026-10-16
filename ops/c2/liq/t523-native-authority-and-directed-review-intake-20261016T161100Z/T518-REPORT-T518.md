[DONE] T518

## 结果

冻结候选：`candidate-r4-native-authority-t518-20261016T155753Z-v3`

T506 v4 基线 SHA `c1f1c8a51efea75cc78cd9585a1868e041e850f56a6827b44a09ff933f964d89` / 38 entries；T518 source manifest SHA `0f62f367b6a67f5070127bd030797f78024204f36fe6ddfba77dec255213853e` / 48 entries。对照结果只有 `arb_runtime_adapter.py` 与原 R4 测试文件两个继承文件变化；新增 8 项定向测试和真实账本/六项原依赖副本。冻结 native、early_smoke、R2 sender、bridge、runtime、create/rebuild pins 均保持原 SHA。

T516 复现指出旧 R4 平行 parser 因要求 `net_loss` 必须是 bool 而拒绝真实 seq2/10；原事件缺省该字段。新适配器现在先调用冻结 `NativeWeiLedger._load()`，资金状态只从该结果映射；缺省字段遵循冻结语义。事件遍历只核 reservation identity/nonce 去重，attempt counts 仍由 `verify_attempt_history()` 核。

真实 11 行 ledger 副本 SHA `b1a090720174fb1b90ad14b037f78b94d66cb78bfe28be4843be5278f3b5d41a`。冻结 parser 实得 `next_nonce=320`、累计 `70810646466000 wei`、10/16 日费与 rollback `665544816000 wei`、pending 0、unknown false、连续回滚 1；两条旧 `not_submitted` 记录可读。proof 仍覆盖 nonce 318、日期 10/15，nonce 320 current proof 检查拒绝。

## 验证

- T506 继承的 48 项历史测试和 8 项 T518 新增测试：`56 tests, OK`，exit 0。原 T506 run-006 stdout/exit/egress 原字节副本保留在 `raw-tests/T506-run-006/`。
- T518 原始输出：`raw-tests/t518-regression-v8.stdout` SHA `3cffb272ca8cc79b6906ef815e65744baeeb8e4d0cada836683dc73a80473b89`；stderr 为空；exit 0；egress SHA `2c15548b257fe8137dc7ef168c96f0538ba37b59bdf8fea0bc4b741db83c02ee`，外部尝试 0、仅数值 127.0.0.1 socket 6 次；峰值 RSS 63,537,152 bytes。
- 新增正负例覆盖：真实原件 SHA/11 行、冻结结果逐项映射、legacy not_submitted、proof320 缺失、永久 artifact 缺失/篡改、attempt_count 来源、native pending/unknown 阻止 extension 导入、extension 只叠加 arb。
- T506 run-006 原始结果为 48/48、exit 0、external egress 0，未修改；T518 首两次测试启动器/夹具目录修正及中间回归输出均留在 OUT 中并由总 manifest 收录。

## 状态

`NOT_READY`。生产 seq5/seq8 绝对依赖在本机 6/6 缺失；测试路径映射明确只用于副本。current proof320、生产 attempt-history/source hash、6h、POSTHOC、完整 A 审及生产 readonly 仍未具备。完整非作者/一级 A 审未执行；T512/T514 对旧 T506 源的结论不适用于 T518。详见 [LIMITATIONS.md](LIMITATIONS.md) 与 [CALL-GRAPH.md](CALL-GRAPH.md)。

## 交付

- [candidate source manifest](candidate-r4-native-authority-t518-20261016T155753Z-v3/SOURCE-MANIFEST.json)
- [逐文件代码差异](DIFF-T506-to-T518.patch)
- [完整 OUT manifest](OUT-MANIFEST.json)
- [差量说明](DELTA.md)
- [CALL-GRAPH](CALL-GRAPH.md)
- [LIMITATIONS](LIMITATIONS.md)
