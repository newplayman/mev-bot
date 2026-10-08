# Feed 状态镜像连续刷新 API

## 状态所有权

`CanonicalMirror` 只持有已证实的 parent-state `MirrorDb`。调用 `confirmed()` 会在 coordinator 无效时返回错误；预测时调用 `prediction_branch()` 得到同锚 clone，其中 EVM commit、overlay 和新读请求都不会写回 confirmed mirror。可以调用 `merge_prediction_read_set(&branch)`，只并入锚相同的 read-set 请求，不并入预测值或写入。若分支不是当前 confirmed anchor，整个合并被拒绝。

`begin_advance(next_anchor, observed_parent_hash)` 要求新块高度严格为当前高度 + 1、观察到的 parent hash 等于当前 hash、epoch 不变。任一失败都会锁存 invalid reason；之后 fork、advance、merge、install 都会失败。调用方应丢弃并从新 parent 锚点重建 `CanonicalMirror`。新会话从空 `MirrorDb` 开始，任何旧账户、代码、storage、pool 值均不跨锚复制。

## read-set 刷新

刷新请求是当前 confirmed mirror 的累计 `read_set`，请求字段只包含此前实际访问过的字段；已预取但从未读取的字段不自动扩大 read-set，也不会被当作已经刷新。每次成功刷新字段会在新 DB 中保留对应 read-set，因此连续多块推进仍会重新刷新同一依赖，即使中间块没有再次读取它。

调用方用 `CanonicalRefreshSession.required_requests()` 建立刷新计划，逐条调用 `apply_refresh(PrefetchDone)`。响应的 request、anchor、epoch、phase、source 仍由 `MirrorDb::apply_prefetch` 严格检查。只刷新一部分时 `complete()==false`，`into_refreshed_db()` 拒绝。完全覆盖时 `complete()==true` 仅表示“先前观察到的 EVM read-set 已重新取值”；它不代表完整地址空间、未观察 slot、Nitro 系统状态或资格门完整。`system_state_known()` 和 `execution_ready()` 固定为 false，调用者不得据此宣称 predictor qualified。

`plan_for_refresh(&session)` 将账户/code/storage/BLOCKHASH 请求交给既有离线 RPC plan，并将 `MissingField::Pool` 单列为 `pool_log_requests`。`complete_mirror` 永远为 false。池日志只可按确切 pool key 产生池字段，不可用于账户存在性或任意 EVM storage；池字段来源标 `BlockEndLogs`，EVM读源由 Prefetch producer标 `RpcParentState`。B3 transition-plan 的 `locator_known=false` 不能映射成具体 storage slot；保持未知。

## 推荐调用顺序

1. 用 `CanonicalMirror::confirmed()` 获取 parent-state；从这里 fork prediction branch。
2. EVM 模拟触发 Missing 时，继续使用 parent-prefetch request/response 往返，未补齐前不跨过该执行读。
3. 一个 canonical 子块落定后，用其 header 构造 `next_anchor`，把子块观察到的 parent hash交给 `begin_advance`。
4. 按 `required_requests()` 刷新；RPC fields经 `plan_for_refresh`/`ingest`，池 fields使用独立的已验证 block-end logs。
5. 只有 `complete()` 且所有调用方自己的环境、前缀、ArbOS、系统状态与资格条件各自通过后，才可安装 read-set 镜像；本 crate 本身不提供 qualified 判据。`install_refreshed` 只保证连续链接与 read-set 完整，并不完成以上外部条件。

## 范围与未知项

刷新使用精确的上一读集合，不是差分状态复制，不是全量状态快照；本实现不证明 RPC trie proof，也不判定未见地址/slot不存在。落块中新发生但上一 read-set 未覆盖的状态，只有调用方后来实际读取并触发新请求才进入后续刷新集合。PredictionBranch 可由 `merge_prediction_read_set` 将分支实际访问过的请求并回同锚 confirmed read-set；只合并请求键，绝不提交分支预测值。系统交易及 Nitro 隐式状态另由 system-handling 实现负责；未知状态会让 `execution_ready()==false`。真实 feed/RPC/node 未运行，所有本地覆盖均是 fake/in-process tests。
