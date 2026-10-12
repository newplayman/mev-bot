[DONE] P1 离线探针实现与本机 Anvil 冒烟完成。

- 代码：`tools/base_liq/probe/{keygen.py,preflight.py,probe.py,common.py,run_probe.sh}`。实现拒绝覆盖且 0600 的 keygen、链/余额/nonce/费用账本/停止开关/双 WS 预飞、FB 与 newHeads 信号采集、零值自转账、receipt 与费用账本、30 秒超时和停止开关。预估费用含每笔 0.00001 ETH 的保守 L1 预留；实际费用以 receipt 的 `l1Fee` 和 gas 字段记账。
- 测试命令：`cd tools/base_liq/probe && python3 -m unittest -v test_probe.py`；结果 4 tests，全部 PASS。覆盖费用帽/停止开关、flashblock JSON 解码、keygen 权限/拒绝覆盖、本机 Anvil 上链冒烟。
- Anvil 冒烟：本机 `anvil --chain-id 8453`，测试账户仅内存生成并在 Anvil 本地预置余额；成功提交 to=from、value=0、data=0x 的 type-2 交易。receipt gasUsed=21,000，费用由本地链 receipt 读取；无 Base 主网连接、SSH 或真实探针密钥生成。
- 静态核验：`python3 -m py_compile common.py keygen.py preflight.py probe.py test_probe.py` 与 `bash -n run_probe.sh` 均成功。
- 未在本任务中运行主网预飞/探针。flashblock brotli 分支依赖目标机的 Python brotli 或系统 `libbrotlidec`；当前 Mac 环境两者均不可用，已验证 JSON 解码分支，压缩解码需在具备库的目标机另验。费用预留是保守常数，运行前可通过 `--l1-fee-wei` 调整。
