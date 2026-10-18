# 执行方式（最重要，先读）

**不要写方案、不要问、不要等批准——没有人会回复你。** 直接执行到交付物全部存在、验证全部打印完。以方案或提问结束 = 不达标。**不得启动后台任务后等待唤醒**（前台串行跑完）。不得新建/修改 `conftest.py`、`pytest.ini`、`sitecustomize.py`；不得替换任何时间来源；不得连网、不得 SSH、不得 RPC；不得读 key；不得跑写入性 git。

# GOAL

已生成的 9 份代币零税原件里，代码身份字段的形状与消费端 `sim_assert.asset_identities()` 要求**不一致**，会让首次 readonly 预检在 `ASSET_CODE_IDENTITY_INVALID` 直接失败。本任务**只修这个形状**，然后重建引用它们的两份文件。**六个必检字段一个字节都不许动。**

记：
- `ART` = `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3`
- `OLD` = `ART/ops/c2/liq/t1m-first-round-materials-20261018/t1m-qual-materials-20261018`（只读输入，**不得修改**）
- `SRC` = `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t1l-sender-b-20261018T0600Z/candidate-b1/src`（只读，消费端代码＝字段权威）

# 消费端到底要什么（先自己读 `SRC/sim_assert.py` 的 `asset_identities`，以代码为准）

对 `arb-qualification-draft.json` 里 `tokens` 的每一行，它读该行 `source_files` 指向的每份 `rh-asset-tax-proof/v1` 原件，并要求：

| 字段 | 要求 |
|---|---|
| `schema` / `chain_id` | `"rh-asset-tax-proof/v1"` / `4663` |
| `proxy_kind` | 必须 ∈ `('DIRECT','EIP1967','EIP1167')` |
| `runtime_keccak256` | **32 字节摘要标量字符串**（`0x` + 64 位小写 hex），即**该代币地址自身**的 runtime keccak256 |
| `implementation` | `proxy_kind=='DIRECT'` 时**必须是 `null`**；否则是实现地址 |
| `implementation_runtime_keccak256` | `proxy_kind=='DIRECT'` 时**必须是 `null`**；否则是**实现地址**的 runtime keccak256 标量 |

当前原件的错处：`runtime_keccak256` 是一个 `{地址: 哈希}` 字典（代理有两条），且缺 `implementation_runtime_keccak256`。DIRECT 的 6 个代币只错第一项，3 个代理代币两项都错。

# 改法（逐份 9 份）

从 `OLD/qualification/asset-tax-proof-<小写>.json` 读入，**只做下列变更**，其余字段逐字保留：

1. 把原来的字典挪到新键 `runtime_keccak256_by_address`（保留原内容，供人核对）。
2. `runtime_keccak256` 改为**标量**：取该字典中键等于本文件 `token` 字段（小写地址）的那个值。
3. 新增 `implementation_runtime_keccak256`：
   - `proxy_kind == "DIRECT"` → 值为 `null`（键必须存在且为 null）。
   - 否则 → 取该字典中键等于 `implementation`（小写）的那个值。
4. `implementation` 字段：DIRECT 保持 `null`；其余保持原值不变。
5. **严禁改动**：`schema`、`chain_id`、`token`、`state`、`origin`、`evidence_kind`，以及 `differential_sim`、`directional_sim`、`code_identity`、`ruling`、`transferfrom_note`、`anchor_block*`、`token_checksum`、`proxy_kind`、`author_id`。
6. `author_id` 后追加一个新键 `shape_fix`：`"T1M 2026-10-18: runtime_keccak256 scalarized and implementation_runtime_keccak256 added to match sim_assert.asset_identities(); six consumer-checked fields unchanged"`。

**若某份原件的字典里找不到对应键（取不到标量），立刻停下**，把该代币地址与字典实际键写进报告，不要猜、不要用别处的哈希顶替。

# 然后重建两份引用文件

7. `v3-pool-registry.json`：从 `OLD/qualification/` **原样复制**，一个字节不改。
8. `arb-qualification-draft.json`：从 `OLD/qualification/` 复制后，**只**更新 `tokens[*].source_files[0].sha256` 与顶层 `source_files[*].sha256` 为新原件的实算 sha256（路径不变，仍是同名相对路径）。其余字段（含 `review_verdict` 必须仍是空串 `""`、`reviewer_id` 仍是 `"T1M"`、`approved_v3_pools` 43 项顺序不变、`input_sha256` 四值不变）**逐字不动**。
9. `four-inputs.json`、`inputs/`、`gas-review/` 全部从 `OLD/` **原样复制**，然后**只**把 `four-inputs.json` 里 `arb_qualification.sha256` 更新为新的 `arb-qualification-draft.json` 实算 sha256。四个 `inputs` 的 sha256 不变（文件未改）。

# 交付目录 `t1m-qual-materials-fix-20261018/`（本工作树根下新建）

结构与 `OLD` 完全一致：`four-inputs.json`、`inputs/`（5 份）、`gas-review/`（1 份）、`qualification/`（9 份原件 + registry + draft）、`REPORT.md`、`SHA256SUMS`。

`REPORT.md`（中文，≤80 行）：9 份原件的新旧 sha256 对照表；每份的 `proxy_kind` / 标量 `runtime_keccak256` / `implementation_runtime_keccak256`；哪些文件是原样复制（列出并证明 sha256 与 `OLD` 相同）；"没做到 / 没把握"。

# 验证（stdout 末尾原样打印）

1. 对 9 份新原件，用 Python 断言六个必检字段与 `OLD` 对应文件**逐字相同**，打印 `SAME6 <token>` 九行。
2. 断言 `runtime_keccak256` 是匹配 `^0x[0-9a-f]{64}$` 的标量；DIRECT 的 `implementation` 与 `implementation_runtime_keccak256` 均为 `null`；非 DIRECT 两者均非空且 `implementation_runtime_keccak256` 匹配同一正则。打印 `SHAPE <token> <proxy_kind> OK` 九行。
3. **离线实跑消费端**：
   ```
   cd <本工作树>/t1m-qual-materials-fix-20261018 && PYTHONPATH=<SRC> python3 -I -c "
   import sys,types,json,pathlib
   sys.path.insert(0,'<SRC>')
   import record_inputs as ri, arb_runtime_adapter as rt, sim_assert
   reg=json.load(open('qualification/v3-pool-registry.json'))['pools']
   q=json.load(open('qualification/arb-qualification-draft.json'))
   cfg=types.SimpleNamespace(test_only_fixture=False,chain_id=4663,approved_v3_pools=reg)
   inputs={'qualification':q,'qualification_path':pathlib.Path('qualification/arb-qualification-draft.json')}
   ids=sim_assert.asset_identities(inputs,cfg)
   print('ASSET_IDENTITIES_OK',len(ids))
   for k,v in sorted(ids.items())[:2]: print(' ',k,v)
   "
   ```
   必须打印 `ASSET_IDENTITIES_OK 9`。若抛 `GateFailure`，把错误码与 token 原样打印出来并停下。
4. `cd t1m-qual-materials-fix-20261018 && shasum -a 256 -c SHA256SUMS | grep -vc ': OK$'` 为 0。
5. 原样复制的文件（4 个 inputs、create-closeout-archive、GAS-BOUND-REVIEW、v3-pool-registry）逐个 `shasum -a 256` 与 `OLD` 对照，打印 7 行 `COPY_SAME <文件名>`。
6. `grep -c '"review_verdict": ""' qualification/arb-qualification-draft.json` 为 1。
7. `git status --porcelain`
