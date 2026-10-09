[READY] R030 diff待一级审（只代码候选）
基线 `8b5f86c664db4232816385aadf2870449b400b1c`；代码候选 `81a65e5fd1bf2efea98f088c5f0100e698930bdf`；分支 `liq/r030-b1b6-repair`。
B1：移除 JSONL 50ms 轮询；同进程阻塞 feed reader 接口在 recv 时打 monotonic_ns；CLI 拒绝文件尾随。
B2：仅接受 `calldata_verified`；校验目标池、可信 router-selector 配置、calldata selector 与 SHA；receipt-log 触发被拒。
B3：每次签名前 `eth_estimateGas + gas_margin`，超 `gas_hard_limit` 即停。
B4：先收到有效触发并通过 warm gate 才加载 signer/签名；无触发不签名、不留 nonce UNKNOWN；fake 反例覆盖。
B5：我方、触发、竞争者各自以 canonical receipt 与完整 block tx list 记 (block,index)；feed seq 仅附属。
B6：R028 独立 journal UTC 时间戳；校验完整 carry-in SHA、日期、未结 reserve，执行日$1/累计$3、UTC日100/run20及10/16截止。
carry-in 源 journal SHA `4d78ba948f8b4bd0aef2471d3e5e03272fdd19d1a2ed337efcaa407a3ed5da5c`，17条 SETTLED 重算 `$0.0198518013993239380`；高于结果报告约$0.018，按账本较高值计。
池候选据 R028 原证据（commit `9b9204c`，选择报告 SHA `4920069382e316b524bdd045732b56ab4a1af9aabbacb425f260a0ffb4388c35`）；真实 router-selector 清单须一级复核并写入配置，缺失时 fail closed。
限定 fake suite：`pytest -q tests/test_r028_trigger_runner.py tests/test_r028_funds_path.py tests/test_r028_phase2.py` → `33 passed in 0.05s`。
原 stdout：`ops/t2/liq/T001/R030-PYTEST-STDOUT.txt` SHA `91f2a6f886d518dd0d620845ccea8d2db1d0f878fd060dab4203070c1c03408b`。
runner SHA `4c661e156987d5edfae2471d3e5e03272fdd19d1a2ed337efcaa407a3ed5da5c`；测试 SHA `07ebc135fc81a7c4ca2db7c31cd6b32f7d0e423e7b7a67b1db20c900ca005aa2`。
完整 core+test diff：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/r030-artifacts/R030-B1B6.patch` SHA `4fafb6f555ecb0fc1ff81f7ae27b2e8d6c05a9677c03f6ebdee853e54d11267e`。
仅 fake 运行；无 feed/network/SSH/key/sign/broadcast；未合根。production feed provider/selector 值未现场执行，待一级审新 SHA 与配置后再裁决。
