# [DONE] T-009 新三小时窗独立合同准备（草案待父准源与预飞）

## 1. 结论与判定汇总

- **任务状态**：Mac-only 离线合同准备器、对抗测试套件、候选规约草案与交付包构建完成。
- **候选准入判定**：`accepted: false`, `candidate: true`, `live_admissible: false`, `node_action_permitted: false`, `node_runs_count: 0`。
- **全局运行状态**：`STOP`。
- **解封阶段判定**：`unfreeze_round_status: "ROUND_3_NO_GO"`。
- **Feed 状态与归因**：
  - `feed_mode`: `DELAYED_FEED_ONLY`（事件锚点：`2026-10-09T00:16:00Z`，延迟 `500 ms`，数据来源归因为 `USER_REPORTED_NOT_INDEPENDENTLY_MEASURED`）。
  - `official_feed_restore_status`: `UNKNOWN`。
  - 本机 WS fresh 不证明抢块或恢复，真实早于 Fill 与净 EV 缺证保持 `UNKNOWN`。
  - 严禁与旧 86 min 历史窗口数据拼凑，新窗必须独立。
- **时间门与源码安全审计结果**：
  - 依赖基线 Commit：`781c0f8f5e3a00720fb91b7b6718aa68fd93ae2a`（仅作历史结构参考，严禁宣称准源）。
  - 准备器审计 `tools/chain_census/t009_nodeactivate_owner.py` 命中环境变量回拨模式：`Pattern 'CENSUS_CONTROLLED_CLOCK_EPOCH' (1 次)` 与 `Pattern 'os.environ.get(...CONTROLLED_CLOCK' (1 次)`。
  - 合同判定触发硬性拒验：`FORBIDDEN_ENVCLOCK_BACKDATING_DETECTED_IN_SOURCE`。
  - 本任务严守纪律，不修改已有 collector/owner/gate 源码，等待父树修复 envclock 后的新真实 commit。
- **两阶段执行与预飞证据判定**：
  - 当前无节点执行动作，无新鲜预飞凭据输入，预飞状态判定为 `NOT_RUN`，节点健康判定为 `UNKNOWN`（严禁捏造 FREE 或健康）。
  - 真实 P4 出现触发全局 STOP 且不恢复。

## 2. 证据路径与交付清单

交付目录位于外置盘：
`B/ops/t2/census/T009_shadowfill/newwindow_contract_agy1/`
（完整路径：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/newwindow_contract_agy1`）

交付产物清单：
1. `candidate_newwindow_contract.json`：离线候选合同规范草案（包含两阶段绑定规约、隔离要求、时间预算评估、Feed 归因）。
2. `candidate_source_manifest.json`：源码静态审计与 SHA256 清单。
3. `DELIVERY_MANIFEST.json`：交付清单与 Git/测试元数据。
4. `t009_newwindow_contract_bundle.tar.gz`：包含工具与测试的交付归档包（SHA256: `b66869d4f41edb3401f4ab0bc08caf92e915e94c7ae60167be00a3d9092ffeb3`）。
5. `tests.stdout.txt`：离线对抗测试完整标准输出。
6. `package/`：包含源码与测试用例的解压目录。

源码与测试路径（当前工作树）：
- 离线合同准备器：`tools/chain_census/t009_newwindow_contract_preparer.py`
- 交付包构建器：`tools/chain_census/build_newwindow_contract_delivery.py`
- 离线对抗测试：`tests/test_t009_newwindow_contract.py`

## 3. 数值计算与预算核算（杜绝形容词，拒绝模糊借时）

1. **持续影子窗时长指标**：
   - 最低连续 Durability 窗口要求：`10800.0 s`（整 3 小时）。
   - 预飞 Gate 准备预算：`180.0 s`。
   - 运行后清理余量：`120.0 s`。
   - 总运行预算硬指标要求：`10800.0 + 180.0 + 120.0 = 11100.0 s`。
   - 允许借用 Walltime 或最后 Fsync 截断借时：`False`（禁止借时凑数）。
   - 预算差值：请求预算 `11100.0 s` - 最小要求 `11100.0 s` = `0.0 s`（差值 = 0.0s，通过硬指标）。
2. **退化判据（Degeneracy）检查**：
   - 样本量或时间参数 `<= 0` 时，准备器显式标记 `DEGENERATE` 并排除出总判（测试用例 `test_degenerate_duration_inputs` 与 `test_period_isolation_and_no_86min_stitching` 已验证）。
3. **隔离指标参数**：
   - 节点运行目录独占规划：`/data/census_work/t009_shadowfill_run_newwindow`（独立新路径，与旧 run 目录碰撞数 = 0）。
   - 端口独占要求：`18600`。
   - 磁盘上限阈值：根分区 `< 85.0%`，`/data` 分区 `< 85.0%`。
   - Consumer 上限阈值：`<= 2`。
   - Fresh 标记要求：`== 1`。

## 4. 离线对抗测试结果

测试命令：
`pytest tests/test_t009_newwindow_contract.py -v --basetemp=/Volumes/My Passport/Local-Migrations/codex-t2/tmp/pytest_t009_contract_delivery -o cache_dir=/Volumes/My Passport/Local-Migrations/codex-t2/cache/pytest_cache_contract_delivery -p no:cacheprovider`

测试执行环境：
- Python: `3.13.2`
- Pytest: `8.1.1`
- 运行耗时：`0.03 s`
- 退出码：`0`（全部通过）

测试输出摘录：
```text
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0 -- /Library/Frameworks/Python.framework/Versions/3.13/bin/python3
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t010-t009newwindow_contract
plugins: respx-0.22.0, anyio-4.9.0, asyncio-0.23.7
asyncio: mode=Mode.STRICT
collecting ... collected 11 items

tests/test_t009_newwindow_contract.py::test_envclock_backdating_in_source_rejected PASSED [  9%]
tests/test_t009_newwindow_contract.py::test_envclock_clean_source_accepted PASSED [ 18%]
tests/test_t009_newwindow_contract.py::test_insufficient_duration_rejected PASSED [ 27%]
tests/test_t009_newwindow_contract.py::test_walltime_borrowing_rejected PASSED [ 36%]
tests/test_t009_newwindow_contract.py::test_insufficient_total_budget_rejected PASSED [ 45%]
tests/test_t009_newwindow_contract.py::test_degenerate_duration_inputs PASSED [ 54%]
tests/test_t009_newwindow_contract.py::test_preflight_missing_yields_not_run_and_unknown PASSED [ 63%]
tests/test_t009_newwindow_contract.py::test_stale_pid_reuse_rejected PASSED [ 72%]
tests/test_t009_newwindow_contract.py::test_node_isolation_failures PASSED [ 81%]
tests/test_t009_newwindow_contract.py::test_period_isolation_and_no_86min_stitching PASSED [ 90%]
tests/test_t009_newwindow_contract.py::test_candidate_contract_generation_discipline PASSED [100%]

============================== 11 passed in 0.03s ==============================
```

## 5. 未决、依赖与工程风险披露

1. **Pipeline 父准依赖**：
   - 当前 base `781c` 的 `t009_nodeactivate_owner.py` 存在 `CENSUS_CONTROLLED_CLOCK_EPOCH` 缺陷，已被父审查拒验。
   - 候选合同明确依赖父分支修复该生产缺陷后签发的新 Commit、Manifest 与全 FileSHA 闭包，在此之前维持候选状态。
2. **Filltiming 独立裁决 Patch 整合依赖**：
   - 本任务不合并、不提前借用未裁决的 filltiming 补丁，未来需等待独立合并判定。
3. **Nonce / API 全集 / 真实 Fill 完整窗依赖**：
   - 现存证据中无完整 3 小时连续真实 Fill 数据，未来独立影子窗必须完整跑满 `>= 10800 s` 并经 fsync 持久化。
4. **回调 Gas 与 Tax 费用未决**：
   - 无法折算回调实际 Gas 消耗与转账税率，原因是缺少链上动态调用跟踪记录与实测数据，当前维持 `UNKNOWN`。
5. **实盘准入隔离**：
   - 即使未来 3 小时只读影子窗成功采集，也不代表自动具备实盘准入资格；必须先通过官方第三轮解封评估与实盘主脑明文授权。
6. **节点状态纪律**：
   - 本任务未触碰节点，未发起网络连接，未创建本地 EVM，未动用私钥资金。全局状态保持 `STOP`。
