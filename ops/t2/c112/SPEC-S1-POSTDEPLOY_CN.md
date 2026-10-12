# S1 部署后三项（c2-gen 2026-10-12T14:4xZ；一级 INBOX 14:32Z）——都不广播、不启动 sender
1. `tools/base_liq/sender/s1_config.live.json`：`contract_address` 填 `0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF`（checksum），其余不动，`live` 保持 false。
2. `prelaunch_check.py`（你在新机改的版本，c2 已审 diff，本仓库工作区未提交）：保留"有产物就不重编译 + CBOR 剥离 + immutable 屏蔽"。**必补**：使用已有产物时，产物 creation 字节码 SHA-256 与 runtime（屏蔽 immutable 后）SHA 必须分别等于传入的 pin（新增 CLI `--expected-creation-sha` / `--expected-runtime-sha`，值 5a09e654… / f27ad9ff…）；不符即 FAIL，缺参数即 FAIL。补单测：产物被改一字节 → FAIL；immutable 屏蔽正例（两份只差 immutable 的字节码 → PASS）。
3. `deploy_s1.py:167–169` 部署后回读：改为带重试（≤3 次、间隔 2 s，且用回执的 blockNumber 作 blockTag，不用 latest）；**广播之后的任何错误输出不得写 `broadcast:false`**，应写 `broadcast:true` + tx hash + `post_deploy_check: failed`。补单测：前两次读到空/错 owner、第三次正确 → 成功；三次都错 → 报错且 broadcast=true。
完成跑 `cd tools/base_liq/sender && python3 -m unittest test_deploy_s1 test_prelaunch_check test_sender` 贴输出，写 ops/t2/c112/REPORT-S1-POSTDEPLOY.md + t2-notify。
