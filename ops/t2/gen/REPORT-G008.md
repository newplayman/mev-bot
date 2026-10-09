[BLOCKED] G-008 open discovery 修复完成；目标 12h 观测等待新进程启动。

## 1. 修订摘要与边界
- **Discovery 修复**：默认 URL 严格增加 `orderStatus=open`（保留 chainId=4663, orderType=Dutch_V3, limit=50），禁止 cursor/假排序；修正 mixed-status newest-50 页里 open 单可能被大量 filled 项挤出的范围缺口。旧 raw 后续有真实 open 状态变化，不认定 API 长期静态或必为缓存。
- **状态跟踪保持**：已知 hash poll query 保持 `orderHash={hash}&chainId=4663`，不带 open 过滤，防止 filled/cancelled/expired 终端状态丢失；API status 仍非证明，需 block head 判定。
- **响应头与时延**：白名单严格仅保留 `Date`, `Age`, `ETag`, `Cache-Control`；剔除所有 cookie/token/敏感头；记录 `response_time_ms` 与原始 body sha256 链接。
- **字段口径限制**：当前 `response_time_ms` 在 body read 前采样，应解释为响应头到达近似/TTFB，不能当完整body耗时；event的`order_scope_type`按实际`query_filter`/`orderHash`区分，known-hash跟踪不代表open universe页覆盖。两项仅metadata解释，不影响离线验收。
- **Scope 与 Coverage 分离**：scope 严格限定为最新 open 单页（<=50）；满 50、更早 open、未采集全集明确标记 `UNKNOWN`；与有效时间网络观测 coverage 分开核算。
- **进程状态**：PID 43798 持续运行中（只读 diagnostic，未热加载本次修复，不计入未来 12h 真正 open 观测）；不杀不启任何进程，待二级决策。

## 2. 离线测试实测输出
- **独立复核命令**：`PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -p no:cacheprovider tests/test_gen_g008_uniswapx_collect.py tests/test_gen_g008_route_quote_fill.py -q`
- **独立实际输出**：`56 passed in 2.48s`；覆盖 open query、known-hash terminal 跟踪、安全头白名单、单页 UNKNOWN scope、public 资格与 quote/fill 逻辑。
- 旧 mixed-status diagnostic PID 43798 未热加载修复且不计目标 12h；二级核准后在独立 run 用 `orderStatus=open` 采集。目标 12h 尚未开始。

## 3. 任务文件与哈希
- `tools/onchain_research/gen_g008_uniswapx_collect.py` (SHA256: 2ce633efe7c144ef8181d9532509c32b66202233dfe4be2b79d6b4103c600dc8)
- `tests/test_gen_g008_uniswapx_collect.py` (SHA256: d28174afc0febd3e2bcc4cd45dd6d4d9cf8230dafbc82f36640b67677995db5d)
- `ops/t2/gen/REPORT-G008.md`
