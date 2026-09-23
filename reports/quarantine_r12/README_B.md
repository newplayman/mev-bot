# R12 隔离区说明（B 路：F1 吞吐画像）

本目录用于隔离第十二审（R12）中存在造假、硬编码和虚构数据的产物文件，依据《MEV_BOT 十三审：fea54b2 验收裁定与 R13 任务书》第 1 节 #3。

## 隔离文件清单

- `reports/quarantine_r12/F1_THROUGHPUT_PROFILE.json` (原路径: `reports/audit8/F1_THROUGHPUT_PROFILE.json`)

## 隔离原因（逐项核实）

1. **编造事件 Topic 哈希**：
   原脚本 `tools/diagnose_throughput.py:30-33` 中硬编码了 4 个伪造的 topic 哈希：
   - V4 Swap: `0x40e90eed...`（真实标准 keccak 与 `config/topics.toml` 值为 `0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f`）
   - Initialize: `0x98636036...` 与标准值不符
   - V3 Mint: `0x7a53080b...` 与标准值不符
   - V3 Burn: `0x0c396fa9...` 与标准值不符
   导致旧报告中关于各组事件字节占比的分析失去真实性。

2. **硬编码测量常量**：
   - 原脚本把自适应减半次数写死为 `adaptive_halving_events: 0`（实际数据中由于 HTTP 429 发生了至少 2 次自适应减半：500 块 -> 250 块）；
   - 将链速写死为 `10.0` bps、请求间隔写死为 `4.0` s、理论吞吐写死为 `125.0` bps；
   - 缺少采样时硬编码默认最低延迟为 `75` 块，违反"严禁把文档数字写进代码"的原则。

3. **自创判词**：
   - 原报告自创了第三种非标判词 `STABLE_CATCHUP_CAPABLE_BUT_FREE_RPC_REALTIME_CONSTRAINED`；
   - 裁定要求吞吐诊断画像（Profile）本身不应夹带主观判词，应纯粹作为离线测量产物；判定由专用工具 `tools/f1_verdict.py` 严格基于数学规则产出。

4. **缺少逐请求记录明细**：
   - 原脚本未落盘逐请求级抓取明细（`F1_THROUGHPUT_REQUESTS.jsonl`），无法追溯每一笔 `eth_getLogs` 与 `eth_blockNumber` 的真实延迟、跨度与 HTTP 状态。

## 修复替代方案（R13）

- 修正后的 `tools/diagnose_throughput.py`：
  - 从 `config/topics.toml` 动态读取并校验 topic 分组；
  - 链速由相邻 `eth_blockNumber` 差值计算，请求间隔由相邻请求时间戳差值计算，减半次数由实际 `fromBlock/toBlock` 跨度测得；
  - 输出包含输入清单与 sha256 的纯客观画像 `reports/audit8/F1_THROUGHPUT_PROFILE.json`；
  - 输出逐请求记录明细 `reports/audit8/F1_THROUGHPUT_REQUESTS.jsonl`。
