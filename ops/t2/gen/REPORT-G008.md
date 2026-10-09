[REVISED-DIAGNOSTIC-PENDING] G-008 采集最小修订：默认 discovery 补充 orderStatus=open，响应头白名单与 scope 边界修正。

## 1. 修订摘要与边界
- **Discovery 修复**：默认 URL 严格增加 `orderStatus=open`（保留 chainId=4663, orderType=Dutch_V3, limit=50），禁止 cursor/假排序；解决原 50 条同 hash filled 轮询假象。
- **状态跟踪保持**：已知 hash poll query 保持 `orderHash={hash}&chainId=4663`，不带 open 过滤，防止 filled/cancelled/expired 终端状态丢失；API status 仍非证明，需 block head 判定。
- **响应头与时延**：白名单严格仅保留 `Date`, `Age`, `ETag`, `Cache-Control`；剔除所有 cookie/token/敏感头；记录 `response_time_ms` 与原始 body sha256 链接。
- **Scope 与 Coverage 分离**：scope 严格限定为最新 open 单页（<=50）；满 50、更早 open、未采集全集明确标记 `UNKNOWN`；与有效时间网络观测 coverage 分开核算。
- **进程状态**：PID 43798 持续运行中（只读 diagnostic，未热加载本次修复，不计入未来 12h 真正 open 观测）；不杀不启任何进程，待二级决策。

## 2. 离线测试实测输出
- **测试命令**：`pytest -q tests/test_gen_g008_uniswapx_collect.py tests/test_gen_g008_route_quote_fill.py tests/test_gen_rh_rpc_pool.py`
- **实际输出**：`84 passed in 22.68s`（覆盖 open query 严格性、安全头白名单与敏感头剔除、scope UNKNOWN、filled 仅验 receipt 不报价、public 资格等）。

## 3. 任务文件与哈希
- `tools/onchain_research/gen_g008_uniswapx_collect.py` (SHA256: 2ce633efe7c144ef8181d9532509c32b66202233dfe4be2b79d6b4103c600dc8)
- `tests/test_gen_g008_uniswapx_collect.py` (SHA256: d28174afc0febd3e2bcc4cd45dd6d4d9cf8230dafbc82f36640b67677995db5d)
- `ops/t2/gen/REPORT-G008.md`
