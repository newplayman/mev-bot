# N-I Aptos Echelon 清算普查交付

## 判定

冻结窗口为 `[2026-09-11T11:23:28.735056Z, 2026-10-11T11:23:28.735056Z)`。结果保持 `DATA_BLOCKED_PARTIAL`：事件索引完整覆盖和历史部署世代都未证实，清算事件总数、成功 tx、实际清算人、top1 份额、principal/seized/reward 资产向量及 gross reward median 均为 `UNKNOWN`。已验证事件行数为 0 是证据下界，分母未知，不代表30日零清算。

当前 Aptos REST ABI 确认包 `0xc6bc659f1649553c1a3fa05d9727433dc03843baac29473c817d06d39e7621ba` 中 `scripts::liquidate`、`scripts::liquidate_fa` 是 entry 函数；`lending::liquidate`、`lending::liquidate_fa` 是 public 非 entry。`lending::LiquidateEvent` 当前字段含 `liquidator_addr`、`borrower_addr`、`repay_amount`、`seize_shares`、`liquidator_shares`、`liquidation_fee_coins`；principal 不作为 reward。

新增官方 Aptos GraphQL 查询按当前 scripts 两个 entry 名与完整窗口过滤，返回 0 行（raw response SHA `919316fab0aa2c8d42f10327fec862c6b7f2b07fbc168d388f6d585389e44fdc`）。该 user_transactions 路径不能观测 router 内部调用；类型无 `success` 字段，故未能按 REST by-version 核候选状态。尝试聚合总数时 schema 返回 `user_transactions_aggregate` 不存在。直接入口空结果不等于协议事件为零。

## 官方 SDK 与入口核验

官方 SDK Git tree 响应标识 commit `0c5a7ce857fdf23ac0480215635b19873908e403`；树中只有 src/ABI、client、docs 等目录。实取 `src/index.ts`、EchelonClient 文档和 `lending_scripts.ts` 未见事件或历史索引入口，内容为市场/账户 view 与 payload helpers。README 指向需 GitHub Packages 登录的 SDK 包；未安装、未登录。官方公开 docs 描述 `liquidate` 及 market 地址（网页搜索可读），直连 `.md` 的旧请求仍有 Cloudflare 403。当前 REST 模块响应不能还原窗口内升级线。

## 原始证据与请求边界

原始证据仅在外置目录 `.../20261011T112328Z/` 及其 `high/`。高档轮新增 13 个真实 HTTP 响应，合计 75,928 bytes，最大 38,569 bytes；6 个 GitHub 官方仓库/源码响应和 7 个 Aptos GraphQL 响应。响应体、完整请求体、状态、错误、时间、bytes、SHA 均见 `high/request_ledger.json`；逐响应校验 manifest 为 `high/raw_manifest.json`（ledger SHA `e7b62285e7626907270b8837056c2564246f0e20acb2af07a793f1460e30ce87`）。首轮 8 响应为 171,383 bytes；合计响应体 247,311 bytes，均低于 1 GiB 与每响应 8 MiB。高档轮有 1 个 GraphQL 上游 HTTP 408；按 10.2 秒延迟仅重试一次，返回 HTTP 429（匿名 IP 40,000 compute units/300秒限制），随后停止该路径。另有 2 个 HTTP 200 的 GraphQL schema validation error。总请求仍在限额内。

可独立核验的高档轮 SHA：SDK tree `f1652b22dec03c20fc588092c4792887a9353713202aebb45c357032b1238ae8`；SDK README `9198114932ffde30b1334e758d3392465091459d20577b7564c270e23ab6a183`；SDK client source `1c28d3db7de0fd74d126beecc1ef51ecc288e52066d156c67e406cee0ec6072c`；SDK docs `c5af3aba7f877bc4a4c2d3f31b6241b2f246eeef009650722ee3771d0154ff1b`；ABI `82eab3930cc50c85f2534cfa1370e541b60129cf2dbcb93aaf89d86bf25531f2`；窗口直接 entry 查询见上表；普通 GraphQL tx 样本 SHA `19eda70a03c7cf8245b084e3d9390a170fe1f62aa713f8d1146d9b5ffa53f845`，3 条时间均晚于 snapshot_end，不纳入 census。

原始 `event.csv` 仅含列头（时间/tx/event/actor/raw reward/币种/世代/source SHA），无验证事件。原始窗口、包/事件 ABI、旧 GraphQL deprecated 证据与首轮请求 SHA 仍见本目录 `RESULT.json`、外置 `raw_manifest_v2.json`、原 `request_ledger*.json`。数据缺口覆盖清单含 generation、完整事件源、成功状态、角色归因、窗口边界；UNKNOWN 未填为0。

## 实测测试及重启条件

执行命令：`python3 -B tools/onchain_research/ni_echelon_census.py --selftest`。实际 7 项输出：`test_pages_complete_chain: PASS`; `test_pages_duplicate_cannot_pass_complete: PASS`; `test_pages_missing_cannot_pass_complete: PASS`; `test_actor_identity_evidence: PASS`; `test_principal_distinct_from_reward: PASS`; `test_threshold_flips_at_0_60: PASS`; `test_incomplete_coverage_is_data_blocked: PASS`。这些离线构造用例不替代 raw 或真实 ABI decoder 验证。

RESULT 谓词由 coverage/event_count/liquidator_count/top1 变量计算。只有免费源能覆盖完整30天、所有部署世代并证明成功 tx、事件排序/去重及真实角色后，才判候选；判据仍需 event_count>0、liquidator≥3、top1<0.60。完整窗口若任何数值判据失败则放弃；分母近零或样本过小须标 `DEGENERATE` 并排除总判。当前这些清算指标分母未知，不能计算，须在取得完整事件源后重启。

源基线 `272d44c643d1d6ddf00eabc4217453a380cf4b52`；本轮采集开始前 source commit `fedeb5e25602121a3416fbf18df04e87a86dd9b8`；分支 `nevm/ni-echelon`。交付文件SHA与最终 commit/status 由收尾命令记录。未推送。
