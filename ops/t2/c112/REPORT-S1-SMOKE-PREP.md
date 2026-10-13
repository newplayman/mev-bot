[BLOCKED] S1-SMOKE-PREP：完成受限候选实现与新机暂存；生产预飞因输入缺失和 RPC 403 阻断。
基线 HEAD：`2f95849ae8f92caed3bda565f6022e340c0a6cfb`；仅此独立 worktree 与新 stage，未触碰 ART/节点/生产配置/开关/运行进程。
代码：新增冒烟硬费用计算/交易构造；--smoke --stop-before-sign 仅读配置、机会和账本，绝不实例化 Sender / 读 key 内容 / 签名 / 广播。
限制：链上 pinned state、健康仓位 eth_call、L1 fee、真实 nonce 绑定及完整发送/回执实现仍未完成，故任务 A 不是完整通过。
本地全量 unittest：`Ran 114 tests ... OK`，退出码 0；日志 DATA/logs/unittest.log。
S0 research pytest（忽略指定两项，-p no:cacheprovider）：100 passed，退出码 0；DATA/logs/s0-pytest.log。
本地 forge build 成功；artifact SHA-256 `df62ebaf4ed02bd0189ae030162fb1e7f9394a87aaf0cc731221c556f415aa5b`（产物仅在 DATA）。
暂存：`~/base/c112-s1-stage-2f95849a-20261013T053611Z/`；29/29 Git blob 与本地候选一致，核对日志 DATA/logs/stage-hash-verification.log。
sender.py blob `c5b6cf9365c3cf30b646f7a715e975ff39efab4f`；prelaunch_check.py blob `d57130d980943ed382cca2c3cf1baaa18b1d8d62`。
s1_gates.py `d938e646d9ced024acc310b4955339a69f7373cf`；crash_gate.py `ca74867d31c4b6121b19200e24ee7f3b8514eb33`；完整清单 DATA/blob-manifest.txt。
候选 blob；二级提交前不是 ART 发布版。二级合入后须按同一 manifest 重钉发布 SHA；未声称 ART 部署。
生产 `~/base/c112-s1/config.json` 不存在；prelaunch 退出码 1（FileNotFoundError），RPC=0；sender stop-before-sign 退出码 1（同因），日志 DATA/logs/remote-prelaunch.log、remote-sender-stop-before-sign.log。
仅检查默认 `~/base/secrets/LIVE_STOP_BASE` 不存在、默认 key 文件存在且 mode 0600；配置缺失，不能确认生产实际 key/stop 路径或 LIVE 开关。
账本路径随缺失配置未知；`~/base/c112-s1/` 仅见 repo 子目录，生产日 gas/累计止损历史 UNKNOWN，不以空账本 PASS。
只读 RPC：mainnet.base.org 首个 eth_chainId 请求 HTTP 403，退出码 1；尝试 1、成功 0，未重试/切端点。日志 DATA/logs/readonly-chain-probe.log。
生产钱包 nonce、余额 ETH/USD、合约 codehash、owner、ETH/USD、固定区块、费用均 UNKNOWN；健康仓位/0xddeb79ba 预验证 UNKNOWN；未触达 eth_send*。
预飞闸：配置 FAIL（缺失）；LIVE、审批、账本、nonce、余额、codehash、ETHUSD、健康状态、交易费用 UNKNOWN；签名/广播 NOT_REACHED。默认 LIVE_STOP 不存在不代表正式发送 PASS。
费用政策实现拒绝未知 L1 fee；费用估算须含 Base L1 data fee，未知不按 0。真实 receipt 不含 revert selector；后续须对 pinned block 做可靠 replay/trace 校验。
实际命令与输出日志位于 DATA/logs/；本机及新机均未签名、广播、部署、启动常驻 sender；未改变 RH_LIVE_ARMED/LIVE_STOP 或 PID 438283/908277/2133741。
交付：DATA/change.patch（git diff --binary）、DATA/changed-files.txt、DATA/git-status.txt、DATA/blob-manifest.txt、DATA/S1-SMOKE-USER-AUTH-DRAFT.md。
