# R044G 后续采集与归因计划

## 采集门槛

一级验收 `tools/r044g_fork_diagnostics.py` 后，将config复制到Ohio研究目录；保持冻结 watchlist SHA 不变、每个采集 run 新目录且只运行一次。`execute=true` 才发请求。collector先取chainId/syncing/head，然后全部池查询固定该head；任何HTTP超时/非2xx/429、非法JSON、错/重/缺ID、result/error双缺或双有即停止且 coverage UNKNOWN，不重试。请求cap 2,048，429批上限50，并发8；预算超限裁断并 coverage UNKNOWN。

## 输出字段和聚类

只纳入20-byte `is_v3=true && is_v4=false`池；factory()返回必须是规范非零20-byte ABI地址才进入factory地址维度。slot0、globalState以状态+返回byte长度/word数分组，不解释字段偏移；每池eth_getCode记录runtime Ethereum Keccak-256，不是NIST SHA3。empty code保留独立状态。聚类键为factory结果、slot0形状、globalState形状、pool runtime-code Keccak；任意缺失状态成为UNKNOWN维度，不凭factory同值认官方协议。

## 与E/C/D交集

1. E `tri_incomplete_rows.csv`按精确pool地址拆cycle pools，保留block/reason/row id；E `pool_associations.csv`只作汇总核对。
2. C使用最终root `candidate_universe.json`/`signals.json`及pool mapping；D使用root review的`reason_buckets.csv`、`no_signal_reasons.csv`、`hit_fn_economic_closure.csv`。先用tx hash确定636 signal-no-order与123 no-signal的互斥集合，再回连pool集合；不以邻近区块/同池单独认因果。
3. 输出每cluster的watchlist池数、E出现次数/精确池数、636及759集合各自pool/tx交集，逐档分母、比率、差值、DEGENERATE标记；另报跨类去重pool union与UNKNOWN。次数、pool、tx分母分开。
4. 只有地址、区块/窗口、运行时初始化调用证据全匹配才可记支持关联；没有历史状态/上游调用语义/因果桥时根因UNKNOWN，源修复上限为ASSUMPTION_UPPER_BOUND，不报实际可补比例。

## 最小修复决策树

先取E失败池在相同固定head的factory/slot0/globalState/code与Multicall3 `aggregate3` 原始响应；确认pool selector、调用索引、success word和完整returnData。若6-word slot0 success=true，则保持当前`>=64`读取门槛，仅修正可证实的聚合解码/索引或错误标注；若success=false，保留原revert bytes并单独归因，不能按布局接受；若外层aggregate3 malformed，则只加边界/规范bool/offset校验和raw诊断；若重现不了，结论UNKNOWN、不改engine。
