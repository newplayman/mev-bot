[DONE] G-008 open-filter 12h 观测已启动；有效覆盖仍待累计满 12h。

## 1. 修订摘要与边界
- **Discovery 修复**：默认 URL 严格增加 `orderStatus=open`（保留 chainId=4663, orderType=Dutch_V3, limit=50），禁止 cursor/假排序；修正 mixed-status newest-50 页里 open 单可能被大量 filled 项挤出的范围缺口。旧 raw 后续有真实 open 状态变化，不认定 API 长期静态或必为缓存。
- **状态跟踪保持**：已知 hash poll query 保持 `orderHash={hash}&chainId=4663`，不带 open 过滤，防止 filled/cancelled/expired 终端状态丢失；API status 仍非证明，需 block head 判定。
- **响应头与时延**：白名单严格仅保留 `Date`, `Age`, `ETag`, `Cache-Control`；剔除所有 cookie/token/敏感头；记录 `response_time_ms` 与原始 body sha256 链接。
- **字段口径限制**：当前 `response_time_ms` 在 body read 前采样，应解释为响应头到达近似/TTFB，不能当完整body耗时；event的`order_scope_type`按实际`query_filter`/`orderHash`区分，known-hash跟踪不代表open universe页覆盖。两项仅metadata解释，不影响离线验收。
- **Scope 与 Coverage 分离**：scope 严格限定为最新 open 单页（<=50）；满 50、更早 open、未采集全集明确标记 `UNKNOWN`；与有效时间网络观测 coverage 分开核算。
- **旧进程收尾**：旧 mixed-status diagnostic PID 43798 在 2026-10-09T14:45:46Z 经核身份后 SIGTERM 并确认退出；原始数据保留，不计新run目标覆盖。最终 checkpoint：461 polls / 440 HTTP200 / 21 HTTP500 / 0 HTTP429；valid 899.346s / wall 968.481s，58 unique orders。
- **新run启动**：PID 49838，start `2026-10-09T14:45:55Z`，deadline `2026-10-10T02:45:55Z`，独立目录 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g008/open_filtered_12h_20261009T1445Z`；CLI使用`--duration-seconds 43200 --deadline-utc 2026-10-10T02:45:55Z --quote-fill-hook --max-gap-seconds 10`，未启Alchemy fallback。确认仅一个G008 collector。
- **首样例**：首个raw `raw_20261009T144557_903Z_200_e031acd7d2.json` SHA256 `e031acd7d2a0a13081112896146071e885399a95d98315a55efcd0d0e1817b10`，body为`{"orders":[]}`；5 polls全HTTP200、0错误；checkpoint `14:46:03.483Z` query_filter含`orderStatus=open`，scope latest_page_count=0、full universe UNKNOWN，valid 4.533s / wall 5.581s。空页是有效观察，不代表机会为零。
- **空页响应头限制**：headers仅随订单event写出；空页无order events，raw只保留body、checkpoint未保留headers。因此当前Date/Age/ETag/Cache-Control无持久证据，cache freshness UNKNOWN；已获二级指令不为此低影响metadata缺口重启。
- **首个非空open-filter样例**：2026-10-09T14:47:10Z raw `raw_20261009T144710_466Z_200_dc87774a0f.json` 含order `0x88f15e…bb9590`，event query_filter为open/4663/Dutch_V3/limit50，Date header `Fri, 09 Oct 2026 14:47:11 GMT`；Age/ETag/Cache-Control未返回。该单先后在head 84238066/84238086处仍属exclusive（decay 84238103），随后known-hash query无open filter发现filled，receipt Fill proven且filler匹配exclusive filler；不是public competition。
- **覆盖解释**：首个空页是有效HTTP200采集；订单样本出现后，open filtered页面与known-hash terminal状态跟踪均有raw/event。单页旧单、更多open订单及未返回范围继续UNKNOWN；Date/Age缓存新鲜度证据不全时也保持UNKNOWN。

## 2. 离线测试实测输出
- **独立复核命令**：`PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -p no:cacheprovider tests/test_gen_g008_uniswapx_collect.py tests/test_gen_g008_route_quote_fill.py -q`
- **独立实际输出**：`56 passed in 2.48s`；覆盖 open query、known-hash terminal 跟踪、安全头白名单、单页 UNKNOWN scope、public 资格与 quote/fill 逻辑。
- 旧 mixed-status diagnostic PID 43798 未热加载修复且不计目标 12h；二级核准后在独立 run 用 `orderStatus=open` 采集。目标 12h 尚未开始。

## 3. 任务文件与哈希
- `tools/onchain_research/gen_g008_uniswapx_collect.py` (SHA256: 2ce633efe7c144ef8181d9532509c32b66202233dfe4be2b79d6b4103c600dc8)
- `tests/test_gen_g008_uniswapx_collect.py` (SHA256: d28174afc0febd3e2bcc4cd45dd6d4d9cf8230dafbc82f36640b67677995db5d)
- `ops/t2/gen/REPORT-G008.md`
