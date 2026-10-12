[DONE] P2 已支持可配置 gasLimit，预飞与单笔预算均按 gasLimit × maxFee 估算。

- `probe.py` 新增 `--gas-limit`，缺省 21,000，拒绝非正值；构造交易、预算检查及 summary 使用同一 gasLimit。
- `run_probe.sh` 兼容原 `fb|nh 20` 参数，也支持 `--channel fb|nh --n 20`；两种形式均可加 `--gas-limit 700000`，并将值同时传给 preflight 与 probe。预飞按 40 笔 gasLimit×maxFee 加 L1 reserve 估算余额需求。
- 单测：`cd tools/base_liq/probe && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v test_probe.py`：12/12 PASS；覆盖默认值、零值拒绝、21k/700k 预算随 gasLimit 增长、日 $1 上限、预飞 40 笔估算。
- Anvil smoke 设置 gasLimit=700,000，确认交易 gas 字段为 700,000，实际 gasUsed 仍为 21,000；未连接主网或广播真实交易。
- shell 验证：`bash -n run_probe.sh` PASS；使用 `/bin/echo` 替身调用 `run_probe.sh fb 1 --gas-limit 700000`，已核对 preflight 命令和后台 probe 命令都收到 `--gas-limit 700000`。
- c2 新机命令：`bash ~/base/c112p/run_probe.sh fb 20 --gas-limit 700000`（NH 通道可替换 fb 为 nh）。受日 $1 gas 上限约束，若当前 baseFee 下预算不通过，程序会安全停止；20 笔需由费用预算允许后分批执行。
- B5 按最新排序在 P2 后开始；更早用户提出的 a1/a3/a4/S0 项目暂留待办，不并入本任务。
