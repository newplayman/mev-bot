# N-D v2 交付

## 状态

- 当前结果：partial；结论状态 `DEGENERATE`。负结果可接受、甚至预期，不粉饰。
- 七天 collector：`NOT_STARTED`。本轮只运行了用户授权的前台 smoke 和只读 pool follow-up；未启动后台 watcher/collector。
- `RESULT.json` 与最终报告只反映真实 raw 和动态判据。UNKNOWN 不折算为 0。

## 关键证据

- ChainId 999；spotMeta 503 tokens / 330 markets。排除 Core USDC system contract 后，13 个 Core market 有双边 `evmContract.address` 映射；只检查 `@209` XAUT0/USDT0，另 12 个未覆盖。spotMeta 中 HYPE 的 `evmContract` 为 null。
- HyperSwap V3 `getPool` 找到 `0x73c84c41f11b945f3513af23d02e3b70390d0f64`，fee units 100 (= 1 bps)，bytecode 21,797 bytes，token0=USDT0、token1=XAUT0，二者链上 decimals 与 spotMeta 公式均为 6。slot0 tick=-14,833；`liquidity()` raw=0。QuoterV2 raw error=`execution reverted: Unexpected error`。该池当前不可执行报价。
- Core `@209` book 的 best bid 3,688.1、best ask 4,860.0 quote-token units/base。200 / 300 quote-token-unit VWAP：bid 3,688.0922023050575 / 3,674.7442990425247；ask 4,860.0 / 4,860.0。这里的 quote units 是 USDT0 token units；没有独立 USDT0/USD 证据，故不是 USD 深度。gas HYPE→USDT0 换算缺失。
- Quote 样本 12，net bps 可计算 0，valid ratio 0.0；预注册最低 n=100、valid ratio≥0.8、正净比例≥0.15。连续块证据 0；actor receipt 样本 0，top1=`UNKNOWN`。分母退化，排除总判。

## 原始数据完整性

data_dir：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nd/20261011T055925Z`

`manifest.jsonl` 有 362 行，361 个 raw response 可读取并通过长度、SHA256 校验，0 integrity failures。至少以下 raw SHA 可在 `RAW_VERIFY.json` 对应字段复核：

- factory `getPool`: `0471eca9ad0ee864453377b91357e8aea99781d98560e506aeef57b1341a7ba4`
- pool bytecode: `6a5b36e0bbcd79190747efdfd442b0f0ec4a87675a0b791bcb89a8f83a094da0`
- token0: `f60917d34b8e3324a175c6bda2e3a756acb4128e61ccb4e4bd589b6e20a39d46`
- token1: `ad2c88f0ae82568bd98ecebd2a7f8b72703d0e17f55dbfdbdc7b0975aef7ccdc`
- fee: `dcca64d62b710de27a9720e20be06499915cef1346309a46765227e2faf343ff`
- slot0: `50e2cfc9101f95a92252bcf1e6a3a179b9718c0befb3d7f102bc7ed71702ef2e`
- liquidity: `d6270a96c74e698681cb7c0012a25d17a018228bca3a631fd19a384e561ca22a`
- Core book: `d87afaed49187f3c9b0d987c5d551491c906fd8858193082170bd9b59340824b`
- token decimals both evaluate to 6 and match `weiDecimals + evm_extra_wei_decimals` for XAUT0/USDT0.

## Actual commands and outputs

1. Foreground public-only smoke, bounded at 70 seconds:

```sh
python3 tools/onchain_research/nd_hl_passive.py --config ops/t2/nevm/ND/CONFIG.json --data-dir '/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nd/20261011T055925Z' --duration-seconds 70 --interval 5 --max-pairs 1
```

Exit 0; elapsed 70.080 seconds; stdout reported chainId 999, latest block 48,234,141, 503 spot tokens, 330 spot markets, start `2026-10-11T06:27:05.554114+00:00`, end `2026-10-11T06:28:15.634396+00:00`. The run reached its foreground duration boundary. This smoke predates the final code fixes; the independent follow-up pool reads are recorded and SHA-verified in `RAW_VERIFY.json`.

2. Tests and static validation:

```sh
python3 -m pytest -q tools/onchain_research/nd_hl_passive_tests.py
```

Output: `20 passed`.

```sh
python3 -m py_compile tools/onchain_research/nd_hl_passive.py tools/onchain_research/nd_hl_verify_raw.py
sh -n ops/t2/nevm/ND/ND-LAUNCH.sh ops/t2/nevm/ND/ND-DAEMON.sh ops/t2/nevm/ND/ND-WATCH.sh
```

Both commands exited 0.

3. Raw audit:

```sh
python3 tools/onchain_research/nd_hl_verify_raw.py --data-dir '/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nd/20261011T055925Z' --output ops/t2/nevm/ND/RAW_VERIFY.json
```

Output summary: `manifest_entries=362`, `raw_responses_verified=361`, `integrity_failures=0`. Result saved to `ops/t2/nevm/ND/RAW_VERIFY.json`.

## Launch after secondary acceptance

```sh
sh ops/t2/nevm/ND/ND-DAEMON.sh
```

This starts the 168-hour collector and finite watcher with the configured external `data_dir`. Do not resume from partial files unless the second level explicitly starts it. There is no cron, auto-restart, or model supervisor. Daily path and early termination are sent through the configured `T2_ART` and `/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify`; deadline handling checks the owned process group, TERM, waits 10 seconds, then KILLs only that group.

## Git record

- Authorized paths only: `tools/onchain_research/nd_hl_*`, `docs/onchain-research/nevm/ND_HL_PASSIVE_CN.md`, `docs/onchain-research/nevm/ND日报模板_CN.md`, `ops/t2/nevm/ND/`.
- Implementation commit: `fca76fc7e65c90ddf9a50d2b5875c45967111b77` (`fix: repair N-D passive observer pipeline`). This commit contains only the 12 authorized files listed above.
- SHA256: passive collector `a5147f8cbcb0b2ce50b5913e53db63601fe5936de5dd0954159e55455e2930ef`; tests `9f58327bcc1ee57ce5fc96648d8f755bb41a79cc537e69d338c21526d40a62ee`; raw verifier `f6b81e22d6aee2f5a6d94545e381a499bbfc166a37d1f08a993f3604ff78a53e`; CONFIG `b552480892d705d829ac07d4133e82e535ed0b025f26f50a4abdf45a8b390d8e`; RESULT `3ccb671ab831a2b60555f70825237d4f483f48e4c2356f6aafa03bef5737de6f`; RAW_VERIFY `760818618b70ff4b997ba734fba5f3ef98e407fb834f63057125e2ff8d25e21a`.
- `git status --short --branch` after the implementation commit printed `## nevm/nd-hl-passive` with no modified paths. Delivery metadata is committed separately; final status is rechecked after that commit.
- A temporary verifier stdout file was written to `/tmp/nd_verify.json` during an intermediate command and left intact under the no-delete instruction.
