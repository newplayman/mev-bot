# t2-base 免费 RPC 用量台账

| 日期 UTC | 服务商 | 调用数或 CU | 估算占免费额度百分比 | 限速/告警与备注 |
|---|---|---|---|---|
| 2026-10-08 | Alchemy（Base/配置 OP alias，账号级合并） | 281–299 请求；按官方方法表估算 6,592–7,258 CU | 账户既有用量未知，无法给真实占比；公布免费月额度 30M CU | 首轮每端点 0.5 RPS；包含二级 2 请求抽核；T-003 17 请求去重不明、额外 span11 高度调用不明，保留区间；来源 RPC_SUMMARY_T001_T003.json |
| 2026-10-08 | 公共 Base/OP HTTP | 已确认 3 请求；T-001 另有 8–10 次诊断尝试，重叠边界按汇总说明 | 未知（无确认配额） | 403/连接错误，本环境未获可用能力；不计入 Alchemy CU |
| 2026-10-08 | Base 官方 Flashblocks raw WS | 1 次有界只读握手尝试，未收到首帧；不是 JSON-RPC 请求 | 未知 | ConnectionClosedError；5 秒 open timeout，最多 4096 字节；未发 eth_subscribe |
| 2026-10-08 snapshot cutoff 17:08:26 UTC | Canonical shared ledger (Base; T-005 cutoff snapshot) | 175 unique `begin` attempts: public RPC 160, Alchemy 4, REST 5, WS 6; Alchemy method CU estimate 30 CU; method-weighted total known estimate 4,752 CU (含 public attempts，非 Alchemy 账单)，REST/WS method CU unknown | Alchemy 本快照占公开月额度 0.0001%；账户基线仍 unknown，不等价真实账户占比 | 唯一来源 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests.jsonl`；截至 2026-10-08T17:08:26Z 读取 88,298 bytes/175 begin；OP 0；Alchemy fallback reason `all_public_failed` 3 次。T-003b/c 仍追加，快照之后可能增长。详情 `/Volumes/My Passport/Local-Migrations/base-research-data/T-005/rpc_usage_summary.json`。旧 `T-005/rpc_usage.json/jsonl` 未合并。 |
