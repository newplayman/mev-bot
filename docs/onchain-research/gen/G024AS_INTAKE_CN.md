# G024AS：G024AK 历史调用冻结证据

- 离线可重跑：`python3 tools/onchain_research/gen_g024as_intake.py`；不发 HTTP/RPC/CLI 网络请求。
- 输入仅为外置盘冻结的 G024AK、已接受 G024AB 与 G024AI provenance；结果在 `gen/g024as/out/`。
- `requestledger.json` 保留每个 attempt 的 dispatch/post、HTTP/RPC 错误、原 body SHA/JSON-RPC id 与绑定状态。
- 失败尝试、无配对、重复 id、3xx、429 均显式列出；预算按 dispatch 尝试和未配对 post 计入 300 cap。
- UTC dispatch 最小间隔按全 task 排序的原始 UTC 时间计算；时间缺失或无时区时为 UNKNOWN。
- 1 rps 判定要求相邻 dispatch 间隔均不少于 1 秒；低于 1 秒为不满足。
- 12 候选由 G024AB 原始 50 receipt 的 V2/V3 严格 Swap shape 和地址频数重算，频次降序、地址升序。
- 每行候选与 G024AK emitters 索引核对频数、地址及 receipt SHA/block/tx/logIndex 锚；不一致列为 EXCLUDE。
- 事件锚含原 receipt SHA 与其 G024AB RPC body/id/SHA；AK 实际响应保留 raw body 定位、id、SHA。
- G024AK dispatch 没有 eth_call params；响应不能绑定 selector/emitter，code/metadata/state 语义均 UNKNOWN。
- historical block 响应是该 block post-state，不代表目标交易前状态；不得据此认定部署或可执行报价。
- G015、净结果、基础设施及可执行路线均 UNKNOWN；本 intake 不代理父级最终验收。
- 测试：`pytest -q -p no:cacheprovider tests/test_gen_g024as_intake.py`。
