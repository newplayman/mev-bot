[ESCALATE] Discovery query excluded open status; current run is diagnostic only

- Official primary API contract: [UniswapX Orders API OpenAPI](https://github.com/Uniswap/uniswapx-service/blob/main/swagger.json) states `/orders` accepts `orderStatus`, returns one newest `createdAt`-descending page of at most 50, and has no pagination; `cursor` is invalid. The status parameter is described as a comma-separated filter.
- Official implementation README: [UniswapX service README](https://github.com/Uniswap/uniswapx-service/blob/main/README.md) identifies `GET /orders` as filler feed, explains open status filtering, and notes API status can lag chain Fill.
- Current candidate code default query in `tools/onchain_research/gen_g008_uniswapx_collect.py` omits `orderStatus=open`, requesting `chainId=4663&limit=50&orderType=Dutch_V3`.
- Existing run PID 43798 is a diagnostic run only; it remains untouched pending parent instruction. It does not count toward the target 12h open competition observation.
- At checkpoint `2026-10-09T14:33:29.413Z`: 107 polls, 104×HTTP200, 3×HTTP500, 0×429, 50 unique orders; valid coverage 220.879/231.543 seconds.
- All 104 successful response bodies still return the same 50 order hashes, all status `filled`; 5,200 observed rows are repeated snapshots, not independent fills or open-order coverage.
- Bodies expose only `orders`, with no cursor/page metadata. Response headers are not persisted by the collector, so CDN freshness (`Date`, `Age`, `ETag`, `Cache-Control`) remains UNKNOWN; repeated body SHA alone cannot identify a cache cause.
- Scope defect and minimal `orderStatus=open` discovery repair were sent to parent for AGY execution; do not patch code here while AGY session 54067 is active.
- Repaired run must preserve total Orders API cap≤4 rps, discovery≤1, known-hash poll≤2, shared RPC endpoint pacing/429 cooldown, raw-body retention, actual receipt Fill proof, and explicit one-page/open-only coverage bounds.
- No extra API/RPC probes were issued for this diagnosis.
- Later response bodies changed, so repeated initial SHA did not establish a persistent cache. At `2026-10-09T14:35:46Z`, raw `raw_20261009T143546_258Z_200_af499f63a7.json` showed a new API-open order `0xad8820…6142be` created at 14:35:45Z; its nonzero exclusive filler and decay block 84231360 kept it `EXCLUSIVE_WINDOW` at pinned head 84231348.
- About four seconds later the same order appeared filled; `fills.jsonl` contains a receipt-proven Fill. This is an exclusive-window terminal sample, not public competition. HTTP response headers remain unpersisted; CDN cache age stays UNKNOWN.
- Scope defect remains: discovery did not request `orderStatus=open`; an open order can be missed in a newest-50 mixed-status page, and the run cannot claim complete open-order coverage.
