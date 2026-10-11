# G024Z Horizen EON

- 原窗口：本轮未建立；chainId/latest timestamp 均 UNKNOWN，未扫描 Swap logs。
- 端点证据：`eon-rpc.horizenlabs.io/ethv1` 的 TLS 握手 EOF；`public.1rpc.io/horizen-eon` 读取超时。只证明所试端点当时失败。
- 端点与 chainId 预期：免费端点文档列 chainId 7332、原生 ZEN；本轮未实证 chainId/原生精度。
- 累计账本：3 个唯一请求（3 dispatched、3 post/error ledger 事件对，共 6 行）；HTTP 状态未返回，raw body/SHA 缺失。
- 覆盖、候选、窗口、receipt、费用、route、net profit、infra、bot count：UNKNOWN；无候选证据，不追 full blocks；G015 未定档。
- 快照 freshness、时钟同步：UNKNOWN；无可比较快照。
- 审计数据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024z/ledger/eon.jsonl`；实际 stdout `actualstdout.json`、`actualstdout-recovery.json`。
- 公共端点参考：<https://eon-rpc.horizenlabs.io/ethv1>，<https://public.1rpc.io/horizen-eon>。
