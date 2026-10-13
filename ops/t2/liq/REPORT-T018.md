[DONE] T-018 C032 代码与回归用例交付

- 按 C032 及补充要求完成候选 transport/runner/controller 修改、回归用例与 stage manifest SHA 登记；详情及旧→新 SHA 见 `ops/c2/liq/REPORT-C032.md`。
- 覆盖 403/JSON-RPC 错误诊断、连接空闲/peer-closed 重建、单次发送约束和 golden fixture armed_seq 队列截断。
- pytest 未运行：本派单明确要求不运行。未部署、未连 feed、未签名、未发送；accepted immutable runner SHA `99f9b550…` 保持不变。
