# G024AX JSON-RPC 返回 word 索引

工具只离线读取冻结 G027 `ledger.jsonl` 和 `raw/` 原文件；`--max-files` 默认 600，预算含账本。超预算 body 标为 `NOT_SCANNED_budget`。

运行：

```sh
python3 tools/onchain_research/gen_g024ax_rpc_words.py --root /Volumes/My\ Passport/Local-Migrations/onchain-research-data/gen/g027 --out /Volumes/My\ Passport/Local-Migrations/onchain-research-data/gen/g024ax/repair-offline --max-files 600
```

仅唯一 PENDING/terminal、请求绑定一致、成功 HTTP/transport、原 body SHA 一致且无 JSON-RPC error 的 `eth_call` 可观察返回。JSON-RPC response id 仅在账本有独立 request id 时比较；否则为 UNKNOWN。

calldata 按偶数长度 `0x` hex 校验；selector、完整参数、整 word 参数及未解码尾均保留，不猜 packed ABI。返回须为偶数长度 `0x` hex 且整 32-byte word；空返回单列。

数值只标 `uint256` 原始整数。未绑定官方 ABI 时 ABI、单位和 rate/ETH/token 解释均 UNKNOWN；候选签名只是研究假设。ABI 说明只覆盖 manifest 列出的冻结输入范围。

结果含 JSON/CSV 索引、排除项、输入输出 SHA manifest 和 stdout 摘要；不把摘要样本当 raw，也不推断历史 block time、净值或持续性。

父第二最终有界接受：source12/main13tests、181inputSHA/5输出复跑一致、110原返回整数与181请求参数深比；父小修SUCCESS标签与非2xx HTTP冲突排除。独立RPC request ID缺失仍UNKNOWN；观察整数不代表真实兑换率或收益，G027母任务未据此接受。
