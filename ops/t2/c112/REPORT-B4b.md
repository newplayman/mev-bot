[DONE] B4b 修复 sender 与 fork harness 的交易目标地址 checksum 格式，并补小写配置回归测试。

- `sender.py` 对配置的 `contract_address` 在交易签名之前调用 `to_checksum_address()`，避免 eth_account 因小写地址拒绝交易。
- `fork_integration.py` 对 sender 配置地址及 eth_call 的目标地址统一 checksum；部署 calldata 和请求参数未包含任何凭证。
- 验收：`cd tools/base_liq/sender && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v test_sender.py`：9/9 PASS，其中 `test_lowercase_contract_address_is_checksummed_before_signing` 使用全小写地址配置并通过真实本地签名、mock 广播。
- Python AST 检查通过。未运行 fork；`BASE_FORK_URL` 当前未设置，由 c2 使用本地 counting proxy 复跑 fork 集成。
- 本轮未连接主网或外部 RPC，未使用 key2、未生成真实私钥。
