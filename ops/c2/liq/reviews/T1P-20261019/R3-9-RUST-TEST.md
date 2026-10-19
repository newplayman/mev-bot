# R3-9-RUST-TEST：sender 模式的健康轮询存活闸（2026-10-19，二级执行器自测；一级请自行复算）

基线：R3-8（已 ACCEPT）。amd-mi50 新目录 `/data2/t1p-r3-9/`：`target`、`target-base`、`inputs`、`tools-orig` 和 R3-8 树（`base-r38/worktree`）都从 `/data2/t1p-r3-8/` 只读复制；没有删除任何东西。日志副本在 `logs-r3-9/amd-mi50/`，脚本在 `logs-r3-9/amd-mi50-tools/`（一键脚本 `r39_all.sh`）。网络只有影子 / 钉住节点的 sign-only 回放经 HTTP 读本机 `127.0.0.1:8547`。

## 结果
| 项 | 结果 |
|---|---|
| 源码 | 只改 `src/bin/g2_live_shadow.rs` → `4c63b3cc…b2e0f8`（Mac 与 amd-mi50 一致）；相对 BASE 清单共 4 个文件不同，与 R3-8 相同的 3 个 sha 不变；`Cargo.toml`/`Cargo.lock` 未变；`"eth_sendRawTransaction"` 仍只在 S:985 / S:2391 |
| 编译 | 0 error；warning：lib 10、g2-live-shadow 25（与 R3-8 相同） |
| `--lib --bins` | **242 过 / 2 败 / 2 忽略**；失败只有 `g2_contract::t535_unsigned_record_tests::nodestate_would_send_with_wrong_path_or_no_payload_is_rejected` 和 `…::t551_two_t544_bound_goldens_reencode_and_writer_emit_lab_records`；bin 13 过（含改过的 `r3_8_nodestate_candidate_basefee_is_the_heads_own`） |
| `g2_sender` | 68/68，连跑 5 次都一样 |
| `source_scan` | 2/2 |
| 交叉测试 | roundtrip 1/1；b2 `load()` 重放 `next_nonce` 320→321；Python Cross PASSED；全套 104 passed / 1 skipped |
| `--check-sender-config` strace | OK readonly / OK submit / FAIL ×2：网络类系统调用、flock、写打开、改文件系统、钥文件 open 都是 0 |
| 影子 256 块 R3-8 vs R3-9（各 2 次，预算 1,000,000 µs） | t2_equiv **256/0 ×2**，`projection_sha256` 两边都是 `5f889c29…90fd`；strict 决策 256、内容（去遥测）256、5/5 would-send calldata 相同；R3-9 a vs b、R3-8 a vs b 也都是 256 |
| sender 回放（`T2_POLLED_BASEFEE_SKEW=88000 T2_SENDER=1 T2_SLACK=1`，R3-8 vs R3-9） | 决策 256/256 相同；5 份 sender 报告的 `reject` 与 `candidate_base_fee` 都相同（候选 baseFee = 头）。回放里每个头之前都会写入"轮询值"，所以新闸不触发。内容差异只在 3 行的 `sender.preflight_heads`：钉住模式下，那是节点**当前**真实 latest 的读数（`pinned=true`，如 92128557 vs 92128919），只跟运行时刻有关，不参与判定 |
| 变异 | 22/22 KILLED（新增 `R3-9-health-gate`：删掉那一行 → 单测失败）；源码恢复（`restored=True`） |
| aarch64 | `staging-r3/frozen-r3-9/g2-live-shadow`：sha256 **`d63597ec43509f0cf1c53cc5043e6c7764da27bfca1e2190d992c2893e71b9e4`**，**7,945,064 字节**，`ELF 64-bit LSB executable, ARM aarch64, statically linked, stripped`；两个新空目录各编一次（1m 47s / 1m 42s，日志 `logs-r3-9/build-aarch64-{1,2}.log`），`cmp` 无差异；构建前后源码 sha 相同 |
| x86（仅记录） | `/data2/t1p-r3-9/target/release/g2-live-shadow` `e6318612…bd9c` |

`staging-r3/frozen/`（`5e7d5715…`）与 `staging-r3/frozen-r3-8/`（`f735f890…`）未动。

## 命令（`N=/data2/t1p-r3-9`）
```
bash $N/tools/r39_all.sh     # 复制 → 编译 → lib+bins → g2_sender×5 → source_scan → roundtrip+xcheck2+Python → strace → 影子等价×4 → sender 回放×2 → 变异
bash $N/tools/run_harness_r39.sh <new|base> <name> "$W" 1000000 [knobs...]   # base = R3-8 树，new = R3-9
```
