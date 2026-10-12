[DONE] B3 Anvil-only sender 与探针 Flashblock 回执索引修复完成。

- 按 `SPEC-C112-B-CODE_CN.md` 新增 `tools/base_liq/sender/sender.py`：编码 `liquidate` calldata、签名 EIP-1559 交易、同一签名交易并发发往最多 3 个 RPC、等待收据并累计实际 gas 费用。
- 安全阀：默认只接受 chain_id=31337 且 RPC 主机为 127.0.0.1；非 Anvil 配置须同时过 live token 与显式批准参数闸门；`SEND_STOP`、0600 key 文件、USD 日 gas 上限、余额下限、3 次连续 revert 熔断及持久熔断锁均已实现。未创建 live token。
- 探针修复：递归提取 Flashblock `metadata.receipts` 对象键中的交易哈希（兼容无 `0x` 与大小写），收据落盘前短暂等待对应 flashblock index。
- 测试：`cd tools/base_liq/sender && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v test_sender.py`：7/7 PASS；Anvil 成功交易 gasUsed=26,590，3 次 revert 均收到 status=0 回执并熔断。测试生成的临时 key 仅用于本地 Anvil，未输出内容。
- 探针回归：`cd tools/base_liq/probe && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v test_probe.py`：10/10 PASS，含 Anvil 零值自转账与 included_fb_index=7、receipts 键解析。
- 语法/差异检查：sender Python AST PASS；`bash -n tools/base_liq/probe/run_probe.sh` PASS；`git diff --check` PASS。
- B3 冒烟只向本机 Anvil 发送至测试目标地址，验证交易发送、收据及费用记录；未部署或调用 MorphoLiquidator，故本次 B3 无利润测量。B2 fork 3/3 已由 c2 在 `REVIEW-B2_CN.md` 验收：idx128 利润 7,834 USDC，对比回测 6,441 USDC，偏差 +22%；idx824 保护 revert，idx94 收益 0.0381 WETH。
- SHA256：sender.py `b19816b38cf6a7f9ecf3d9206238afbcedb9b00424344220ba537db12f1e97fb`；test_sender.py `86bd126f92ef88e0287a8c6e1e8694957af056e3074ff948aca4abb7cd7e6a8e`；probe.py `5f3f08fda97b1d0de1e5e34f2dcee433ff87f499f49fadb1fd1b9556a0c10860`；test_probe.py `d2db0b3ab57ad41d12d0bae0e043e16406d762625a8dfd81e46d188951813744`。
- 未决：B3 仍需独立合约级 Anvil 测试确认 Morpho calldata 与真实清算合约集成；本轮没有连接非本地 RPC、主网、SSH，也未使用真实私钥。
