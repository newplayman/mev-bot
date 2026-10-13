[DONE] C032b：修复退回项并完成离线回归

- R011 两个发送路径、429 读重试/发送单次测试夹具已修正；发送请求仍只尝试一次，连接失效时发送前重建，诊断字段保留。
- controller 的 `next_event` 对未初始化 error 字段 fail-closed；golden 测试初始化 runtime。离线 replay 手工 source 补齐生产 dispatch 所需锁/序号状态；缺少 gzip 记录的 registry hit 按 UNKNOWN/未触发计入，不再 KeyError。
- 验证尾行：`python3 -m pytest -q tests/test_r011_send_prepare.py` → `30 passed in 0.41s`；`python3 -m pytest -q tests/test_r028_trigger_runner.py` → `37 passed in 1.21s`。
- `python3 -m pytest -q ops/c2/liq/tests/ -k 'not real_cadence'` → `47 passed, 1 deselected in 34.01s`。
- 回放命令：`python3 '/Volumes/My Passport/Local-Migrations/codex-t2/liq/C024/replay_c024.py'` → `triggers=827, calldata_parse_failures=11, dispatch_error=null, network_used=false`（fixture SHA `5d5a8b6a5b8a96a864617c05965bd4455b9022b58a23766410fa802c35d581aa`）。
- C032b 旧→新 SHA：controller `539164dc95f981498cdfe723ab412430466168381153e8737e10cdae07aa8668` → `56692da865738ff1e81c50afb926e0b6ea615ce94c13a0438fe81a7e2d13ea4a`；R011 tests `1067de36775dc2d2164499f28ed0314490f1d00a65d7d18b797cd8adfed4ba1e` → `981598231252f7bdb06f1fa85935ba864af3e41ac0bfdd01d765b3f084c6f1fc`；C020 E2E tests `643e204d03e04b09126a85c3d9dd68cbaac03bafce47e62d9a2329eb66280939` → `f711ac90196ee2c7a0b344934b70c5ec7b68bf8739480a0745233ba68fe71686`。
- Replay helper（外置离线工具，非部署源）SHA：`27d2a5e83c5440b784ce3a60f73733b17bc6c4181d005d65160e8d5bc02770ce`；manifest 同步了候选与测试 SHA，旧 manifest `70d779128cb5792aef01a06393afe515eea10469c392128b15b4d08a1c67a3ce` → `e2ee85030c1d2e3fd6115a23b4556e2c8d2e4f3e7db2d888985f4b2c97f1a6da`。
- 全程仅本地离线测试/夹具回放；未运行生产入口、未部署、未连 feed、未签名或发送。accepted immutable runner 未修改。
