[DONE] S1-DEPLOY-ONLY：新增 LIVE=false 的显式仅部署路径，广播前校验热钱包身份与三项 SHA pins。

## 实现

- `deploy_s1.py` 增加互斥的 `--deploy-only` 模式，必须同时显式提供 `--user-ack-deploy`；该模式要求 `live=false`、Base chain 8453、本机名与 `live_host_id` 精确匹配、唯一 HTTPS RPC endpoint 在 allowlist 内。
- 广播前校验 key 文件权限恰为 0600，并由文件派生 signer 地址必须等于 `0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3`；校验源码、创建字节码、运行时字节码三个完整 SHA-256 pins 均存在且匹配。
- `--deploy-only` 不启用 sender，也不调用清算流程；不允许与 `--anvil-rehearsal` 混用。原 `--deploy` / Anvil 路径保留既有闸门。
- 新增测试覆盖 LIVE=false 正例、缺 ack、主机不符、LIVE=true、key 权限错误、signer 地址不符、缺 SHA pin、morpho() selector。

## 验证

- `python3 -m unittest tools.base_liq.sender.test_deploy_s1 -v`：8 tests，OK。
- `deploy_s1.py --help` 显示 `--deploy-only` 与 `--user-ack-deploy`。
- deploy_s1.py 与 test_deploy_s1.py AST 解析通过；`git diff --check` 通过。
- 本轮只改代码与测试，未加载热钱包文件、未访问 RPC、未广播部署交易或清算交易。
