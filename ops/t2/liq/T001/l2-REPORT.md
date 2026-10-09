# L2-01/02 影子轮询与精度报价返工交付报告

- **状态**: 首次交付 (f5581170) 验收拒绝，本次原位返工交付完毕。
- **分支 / Commit**: `liq/l2-shadow` @ `bc82d144043a796d51bb65adbe1121f16ed6b8a0`
- **Git Status**: Clean (无未跟踪或未提交修改，不 push，不改其他分支)
- **变更文件 (9项)**: `bot/slow_arb/{attribution,build_whitelist,ohio_deploy_plan.md,quoter,rate_limiter,runner,shadow_poller,whitelist.json}`, `tests/test_slow_arb_offline.py`

## 本批核心返工与对账交付 (5项)
1. **Selector 动态生成与池参数规范**: Selector 动态 Keccak 计算为 `0x2abd0d64` 并通过字节码校验；FakeRpcTransport 严格拒绝未知 selector；V4 native0/1 规范化为 `address(0)`；V2 未确证费率池 (Rank 25/53) 标记禁止报价。
2. **原生代币精度与模型估值边界**: 严格区分 WETH (18) 与 USDG (6) 原生数值；无真实带区块/时间 ETH 价格时 net_profit_usd 标为 `UNKNOWN`；gas 标为模型区间；OK_CACHE_ONLY 默认禁用执行；白名单锁定 T9 源数据 5 文件 SHA256。
3. **真实归因与可达只读 CLI**: 无 swap 日志/回执时机会关闭严格归因 `UNKNOWN`；追踪重复块与缺块 coverage_gap；修复 CLI `--offline`/`--no-offline`；只读白名单 (`eth_blockNumber`, `eth_call`)；封禁节点 18.191.158.48；Transport 与 Poller 共享单例 0.3 rps 零突发限流器。
4. **48h 硬截止与容量闸门**: 增加 `--duration-seconds 172800` 硬截止、10MB 日志上限与 500MB 可用磁盘硬闸 (仅归档不删除)；部署保持完整 `bot/` 包层级与 `python -m bot.slow_arb.runner` 入口，杜绝平铺导入错误。
5. **离线测试套件全面覆盖**: 9 项离线单元与集成测试全部通过，覆盖 selector 拒绝、原生产物、未知净利、严格归因、限流单例与双门限保护。

## 验证证据与下一步
- **实际测试通过项**:
  - `test_keccak_selector_dynamic_generation_and_bytecode_match` (PASSED)
  - `test_fake_transport_reverts_unknown_selector` (PASSED)
  - `test_whitelist_provenance_and_native_amounts` (PASSED)
  - `test_quoter_token_native_and_unknown_net_usd` (PASSED)
  - `test_attribution_strict_unknown_and_gap_tracking` (PASSED)
  - `test_rate_limiter_shared_instance_and_zero_burst` (PASSED)
  - `test_transport_security_and_readonly_allowlist` (PASSED)
  - `test_duration_and_disk_guards` (PASSED)
  - `test_shadow_poller_e2e_fake_transport` (PASSED)
- **原始测试输出路径**:
  - Pytest 输出: `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/test_slow_arb_offline.out` (Exit code: 0)
  - Runner 离线冒烟: `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/runner_offline_test.out` (Exit code: 0)
- **线上 48h 状态**: **NOT_RUN** (完全离线，未发起任何真实网络 RPC、无 SSH、无交易/广播/签名/读私钥，未删除任何文件)。
- **风险与下一步**: 模型毛利扣减并非链上成交净利；下一步等待父代理只读 RPC 冒烟通过后，再决定授权启动 48h 影子轮询。
