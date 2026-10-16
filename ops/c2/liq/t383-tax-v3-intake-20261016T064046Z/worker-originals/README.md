# T377 历史税证据闭环

范围只包括 T373 已有 27 组原始 RPC 与两笔成功历史样本；第三笔回滚排除。
权威逐样本结果见 `analysis/final_audit_v8.json`，原始字节与采集账本均保留。
两个成功样本的贷款、两腿 transfer、还款、持有人余额差和 `ArbExecutedN` 已互相核对。
仅能说这两笔、三个 token 的实际转移未观察到扣税；全局税率与策略净收益仍为 UNKNOWN。
139 项中 136 项仍未测，全部生产资格为 false；没有改生产注册表。
安全 collector 只允许显式启用经 SSH 到 d3-111-claude 的 127.0.0.1:8547 只读请求。
本轮共保存 15 个逻辑请求、131061 原始字节；含失败健康请求，低于 128 / 64 MiB 上限。
AMDROOT 与本地 ROOT 的文件 SHA、大小见各自 `MANIFEST.json` / `analysis/amd_manifest.json`。
执行、失败与修正记录在 `commands/*.jsonl`；远端安全合同测试最终 13 项通过。
