[DONE] 仅审f09时钟latest-valid链路；冻结代码没有修改。有限离线定向测试通过，不等同Ohio 6h/C2通过。
审查对象commit `f09da4cb5d0e87cde33c5254cab4d946fd5279cc`，worktree `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l1-timing-fix`，HEAD同SHA、branch `liq/l1-timing-fix`，`git status --porcelain`为空。
`clock_calibration.py` SHA256 `0c98aaf5c4181dfb62719e2a749b0b6def7377e0a7a1501ebff7d7d35a75d2d7`；`audit.py` SHA256 `8c7f7ff016b5b44ac980235464765ad3fb207c2a80d690b88bf3d40de46a8f42`；`cli.py` SHA256 `f10a4203018474126875ddb7ae49594add296bc1bbc291111f3f95d27cc28e48`。
`valid_clock_observations`统一筛选status/stratum/leap/dispersion、区块hash、block与RPC时刻，`calibrate_observations`仅从该集合取`latest_valid_observation_ns`（clock_calibration.py:55-95）。
Observer以同一校准结果判断最后一个有效样本是否≤20s，否则将状态置UNKNOWN（:180-191）；read_calibration从raw重算valid latest并单独检查latest与computed时效、摘要一致性（:201-240）；签名proof重算same-prefix latest，要求它等于proof并在签名时≤20s（:243-275）。
CLI在签名前检查LEARNED、计算/有效样本均非未来且≤20s（cli.py:248-261），并将`latest_valid_observation_ns`随proof传递（:501-508、:532-536）。Audit重算完整window的valid latest、与producer summary比对并要求覆盖窗口尾部（audit.py:144-175），逐intent调用proof验证（:255-268）。
针对“当前新UNKNOWN NTP行续鲜旧LEARNED”做两负一正测试：`test_fresh_unknown_ntp_row_does_not_refresh_last_valid_sample`、`test_window_rejects_fresh_invalid_ntp_row_when_last_valid_clock_sample_is_stale`、`test_window_acceptance_uses_observer_calibration_and_ohio_reader_receipt`；`python3 -m pytest -p no:cacheprovider -q ...` EXIT_CODE=0，3 passed，stdout `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/l1-timer-f09-clock-review.stdout` SHA256 `c2cba0e5b1275bde99432021fd22a26635493fa35d0886fcd5cd38708b0f7cca`，stderr空 SHA256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`。
结论：对本次精确缺口，invalid/UNKNOWN NTP行不进入latest valid集合；旧有效样本超过20s时read/签名proof/audit均拒绝。正例证实合法观测仍可通过。
有限边界：`valid_clock_observations`未校验`ntp.captured_at_ns`与RPC时刻的距离，也不读取chrony `Ref time`新鲜度（:64-86）；本次否定测试覆盖status=UNKNOWN，不证明“stale但字段仍SYNCED”的chrony状态被拒绝。此项作为后续窄审点，不据此称时钟链路无风险。
本审查无RPC/SSH、无工作树改动；C2的≥6h与≥3真实事件仍须独立验收。
