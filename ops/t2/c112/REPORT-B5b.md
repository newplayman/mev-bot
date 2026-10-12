[DONE] B5b 两处小修完成

## 1. idx94 fork 用例

- `tools/base_liq/test/MorphoLiquidatorFork.t.sol` 中 idx94 使用 WETH 作为 loan token，minProfit 从 0 改为 `1_666_666_666_666_667 wei`，按 ETH/USD=$3,000 计算并向上取整，达到 $5 等值 S1 下限。
- Foundry 编译成功。当前未设置 `BASE_FORK_URL`：mock 16/16 PASS，3 个 fork 用例（包括 idx94）跳过，需 c2 在其 fork 环境复跑。

## 2. `included_fb_index` 提取

- 检查新机目录 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/probe/p2_700k/`：20 条 results 的 `included_fb_index` 均为 null；signal index 覆盖 0–10；20 个 transaction_receipt event 均有 hash，但 events 未保存原始 WS frame，无法直接从该批日志回放 transaction payload。
- 原逻辑仅递归提取 payload 中独立的 32-byte hash。若 WS payload 不带 `metadata.receipts`，序列化交易字节不会作为独立 tx hash 被识别。按 Flashblocks payload 结构，加入对 `diff.transactions` 中序列化交易字节计算 Keccak hash，再映射首次观察到的 flashblock index；保留原 receipts/key 解析兼容旧格式。[OP Stack Flashblocks 规格](https://specs.optimism.io/protocol/flashblocks.html) 定义 `diff.transactions` 为 payload 中包含的交易序列。
- 新增回归测试以序列化交易字节计算 hash，并验证其可作为 index 映射键；`test_probe.py` 13/13 PASS，含本机 Anvil smoke。
- 因上述新机日志没有原始 WS frame，本地不能对那 20 条交易重新计算索引；请 c2 在免费 Flashblocks WS 环境复跑一小批并检查非空 `included_fb_index`。本轮未新连外部 WS/RPC，未使用私钥。

## 验证

- `tools/base_liq/probe`: `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v test_probe.py`：13/13 PASS。
- `tools/base_liq`: `forge test --out /Volumes/My Passport/Local-Migrations/codex-t2/tmp/c112/foundry-out --cache-path /Volumes/My Passport/Local-Migrations/codex-t2/tmp/c112/foundry-cache -vv`：mock 16/16 PASS；fork 3 项因 `BASE_FORK_URL` 未设置跳过。
- `git diff --check` 通过。
