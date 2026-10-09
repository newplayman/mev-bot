[BLOCKED] L1 timer clock 单项复审：latest proof含无效NTP样本
范围：仅复核freeze `ef4efe6c7a98b77b2d991933b52aa8060c7eecf8` 的 raw-prefix latest/freshness；离线review，无代码改动、RPC、SSH、feed或真钱。
worktree `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l1-timing-fix`；SHA `ef4efe6c7a98b77b2d991933b52aa8060c7eecf8`；`git status --short --branch` 实际输出 `## liq/l1-timing-fix`（clean）；`git cat-file -e ef4efe6c7a98b77b2d991933b52aa8060c7eecf8^{commit}` exit 0。
伪造latest修复有效：proof latest现与prefix中response时间最大值相等，并要求signed−raw_latest≤20s、computed在raw_latest与signed之间（`clock_calibration.py:223-245`）。UNKNOWN时不消费预测/不dispatch仍在`cli.py:470-490`。
阻断：这里的`raw_latest`对所有dict/int `response_received_ns`取max（`clock_calibration.py:237-239`），但校准器只把NTP `SYNCED`、stratum/leap及dispersion合法的样本纳入有效集（`:58-80`）。若新追加样本chrony为UNKNOWN/非法、而更早有效LEARNED样本已超过20秒，proof可把latest绑定到这个无效样本；重算的offset/uncertainty仍只基于旧有效集，旧估计因此会被无效样本“续鲜”。需latest取与校准相同资格条件的有效样本最大response时间；NTP无效新样本不可续鲜旧LEARNED。
定向正/负例（2项，exit 0）：`pytest -p no:cacheprovider -q tests/test_liq_wsnet_window_audit.py::test_window_acceptance_uses_observer_calibration_and_ohio_reader_receipt tests/test_liq_wsnet_window_audit.py::test_window_rejects_old_raw_prefix_with_forged_fresh_latest_time`；stdout `.. [100%]` / `2 passed in 0.02s`。测试确认正常接受与伪造latest拒绝；未覆盖新invalid-NTP样本续鲜情形。
本次仅离线复核，无≥6h与≥3真实事件。因目标 freshness 单项仍有缺口，不建议启动6h C2观察；限于本次范围也不签核 bounded clock smoke。
