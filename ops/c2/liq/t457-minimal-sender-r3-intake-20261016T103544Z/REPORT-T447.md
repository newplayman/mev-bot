[DONE] R3 离线增量候选交付；桥绑定 PENDING，生产 NOT_READY

任务范围：T1J 10:08 指定的新 R3 窄单（档 2 第 1 次），在 T434 已接受的 R2 组件基础上仅交付 native rebase、T446 bridge fail-closed 接口准备、生产提交调用图核验。不做生产应用或发送。

## 结果

- R2 基线：T434 候选目录 `wt-liq-t434-minimal-sender-r2-20261016T092930Z/evidence-20261016T092930Z/candidate-20261016T093200Z`，根验摘要 `6625f3bcf09326db5d1b27b58efae7bd778cd8c8462a43b6f7068cf6e111da54`。工作树 HEAD 为 `ae3dfac60bfcae8eb2e7e0a443250a6d94773dc4`。
- 代码差异仅两项：`arb_candidate.py` native module pin 更新为 T273 SHA；`base/native_wei.py` 换成 T273 原字节。`arb_runtime_adapter.py`、`sender_primitive.py`、冻结 `base/r2_sender.py` 与 R2 基线 SHA 一致。逐文件 patch 见 `R2-NARROW-DIFF.patch`。
- T273 native module SHA `25c5a577c7b45b20990cbc6540af9e2912468682836b2b7cf41bf37cc703c302`。原生五行 UNKNOWN 输入拒绝；隔离副本追加 `not_submitted` 后六行可读，nonce 319、累计值 70,145,101,650,000 wei 不变。原生原测试源与 9/12 子集原始输出、六行副本 SHA 见 `NATIVE-COMPATIBILITY.md`。未在生产 ledger、生产 lock 上读写或重建。
- T446 交付目录在收尾检查时仍为空；缺 `BRIDGE-INTERFACE.json`、冻结桥代码与 manifest。真实 calldata SHA 覆盖为 0/2，明确 PENDING。只加入 fail-closed readiness check，未另写 ABI 编码器，未更改 amount/legs/minOut/minProfit/deadline/maxBlock，也不声称 sender 与 POSTHOC-lite 已共享 hash 绑定。若桥输入缺字段，待桥作者交付后按原样接入；不通过网上补值。
- 调用图结论：`ArbCoordinator.send_once` 默认分支真实构造 `official_submit_post` 并传入 `R2Submitter`，该函数不是死码；`post=None` direct branch 单独覆盖。假服务只绑定 127.0.0.1，两个提交分支均固定官方 URL/UA、8 秒 timeout、一次请求、无回退/重试。行号更正版在 `CALL-GRAPH-FINAL.md`；候选内初稿行号笔误保留，final 文件明确替代。
- 测试：R2 `test_arb_candidate.py` 16/16 与 `test_t434_runtime_adapter.py` 14/14（共 30/30）；R3 新增 6/6；T273 原生测试 9/9 子集。原始 stdout/stderr/exit-code 与 SHA 均保留在候选 `src/test-artifacts/`。早期 R3 迭代失败输出也保留，不以失败迭代冒充最终通过。测试签名密钥仅为合成值，0600 文件保留；不输出签名或 key 内容。

## 生产状态与未决项

**当前生产 NOT_READY，默认 readonly/live disabled。此交付不是生产授权。** 尚缺真实资金 schema、正式 USD/wei 帽与价格来源、真实 smoke、6 小时证据、POSTHOC 70% gate、完整 A 类独审、发送机只读证据、用户批次原文授权，以及 T446 对两条真实输入的 100% calldata SHA 绑定。JSON 中的授权声明不能替代用户本人本会话授权。同锁与伴生 schema 仍是待批提案；UNKNOWN ledger 状态未被消除。

未访问生产 RPC/feed、SSH、真实 key、生产锁或资金账本；未签发、未发送、未执行生产应用，也没有改 SMOKE/v31d、AGENTS 或冻结 r2_sender。T1J 指定的后续完整 A 类独审只应在 R3 整合后进行一次。

## 产物与工作区

完整文件 SHA-256 清单见 `MANIFEST-R3.json`（清单自文件列表中排除自身）。候选、测试原件、fixture 副本、原始 stdout/stderr/exit-code 和临时目录均位于本 evidence 根目录内；`mkdtemp` 输出保留。

另：工作区根出现未跟踪的 `T449-BRIDGE-CONTROL-NOTICE.json`，初始 clean 检查后出现，来源未知；本任务未读取、修改、移动或纳入候选/manifest。工作树 tracked diff 仍为空。
