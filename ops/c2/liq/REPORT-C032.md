[DONE] C032：route_send 诊断、空闲/失效连接重建、armed_seq 队列截断

- 发送失败 UNKNOWN 增加 `error_type/http_status/response_body_head/elapsed_ms/connection_reused/socket_age_s`；响应体最多 512 B，屏蔽 raw-hex、认证字段和原请求，保持 fail-closed、单次发送。
- R011 对 HTTP ≥400、`GateError from None`、JSON-RPC error 与通用连接异常保留上述诊断；默认空闲阈值 15 s。发送前检测 socket 错误、EOF/可读关闭及无法安全探测的状态，先换连接再发；非发送读请求不变。
- 选择方案 b：ARM 后按 `armed_seq` 原子清空积压，只记一行 `PRE_ARM_DRAIN count=N`；只接受 `seq > armed_seq`。原 armed/50 ms/seqdiff 闸门保留。
- 候选文件 SHA（旧 → 新）：
  - `scripts/liq_wsnet/r011_send_prepare.py`：`cc904c3e7ce62e1a52349ee8ea41b1acc8e995434c3bd5fc54ca74d0102f971b` → `2d8a3f4d187cc7863ae86aa72b782477fab690c9d6141eec35f8d2edfaa58d28`（候选 transport）
  - `scripts/liq_wsnet/r028_trigger_runner.py`：`ea4f036d4bacb323ba3ebc4decfe28c4c4a548a515cc49c22102ab6f5732691f` → `023dd5527cbec7083bcb83b42475204f4e002bce974050158d4cad44191c77b7`（候选 runner；accepted immutable `99f9b55042f9e6a3a1f4afb604cddc7bc5c275f6beecd1b9da4f5faed93b25ef` 未改）
  - `ops/c2/liq/c020_controller.py`：`200e74e89c85a07259e10ed73c2139fcd5e4c073a5ff508b6c4b079552ecc4cf` → `539164dc95f981498cdfe723ab412430466168381153e8737e10cdae07aa8668`
  - `tests/test_r011_send_prepare.py`：`a58b58fd146cb67265f5cd0b1445c26562a6268f4e1743ac803bad946365c643` → `1067de36775dc2d2164499f28ed0314490f1d00a65d7d18b797cd8adfed4ba1e`
  - `tests/test_r028_trigger_runner.py`：`b4c92dd352af34c3bde41d401560a5b358d8748d8eb6322503f50686d178c9d3` → `c381906eed8b9ce7ab0207aac9477eae6ae3dba12e7095e42e05ef6863f1ff3f`
  - `ops/c2/liq/tests/test_c020_production_e2e.py`：`8f76e7fb3c25a220152544b7e926223775991952b2ab64f197061ff2fc936a0b` → `643e204d03e04b09126a85c3d9dd68cbaac03bafce47e62d9a2329eb66280939`
  - `ops/c2/liq/c020-stage-manifest.json`：`88f52d5b5aa91099b608a96b526c7b21f63cd6e8499dce6307c9a3b7fa629697` → `70d779128cb5792aef01a06393afe515eea10469c392128b15b4d08a1c67a3ce`（最终 manifest 同步登记 transport 与测试 SHA）（登记候选 SHA，保留 accepted runner SHA）
- 新增回归覆盖：403 正文与 redaction、HTTP 200 JSON-RPC error、`RemoteDisconnected`、空闲重建只发送一次、阈值内 peer-closed 重建且只向新连接发送一次、真实 C024 golden fixture 在 arm 前 drain/arm 后新 seq 可读。
- pytest：**未运行**（本派单明确禁止运行）；无 pytest 尾行可报告。
- 本任务未运行生产入口、未部署、未连 feed、未签名、未发送。候选变更待 c2 验收/一级审；不改变 accepted immutable runner 或发送授权。
