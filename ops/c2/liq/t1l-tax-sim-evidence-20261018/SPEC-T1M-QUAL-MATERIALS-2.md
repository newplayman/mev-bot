# 执行方式（最重要，先读）

**不要写方案、不要列任务清单、不要问"是否认可"、不要等待任何批准——没有人会回复你。** 直接执行到交付目录里每个文件都存在、验证全部打印完。以方案或提问结束 = 不达标。**本 spec 列出的任何输入文件找不到 → 立刻停下，把找不到的路径写成 REPORT 的唯一内容，不要自己拼一个替代品**（上一轮在找不到样板时自行拼装，记为违规）。

# GOAL

生成首轮 sender 的**自包含资格材料包**（9 个代币版）。这些是给代码消费的 JSON，字段以消费端代码为准。你只生成文件；`review_verdict` 留空字符串，由一级（T1M）审后填写。你不得写 `ACCEPT`。

记 `A` = ART 根目录（只读）：
`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3`

# 权威输入（全部只读，绝对路径）

1. 裁决：`A/ops/c2/liq/reviews/T1L-ASSET-TAX-RULING-20261017T0600Z/RULING.md`，**修订 3**（修订 3.2 表中 9 个 PASS 代币：地址 checksum、proxy_kind、实现、每个地址的完整 runtime keccak256）。
2. 白名单 v3：`A/ops/c2/liq/t1l-posthoc-pop-20261017T0455Z/whitelist-v3-9tokens.json`（`proven_tokens` 9 个、`approved_v3_pools` 43 个及顺序、`pool_code_hash`、`pool_fee_pips`）。
3. D′ 原件根：`A/ops/c2/liq/t1l-tax-sim-evidence-20261018/`
   - 旧 5 代币三档：`t1l-tax-sim-20261017/<小写地址>/sim-{small,mid,large}-*.json`（T1–T3）、`t1l-tax-sim-2-20261018/<小写地址>/…`（T4–T5）
   - 旧 5 代币两方向：`t1l-tax-sim-3-20261018/<小写地址>/sim-dirs-*.json`
   - 新 4 代币三档 + 两方向：`t1l-tax-sim-4-20261018/<小写地址>/…`（该目录里的 `0xd0601ce1…` 已被裁决判 FAIL，**不得**为它生成任何文件）
   - 代码身份：`t1l-token-code-20261017/`、`t1l-tax-sim-20261017/impl-*/`、`t1l-tax-sim-2-20261018/code-*/`、`t1l-tax-sim-4-20261018/code-*/`
4. 消费端代码：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t1l-sender-b-20261018T0600Z/candidate-b1/src/record_inputs.py` 第 22–154 行（`reference` 相对路径相对于**引用方文件所在目录**；`load_inputs`；`_qualify_sender_asset_registry`）。
5. 四个不可变原件（10/16 冒烟用过，原样复制，**一个字节不改**）：
   - `A/ops/c2/liq/t494-t492-readonly-input-intake-20261016T142936Z/material/inputs/gas-plan.json`（sha256 `4cadf641c1e677cda1d1d9c969cf6b4f38eed19680ed82d2ab6d8520bdcc2923`）
   - 同目录 `asset-plan.json`（`acf8168769045b450b83755ab3743b74d517a9a4076214fd4b421a4d0d8c782a`）
   - 同目录 `deployment-evidence.json`（`4845e132df8e0b54f8484904532a53281818e09aaed772724492910df84716cf`）
   - 同目录 `cross-sender-ledger.json`（`afa452f2eb448962893556094949d9d99c362ae9129c39d14fafef705d3dfb1f`）
   - `A/ops/c2/liq/t494-t492-readonly-input-intake-20261016T142936Z/material/gas-review/GAS-BOUND-REVIEW.json`（必须等于 gas-plan 里的 `gas_bound_review_sha256`）
   - `A/ops/c2/liq/t420-smoke-qualified-readonly-20261016T085140Z/stage/inputs/create-closeout-archive.json`（sha256 前缀 `bc60e8e4396d4e5e`，必须等于 cross-sender-ledger 里 `source_files[0].sha256`）
6. 上一轮草稿（只用来抄 `gas_policy`、`input_sha256` 结构，不抄 tokens/pools）：`t1l-qual-materials-20261018/arb-qualification-draft.json`（本工作树内）。

# 交付目录 `t1m-qual-materials-20261018/`（本工作树根下新建），结构固定

```
four-inputs.json
inputs/gas-plan.json
inputs/asset-plan.json
inputs/deployment-evidence.json
inputs/cross-sender-ledger.json
inputs/create-closeout-archive.json
gas-review/GAS-BOUND-REVIEW.json
qualification/arb-qualification-draft.json
qualification/v3-pool-registry.json
qualification/asset-tax-proof-<小写地址>.json   × 9
REPORT.md
SHA256SUMS
```
所有引用都用**相对路径**（相对引用方文件所在目录），不得出现绝对路径——这个包要原样拷到另一台机器。

## 1. `qualification/asset-tax-proof-<小写地址>.json` × 9

必检六字段逐字：`"schema": "rh-asset-tax-proof/v1"`、`"chain_id": 4663`、`"token": "<小写>"`、`"state": "PROVEN_ZERO_TAX"`、`"origin": "primary"`、`"evidence_kind": "asset_tax_gate"`。
另加：`token_checksum`、`proxy_kind`、`implementation`（或 null）、`runtime_keccak256`（对象：地址→完整 0x+64 hex，**不得缩略**，值必须与 RULING 修订 3 表逐字相同，并用 `disasm.py` 的 keccak 对 `runtime.hex` 重算一致）、`anchor_block: 90681149`、`anchor_block_hex: "0x567af3d"`、`anchor_block_hash: "0x8482c3408786fc7f6e42847776b04bb7e14fae56512f67a1710c0d3cea797074"`、`differential_sim`（三档各一项 `{tier, x_wei(字符串), request_path, request_sha256, response_path, response_sha256, h_delta_wei, r_delta_wei, transfer_log_value_wei, exact}`）、`directional_sim`（`{request_path, request_sha256, response_path, response_sha256, exact_A, exact_B}`）、`code_identity`（每个地址 `{address, getcode_request_path, getcode_request_sha256, getcode_response_path, getcode_response_sha256, runtime_hex_sha256, runtime_bytes}`）、`ruling: {"path": "ops/c2/liq/reviews/T1L-ASSET-TAX-RULING-20261017T0600Z/RULING.md", "sha256": "<实算>", "section": "修订 3"}`、`transferfrom_note: "ALLOWANCE_UNAVAILABLE; not directly measured; see ruling 修订 2.1"`、`author_id: "agy-gemini-3.8-flash-high-20261018b"`。
`differential_sim`/`directional_sim`/`code_identity`/`ruling` 里的 path 是**相对 A 的**证据定位（供人核对，消费端不读），这是唯一允许"非相对引用方"的字段，且必须以 `ops/` 开头。

## 2. `qualification/v3-pool-registry.json`

`"schema": "t566-v3-pool-registry/v1"`，`"pools"` = whitelist v3 的 `approved_v3_pools` **原顺序原大小写**（43 个）；另加 `pool_code_hash`、`pool_fee_pips`（照 whitelist）、`source: {"path": "ops/c2/liq/t1l-posthoc-pop-20261017T0455Z/whitelist-v3-9tokens.json", "sha256": "<实算>"}`、`anchor_block: 90681149`。

## 3. `qualification/arb-qualification-draft.json`

```
schema: "t579-arb-qualification/v1"
chain_id: 4663
runtime_sha256: "adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4"
input_sha256: {"gas": "<inputs/gas-plan.json 实算>", "asset": …, "deploy": …, "cross": …}   ← 四个值必须分别等于第 5 节给的四个 sha256
gas_policy: {"method": "eth_estimateGas", "rh_l1_included": true, "margin_numerator": 13, "margin_denominator": 10}
tokens: 9 行，顺序 = whitelist v3 proven_tokens；每行 {"address": "<checksum>", "state": "PROVEN_ZERO_TAX", "source_files": [{"path": "asset-tax-proof-<小写>.json", "sha256": "<实算>"}]}
source_files: 同上 9 个原件引用（顶层，非空）
approved_v3_pools: = v3-pool-registry.json 的 pools，顺序一致
author_id: "agy-gemini-3.8-flash-high-20261018b"
reviewer_id: "T1M"
review_verdict: ""
origin: "primary"
test_only_fixture: false
```
不得出现 `candidate_tax_scope_proofs` 键。

## 4. `four-inputs.json`

```
{"schema": "t579-four-inputs/v1",
 "test_only_fixture": false,
 "inputs": {"gas": {"path": "inputs/gas-plan.json", "sha256": "…"},
            "asset": {"path": "inputs/asset-plan.json", "sha256": "…"},
            "deploy": {"path": "inputs/deployment-evidence.json", "sha256": "…"},
            "cross": {"path": "inputs/cross-sender-ledger.json", "sha256": "…"}},
 "arb_qualification": {"path": "qualification/arb-qualification-draft.json", "sha256": "<实算>"}}
```
注意 `gas-plan.json` 内的 `gas_bound_review_path` 是 `../gas-review/GAS-BOUND-REVIEW.json`（相对 `inputs/`），`cross-sender-ledger.json` 内引用 `create-closeout-archive.json`（相对 `inputs/`）——目录结构必须让这两个相对路径在包内解析成功。

## 5. `REPORT.md`（中文，≤120 行）

文件 sha256 清单；9 代币表（地址/proxy_kind/实现/每地址完整 keccak/三档 exact/两方向 exact）；43 池计数；"没做到 / 没把握"一节。

## 6. `SHA256SUMS`：`shasum -a 256` 覆盖包内全部文件（路径相对包根）。

# 约束

只在 `t1m-qual-materials-20261018/` 下建文件；不改任何既有文件；不跑写入性 git；不连网、不 SSH、不 RPC；不装包；前台串行；不发明任何哈希/地址（全部实算或逐字抄自原件）；`review_verdict` 必须是空串。

# 验证（stdout 末尾原样打印）

1. keccak 空串自检 `c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470`。
2. 九份原件六个必检字段逐字断言，打印 `OK <token>` 九行。
3. 断言 `arb-qualification-draft.json`：`len(tokens)==9`、每行 sha256 = 原件实算、`approved_v3_pools == registry.pools`、`len(pools)==43`、无 `candidate_tax_scope_proofs`、`review_verdict==""`、`input_sha256` 四值 = 第 5 节四值，打印 `QUAL_DRAFT_OK`。
4. 断言 `four-inputs.json` 每个 `{path, sha256}` 从包根解析后实算一致，`gas-plan` 的 `gas_bound_review_path` 与 `cross` 的 `source_files[0].path` 在包内可解析且 sha256 一致，打印 `FOUR_INPUTS_OK`。
5. `grep -rn '"/Volumes\|"/Users\|"/home' t1m-qual-materials-20261018/four-inputs.json t1m-qual-materials-20261018/qualification/arb-qualification-draft.json` 无输出。
6. `cd t1m-qual-materials-20261018 && shasum -a 256 -c SHA256SUMS | grep -vc ': OK$'` 为 0。
7. `git status --porcelain`。
