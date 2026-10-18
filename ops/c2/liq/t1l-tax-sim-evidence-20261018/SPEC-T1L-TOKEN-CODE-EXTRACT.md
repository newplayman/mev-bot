# GOAL

Mechanically extract, for three ERC-20 token contracts on an Arbitrum-Nitro-style L2 (chainId 4663), everything a human reviewer needs in order to decide whether the token takes a fee on transfer. You do the mechanical extraction and the disassembly. **You do not make the judgement** — a human decides. Your job is to make their decision possible from files on disk.

Do not reason about whether the tokens are "safe". Just produce complete, correct, verifiable artifacts.

# THE THREE TOKENS

```
A  0x0bd7d308f8e1639fab988df18a8011f41eacad73
B  0x5fc5360d0400a0fd4f2af552add042d716f1d168
C  0x2e8c31162b855a2ffa90f6f8634643ad6f111e18
```

# THE NODE

Read-only JSON-RPC, our own archive node, reachable from this machine:

```
http://192.168.3.111:8547
```

Use `curl` with `-H "Content-Type: application/json"` and a short timeout (`-m 10`). This is our own node, so there is no rate limit to respect, but keep the total number of requests under ~200 and make them serially (no parallel loops).

**Guardrail — pick the query block like this and do not deviate:**
1. `eth_blockNumber` on the node above → call it `HEAD`.
2. Query block `N = HEAD - 64`. Use that same `N` (as a hex string, e.g. `"0x567871d"`) for **every** state read in this task, so all artifacts share one anchor.
3. Also fetch `eth_getBlockByNumber` for `N` with `false`, and record its `number` and `hash`. Every artifact must carry this block number and hash.

If `eth_blockNumber` fails or the node is unreachable, **stop immediately** and write that fact as the only content of the report. Do not switch to any other endpoint or public RPC.

# WHAT TO PRODUCE, PER TOKEN

For each of A, B, C:

1. **Runtime code at N.** `eth_getCode` with params `[<address>, "<N hex>"]`. Save the raw JSON request and the raw JSON response as separate files, byte-exact as sent/received. Record the code length in bytes and both digests of the raw code bytes: `sha256` and `keccak256`.
2. **Proxy resolution.** Read storage slot
   `0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc`
   (the EIP-1967 implementation slot) via `eth_getStorageAt` with params `[<address>, <slot>, "<N hex>"]`. Save raw request/response. If the value is non-zero, the low 20 bytes are the implementation address: repeat step 1 and step 2 for that implementation address too, and keep going until you reach a contract whose implementation slot is zero. Record the full chain. If the slot is zero, also check these two common alternatives and record their values (zero or not):
   - OpenZeppelin legacy: `0x7050c9e0f4ca769c69bd3a8ef740bc37934f8e2c036e5a723fd8ee048ed3f8c3`
   - EIP-1822: `0xc5f16f0fcc639fa48a6947836d9850f504798523bf8c9a3a87d5876cf622bcf7`
3. **Disassembly.** Disassemble the runtime bytecode of every contract in the chain (the proxy and each implementation) to a text file, one instruction per line, in the form
   `<pc_decimal>  <PC_HEX>  <MNEMONIC>  [<push_operand_hex>]`
   Write your own disassembler as a single self-contained Python 3 script using only the standard library (`hashlib` is fine; do NOT pip install anything, do NOT use web3 or eth-utils). It must handle the full opcode set including `PUSH0`..`PUSH32`, and must treat PUSH operand bytes as data (never decode them as opcodes). Save the script alongside the output.
4. **Selector dispatch table.** From the disassembly, extract every 4-byte function selector that the contract's dispatcher compares against, together with the jump destination it dispatches to. The usual pattern is a `PUSH4 <selector>` followed within a few instructions by `EQ` and a `PUSH2 <dest>` + `JUMPI`. Produce a table `selector -> jump destination (pc)`. Also state, for each of these specific selectors, whether it is present and where it jumps:
   - `0xa9059cbb` (`transfer(address,uint256)`)
   - `0x23b872dd` (`transferFrom(address,address,uint256)`)
   - `0x095ea7b3` (`approve(address,uint256)`)
   - `0x70a08231` (`balanceOf(address)`)
   - `0x18160ddd` (`totalSupply()`)
   - `0x313ce567` (`decimals()`)
5. **Reachable code slice for transfer and transferFrom.** Starting at the jump destination for `0xa9059cbb`, and separately for `0x23b872dd`, walk the control-flow graph forward and collect the set of reachable basic blocks, following:
   - fallthrough to the next instruction,
   - `JUMPI` both ways,
   - `JUMP`/`JUMPI` to a destination that is a literal from an immediately preceding `PUSH`,
   and stopping at `STOP`, `RETURN`, `REVERT`, `INVALID`, `SELFDESTRUCT`, or a `JUMP` whose destination you cannot resolve statically. Where a `JUMP` destination is unresolved, record it as `UNRESOLVED_JUMP at pc=<n>` — do not guess. Write each slice to its own file, as disassembly lines in pc order, and state what fraction of the contract's instructions the slice covers.
6. **Opcode inventory of each slice.** For the `transfer` slice and the `transferFrom` slice separately, count the occurrences of each opcode, and list separately every occurrence (with pc) of: `SSTORE`, `SLOAD`, `MUL`, `DIV`, `MOD`, `SUB`, `ADD`, `EXP`, `CALL`, `STATICCALL`, `DELEGATECALL`, `LOG0`..`LOG4`, `REVERT`. For every `SLOAD` and `SSTORE`, if the slot is a literal pushed immediately before, record that literal.
7. **Numeric constants in each slice.** List every distinct `PUSH` literal in the slice whose decimal value is in the range 1..100000, with its pc and how many times it appears. (A reviewer looks here for fee basis-point constants such as 100, 300, 500, 1000, 10000.)

# DELIVERABLES

Create a new directory inside this worktree:

`t1l-token-code-20261017/`

containing:

```
REPORT.md                        <- the index, described below
disasm.py                        <- your disassembler
<addr>/request-getcode.json      <- byte-exact JSON-RPC request
<addr>/response-getcode.json     <- byte-exact JSON-RPC response
<addr>/request-slot-<slot8>.json
<addr>/response-slot-<slot8>.json
<addr>/runtime.hex               <- the 0x-prefixed code string, one line, no whitespace
<addr>/runtime.asm               <- full disassembly
<addr>/selectors.json            <- selector -> dest table
<addr>/slice-transfer.asm
<addr>/slice-transferFrom.asm
<addr>/slice-stats.json          <- the counts from steps 6 and 7
block-anchor.json                <- N (decimal and hex), block hash, HEAD at fetch time, UTC timestamp
SHA256SUMS                       <- sha256 of every file above, produced with `shasum -a 256`
```

Use the lowercase address with the `0x` prefix as each directory name. `<slot8>` = first 8 hex chars of the slot.

`REPORT.md` must contain, and nothing more:
1. **ANCHOR** — HEAD, N (decimal + hex), block hash, UTC time of fetch.
2. **PER TOKEN** — one subsection per address actually fetched (tokens and any implementations), stating: code length in bytes, sha256, keccak256, proxy kind (`DIRECT` if all three implementation slots are zero, otherwise `EIP1967` / `OZ_LEGACY` / `EIP1822`), implementation address if any, and the file paths of its artifacts.
3. **SELECTOR PRESENCE** — one table across all contracts: rows = the six selectors in step 4, columns = contracts, cells = jump destination pc or `ABSENT`.
4. **SLICE SUMMARY** — one table: contract, slice (`transfer` / `transferFrom`), instruction count, % of contract covered, number of `SSTORE`, `SLOAD`, `MUL`, `DIV`, `CALL`+`STATICCALL`+`DELEGATECALL`, `UNRESOLVED_JUMP` count.
5. **CONSTANTS 1..100000** — per contract and slice, the list from step 7.
6. **WHAT I COULD NOT DETERMINE** — an explicit list of every place you hit an unresolved jump, a slot you could not attribute, or anything else incomplete.

# CONSTRAINTS

- **Read-only on chain.** Only `eth_blockNumber`, `eth_getBlockByNumber`, `eth_getCode`, `eth_getStorageAt`. No `eth_call`, no `eth_sendTransaction`, nothing that writes. No other host, no public RPC, no block explorer, no internet lookup of these addresses.
- **Stay in the worktree.** Create files only under `t1l-token-code-20261017/`. Do not modify any existing file. Do not run `git add`, `git commit`, `git checkout` or any writing git command.
- **No dependencies.** Standard library Python 3 only. No pip, no npm, no brew.
- **No invention.** Every number in the report must come from a file you produced. If you could not get something, it goes in section 6 as unobtainable. **Do not state or imply a conclusion about whether a token charges a fee** — that is explicitly not your call; a wrong guess there is the worst possible outcome of this task.
- Write your prose in Chinese; keep code, opcodes, selectors and hex in their original form.
- Do not start any background or long-running process and do not wait on one. Run commands in the foreground, one after another, and keep going until the deliverables exist.

# VALIDATION

Do all of these before you finish, and fix whatever fails:
1. `python3 -c "import ast,sys; ast.parse(open('t1l-token-code-20261017/disasm.py').read())"` exits 0.
2. For every `runtime.hex`, the sha256 of its decoded bytes equals the sha256 recorded in `REPORT.md` for that address. Verify with a one-liner and show the output.
3. Every path named in `REPORT.md` exists (`test -e`).
4. `shasum -a 256 -c t1l-token-code-20261017/SHA256SUMS` reports no failures (it is fine that SHA256SUMS itself is not listed in itself).
5. Re-disassemble one contract and confirm the output is byte-identical to the saved `.asm` (determinism check).
6. `git status --porcelain` shows only files under `t1l-token-code-20261017/` plus the spec files.

As the very last lines of your stdout, print:
- the absolute path of `REPORT.md`
- `wc -l` of `REPORT.md`
- the output of `shasum -a 256 -c t1l-token-code-20261017/SHA256SUMS | tail -3`
- the output of `git status --porcelain`
