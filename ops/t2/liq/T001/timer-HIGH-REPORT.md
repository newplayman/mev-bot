[DONE] L1 时序/审计证据缺口修复已本地冻结；C2 实际观察 NOT_RUN
分支 `liq/l1-timing-fix`；最新commit `787bfc9b7aef222b66f58b5e742bb71019417791`；提交后工作树 clean。
校准producer：adapter经已有共享RPC gate每5.37–5.41秒请求latest block，写请求/响应wall ns、block hash/number/秒级timestamp及只读`chronyc tracking`；snapshot≤0.2 rps，计入共享1.5 rps。
模型假设：block timestamp按整数秒向下量化；epoch offset取`block_ts+0.5s+median(block interval)/2−NTP修正后的RPC请求/响应中点`中位数。报告分辨率1s；区间计入量化采样、cadence、RTT及NTP root dispersion，不声称亚毫秒；不确定度>1s则UNKNOWN。
timer每轮从observer原始JSONL重算并核hash/offset/估计/uncertainty；摘要须≤20秒新鲜。每个待签intent绑定proof：raw前缀哈希、end-byte、样本数、最后响应时刻、offset/区间、不确定度及计算时刻；签名前再检查LEARNED/新鲜度。
UNKNOWN时timer保留预测游标、等待observer，不排程/签名/dispatch；已有pending到期写SKIPPED并释放reservation。Audit对匹配intent逐条重算其签名时raw前缀proof，检查哈希/范围/样本/估计/误差≤1s及签名时≤20秒新鲜，不以窗口末尾全局摘要替代；proof的latest_observation_ns必须等于哈希覆盖raw前缀内最大的response_received_ns，computed_at不得早于该样本或晚于签名。
C2本地dispatch gate仍要求would_dispatch≤scheduled due+250ms；链钟估计单独≤1s区间，真实时序精度须由新窗口事件回放核验。
Ohio reader receipt时间仍贯通同event_id intent；availability=max(source prediction.t, reader_received_at)<event.ts且prediction.block<event.block。事件要求合法tx hash+整数txIndex，按tx保守去重；同签名hash/attempt绑定dispatch。不需要T8未提供的logIndex。
`record_gas_cost`只累计actual spend，不把paper reservation/committed上界写入spent。
验证：`pytest -p no:cacheprovider -q tests/test_liq_wsnet_window_audit.py tests/test_liq_wsnet_clock_calibration.py tests/test_liq_wsnet_timer.py::test_timer_unknown_clock_waits_without_consuming_or_dispatching_prediction tests/test_liq_wsnet_timer.py::test_clock_observer_samples_without_any_candidate_at_no_more_than_point_two_rps` → 19 passed。
原始stdout：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/l1-clock-review-focused3.stdout`；SHA-256 `b341cf4fabefe9111a99aef2eccf82c46ed2a3b8ee0e6f469f0a216cd964c060`。
静态检查：8个Python文件语法、`bash -n scripts/liq_wsnet/observe_6h.sh`、提交diff whitespace及git status均通过/clean。stdout：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/l1-clock-review-static.stdout`；SHA-256 `977bac39fb6ebabb99a1c3414d5301ba328f150815f7ddcdff1174bbc97bc6c2`。
复核残余修复：旧raw前缀+伪造fresh latest时间拒绝；`pytest -p no:cacheprovider -q tests/test_liq_wsnet_window_audit.py::test_window_rejects_old_raw_prefix_with_forged_fresh_latest_time tests/test_liq_wsnet_window_audit.py::test_window_acceptance_uses_observer_calibration_and_ohio_reader_receipt` → 2 passed，stdout SHA-256 `cdf8d13a3f141b449c7d92c9b86d6fd681de17445a1d661236b92f93860eafac`。
最后复核修补：calibration统一用`valid_clock_observations`筛NTP同步、hash、block及RPC时刻；calibrate/observer/read_calibration/signature-proof/audit都消费同一个`latest_valid_observation_ns`，拒绝新UNKNOWN NTP样本冒充fresh。测试：新“旧LEARNED+当前UNKNOWN NTP+旧有效样本超过20s”审计负例与合法新样本正例，加read_cal freshness负例/合法正例，共4 passed；stdout SHA-256 `988344a7589dd35ded61b8e784dcd5bc43cb64ba0f19a2bda1a7ec44b380abcb`。
本批RPC=0、SSH=0、真实send=0；未启动Ohio smoke或新6h窗口，等待父复核。C2真实窗口、C1、C3均NOT_RUN；旧窗口不计。
