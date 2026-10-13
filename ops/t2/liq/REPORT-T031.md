[DONE] T-031 C020 manifest pin 与只读 rehearsal

## 结果
- manifest 已登记 C034+T-030 controller SHA `73b7e507d50915f748e452a21e4c42852f4c1a9ecb2d365a4878fde3dc2d913b`，并更新 candidate SHA 项及 `c034_route_binding.controller_sha256` / `t030_budget_gate`。manifest SHA：`d659103efdbfb164ffd59184d68786cf3ae0c4852aed5799d06ec73da15fdd03`。
- pin 一致性测试核对 controller 实际 SHA、manifest candidate/controller pin，runner / generator / template / manifest runner pin 仍一致。回归：`pytest -q ops/c2/liq/tests/test_c033d_runner_pins.py ops/c2/liq/tests/test_c020_controller.py` → `38 passed in 0.48s`；`git diff --check` 通过。
- 同步至原 T-025/T-029 暂存 workspace；manifest 21 个候选文件、更新后 manifest、R040 及 staged inputs/config artifacts 共 **32/32 SHA PASS**。详见 [T031-SHA-CHECKS.tsv](T031-SHA-CHECKS.tsv)。

## 新配置与 rehearsal
- live config：`/home/ubuntu/ohio_research/c020-rehearse-20261012T1903Z/output/t031/c020-live-controller-config.json`，SHA `53f6ab8a1c0a293146d0c17e1f201187e17b31b2e8952bece142df26405e2db7`。
- fund config：`/home/ubuntu/ohio_research/c020-rehearse-20261012T1903Z/output/t031/fund-config-batch1.json`，SHA `25c02b44abbdeeca70f51248454cd9f812e4b6587f4cb0053aa67cb06c80f1f7`。参数 feed / `rh_official` / 0 ms / 20 笔 / 当前 nonce 257 / 日 `$1` / 累计 `$3` / 1800 s。
- 结果 `REHEARSAL_READY`，**30/30 闸 PASS**，逐笔路由 `20/20 authorized=dispatch=rh_official`。预算闸：carry 今日 `$0` + shared journal 今日 `$0.0011714409657720` = 今日 `$0.0011714409657720`；carry 累计 `$0.0627742242384663010` + shared `$0.0011714409657720` = 合计 `$0.0639456652042383010`。未决 nonce `0`。
- nonce 只读预飞 `pending/latest=257/257`，`key_opened=false`；ARM cutoff、PRE_ARM_DRAIN、target/evidence 绑定 PASS；停在 `execute_fund_subrun` 之前。只读 RH/canonical RPC 预飞已执行；feed 为本机 loopback mock，无官方 feed 连接；未激活、未停录制、未签名/发送，共享 journal SHA 前后均为 `83fe87685132ba94a9604ee7444be5e01bb7ef9b6aea72231fdbc4168d10d05f`。
- 完整逐闸结果见 [T031-GATES.tsv](T031-GATES.tsv)；远端 rehearsal JSON SHA `fbc9c03c0c62f5203e90f5e568bc14484fcd16ab1e33ce322ef95dd008a0ccee`，路径列在 SHA 表。

## 纠正记录
- 首次暂存 root 的 Unix socket 路径 107 bytes，超过 104-byte 上限；改用同一 workspace 下短暂存 root 后通过。一次系统 Python rehearsal 因缺 `eth_utils` / `eth_account` 令 fixture sender recovery UNKNOWN；改用 T-027/T-025 已记录的长录制 venv 后全闸通过。失败 rehearsal 产物保留在各自隔离暂存目录，未清理或覆盖生产数据。
- 候选未部署、未激活；controller、manifest SHA 尚待一级验收。
