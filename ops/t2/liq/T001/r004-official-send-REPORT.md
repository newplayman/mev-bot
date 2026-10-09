[DONE] R004 official send 路径有界修复；离线 fake 验收通过，生产仍 NOT_READY

- 冻结提交：`liq/r004-official-send-fix` `0d5831fea3cb7d3c0f8da4b9a9fd1df763295e05`；独立 worktree `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r004-official-send-fix`，`git status --short --branch` → `## liq/r004-official-send-fix`。
- 变更仅 `bot/liq_wsnet/operator_rpc.py` 与 `tests/test_liq_wsnet_operator_rpc.py`。Send profile 单独固定 alias `rh_official` + URL `https://rpc.mainnet.chain.robinhood.com`，并要求获验证 LiveAuthorization route=`official_rpc`、manifest `clock_source.rpc_endpoint_alias=rh_official` 及 dispatch permit；不读取 raw read probes 的 send capability。
- 外部 hash-pin generated pool 与派生 measurement 中官方 endpoint 只带 read methods。Fake test 验证 send 唯一落到精确官方 URL；研究 alias manifest、错误 runtime URL 被拒绝；没有真实网络 transport。
- 保留既有 BlockRazor 分支，无 schema 新字段、无需改用户/一级 manifest 模板。原有共享 limiter/backoff/unknown outcome/no retry/send rotation 路径保留。
- 测试命令：`python3 -m pytest -q tests/test_liq_wsnet_operator_rpc.py` → `19 passed in 0.19s`；`python3 -m py_compile bot/liq_wsnet/operator_rpc.py tests/test_liq_wsnet_operator_rpc.py` 通过；`git diff --check` 通过。
- 输入证据 SHA256：生成 pool `10803f9f06a94380f809c832a9a73b6036cc311ec922a9a2325ebf8fc74b24a8`；派生 read measurement `e472bdf5c5de3d1393318c5ea804dce24fc5868d8dd39829454897714974d61f`。代码 SHA `952ee772aba15b9995172298e09e109e1686ded2b2901f2b54e329ad5cb4a87d`；测试 SHA `8635063a1b6ce273aab8284b412c9959a5c51dfa55b4d36e31662e051d91f39d`。
- 无真钱请求、真实 send、密钥读取或公网 probe。静态官方 send profile 是明确路由配置，不代表现场 send 已验证或生产 READY；C3 readiness 仍 `NOT_READY`。独立复核见 `ops/t2/liq/T001/r004-official-send-REVIEW-REPORT.md`：冻结 SHA/clean 状态一致，2 targeted fake tests 通过，额外验证旧 generic pool 即使自报 send capability 也因缺精确官方 profile 在 opener 前拒绝；production NOT_READY。
