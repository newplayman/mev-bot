# R044F 路径③：家庭只读批量冒烟包

## 状态与范围

状态：`PREPARED_NOT_RUN`。本轮只在 Mac worktree 运行 Python stdlib 客户端与 fake HTTP transport；未访问家庭节点、未SSH、未启动 engine/shadow。结论为负是可接受、甚至预期的结果，不要粉饰。既有历史源与 paramtape 缺证继续保留，不声称回放一致。

沿用 Linux binary SHA256 `d3430b5002964365c476582d60bb9ab1eadec9146039e0867133f2d86cd2e7f3`，不编译、不修改 engine。固定HTTP endpoint 为 `http://100.107.67.17:8547`；请求方法仅 `eth_chainId`, `eth_syncing`, `eth_blockNumber`, `eth_call`, `eth_getLogs`, `eth_getBlockByNumber`。预算固定100元素、批量1–50、并发1–8、禁止重试；每个run目录只创建一次，HTTP前reserve，HTTP失败亦占预算。

## 冻结输入与请求构成

输入为 `/Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/20261010T202745Z-formal-frozen/pack/inputs/watchlist.json`，SHA256见 `out/r044f/path3/fixedinputmanifest.json`。按地址排序选择91个有20-byte地址、`is_v4=false`且`is_v3`为bool的池；selector由该池元数据决定：`is_v3=true`用slot0 `0x3850c7bd`，否则getReserves `0x0902f1ac`。池地址、`is_v3/is_v4/venue/selector`进逐元素ledger；selector依据本地常量及冻结分类，不猜测/轮换。另有6个getLogs请求，范围固定到家庭head最近最多10块。

运行首先顺序请求chainId、syncing、blockNumber，累计进100元素预算。chainId首请求不等于`0x1237`时立即停止。后两探针完成后将91个eth_call固定到观测head，将getLogs钉在`[max(0,head-9),head]`；余下97元素分为7批，每批不超过14，并发配置上限8、计划上限7。`eth_syncing`为true或object时允许该小流量读测，但`head_state_ready=false`。eth_call空/短数据、畸形JSON-RPC、缺/重复/错ID、非200、429、timeout或网络错误均为UNKNOWN并停止；合法JSON-RPC error完整保留在其唯一ledger行。

## 账本与判读

每个预留元素恰有一条最终ledger记录，包含ID、method/params、source、batch、monotonic开始/结束ns、HTTP状态、error、result长度/值或raw文件SHA；每个HTTP响应batch另存raw。summary按ledger逐元素计算计数、wall、RTT、elements/s与并发。小样本/退化指标标`DEGENERATE`且不参与PASS判定。批量与三次单元素探针method不同且样本小，不可解释为纯延迟比较。100元素只是抽样，不是完整bootstrap；Ohio家庭源约0.52秒单往返背景不能折算为实盘延迟，原因是该路径与实盘发送及区块竞争测量不同。性能结论仅能围绕状态可查/完整性和之后的命中率，不报告未测结果。

Alchemy本轮不请求；若未来增加，另立gate ledger并限制到10块。影子启动还需独立放行、`eth_syncing=false`、附近状态可查、链进度、coverage和bootstrap时长证据。追平前不启动。

## 根验收后部署与执行（仅记录，不在本机执行）

根应在Ohio研究目录`/home/ubuntu/ohio_research/r044-shadow/path3-<UTC-run-id>`建新目录，复制本客户端、`run_config.json`与manifest并先对照SHA；随后显式执行：

```sh
python3 tools/r044f_family_batch_client.py --config run_config.json --run-dir run-<UTC唯一ID> --execute-smoke
```

该命令是唯一发RPC入口；不带`--execute-smoke`只校验配置并输出`NOT_RUN`计划状态。不得在追平前启动原binary或shadow。本轮不含任何家庭probe结果。
