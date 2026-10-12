# C024b C020 runtime：import 移出 try + 解析失败率闸门（一级 11:50Z，部署前必修）—— 执行器 codex t2-liq

基线：de683cd1 版 `ops/c2/liq/c020_approved_v2/r046_runtime.py`（sha 2f54c43e…），controller 9021e421…。背景：REPORT-C024-ACCEPT-C2.md 残余 1——逐事件 `try: from scripts.liq_wsnet.r028_feed_provider import signed_tx_fields … except Exception` 会把 ImportError 计成"解析失败"，又变成静默 0 触发。

改动（runtime 和必要的 controller 净改动 ≤20 行，不含测试；金额、延迟、批次、预算、闸门参数一律不动）：
1. `signed_tx_fields` 的 import 移出逐事件 try：放到 reader 函数开头（read_sidecar 或等价位置），或模块加载时（须保证 `load_approved_runtime()` 先注册 sys.modules 的顺序仍然成立）。导入失败 → `ValueError("UNKNOWN: signed_tx_fields import failed")` 停机，不连 feed 或立即关闭。逐事件 try 只保留 `signed_tx_fields(...)` 调用本身。
2. 解析失败率闸门：累计 `calldata_parse_failures / 事件数 > 0.05` 且事件数 ≥50 → `ValueError("UNKNOWN: calldata parse failure rate …")` 停机，走现有 BLOCKED 加通知路径（controller:331-334 已有 notify）。
3. 测试（tests/ 下，正例只用 golden fixture）：
   a. 导入失败（monkeypatch 让 import 抛 ImportError）→ 停机，0 触发；
   b. 用回放夹具 `codex-t2/c2liq/c024/batch1-0940-0942-sidecar-shaped.jsonl` 前 N 行，把其中 >5% 事件的 raw_tx 改坏（反例，允许手工篡改）→ 停机；
   c. 原夹具全量回放：触发数仍为 **827**，解析失败 11，不触发闸门（11/7221=0.15%）。
4. 更新 `c020-stage-manifest.json` 的 SHA；提交只加具体文件，message `liq: C024b import out of try + parse-failure-rate gate`。

交付 `ops/t2/liq/REPORT-C024b.md`（≤20 行）：commit、新 controller/runtime sha256、diff 行数、pytest 尾行（test_c020_controller + 新测试）、回放 827 复现输出。**不部署、不开批。** 完成 notify c2-liq。
