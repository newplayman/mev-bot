# Rh Liquidation Read-Only Shadow Pipeline (R2)

- 部署合约: `0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe` (runtime `adc63869`, owner EOA `0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a`, PM `0x8366a39cc670b4001a1121b8f6a443a643e40951`).
- 安全保障: 0 私钥、0 签名、0 `eth_sendRawTransaction` 方法、0 生产账本写入；硬编码只读方法白名单。
- 网络白名单: 仅允许 Ohio 内网 `http://172.31.20.134:8547` 及家庭本地 `127.0.0.1`；子进程受 `socketguard.py` 拦截。
- 预算与限速: `--max-blocks 3`, `--max-rpc 80`, 限速 `<= 2 rps`, 单响应 `<= 8 MiB`, 总 `<= 32 MiB`, 超时 20 min。
- 缓存校验: 严格核验 3 全文件 SHA (`final_rows.json`, `requests.jsonl`, `stageB_runall.json`) + 107 原响应 SHA。
- 现合约 EXEC 注册表: 从 150 行中按 `cls=EXECUTABLE` 筛选出 9 条路由，绑定真实 calldata 与响应（拒绝静态硬编码毛利）。
- 离线复现与负控: 真实复现 809 毛利 (`152848534652074` wei)，811 (`minProfit=P`) 成功，812 (`minProfit=P+1`, 差值 +1 wei) 回滚 `INSUFFICIENT_PROFIT`。
- 动态 Floor: `floor = (estimateGas * 13 + 9) // 10 * 3 * baseFee + 2e13`，同块最终 `eth_call` 成功且 `gross >= floor` 保护。
- 判定隔离: 历史重放明确 `HISTORICAL_REPLAY`，落后 head (>120s) 与 mock 绝不输出 `would_send=True`。

### 运行方式
```bash
# 1. 离线全量验证与测试套件
python3 run_offline_validation.py

# 2. 默认 Dry-run 安全演练
python3 live_shadow_cli.py --out shadow_execution.jsonl

# 3. Ohio 节点实盘只读影子探测 (仅 root 机可达)
python3 live_shadow_cli.py --readonly-live --endpoint http://172.31.20.134:8547 --out shadow_execution.jsonl
```
