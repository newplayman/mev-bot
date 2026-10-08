# T009 节点同机配对采集器工程测量报告 (T009_NODE_PAIRED_CAPTURE)

## 1. 测量目标与工程约束背景

### 1.1 背景与性能测量现状
- **测量现状与延迟对比**：
  - 现 Mac 客户端各 RPC 单次平均耗时约为 0.5s（跨网络网络延迟）；
  - 单笔订单 8 次基线 RPC 完整捕获耗时达到 5.7s；
  - 历史实测中 2 笔成功成交单（Fill）分别在 Quoter 捕获后 `Q+1` 块（`0x4f70dbf` -> `0x4f70dc0`，块高度差值 $\Delta = 1$）与 `Q+6` 块（`0x4f70dbf` -> `0x4f70e3f`，块高度差值 $\Delta = 6$）发生，因 Mac 远程调用耗时 5.7s 未能及时在同块抓取 AMM 深度状态。
- **采集器设计目标**：
  - 构建下一 60 分钟（3600s）新测量窗口的高效采集器；
  - 运行模式：同机部署架构（Node 同机 + Public API + 健康门 Gate 18600），去除跨网络 SSH/HTTP 开销；
  - 约束边界：Worker 阶段严格仅在 Mac 执行本地 stdlib-only 离线编程与注入测试，不执行任何实际网络/RPC/SSH，等待主代理（Primary）审核后在独立新窗口启动 Node。

---

## 2. 采集器架构与五大主代理修正项全面实施

### 2.1 修正项 1：严格 Noncegetter 校验与防御门强化
- **Noncegetter 严格校验**：
  - 禁止在缺少 result 或发生错误时默认 `0x0`！
  - 凡 RPC 返回缺失、包含 error、或结果非 32 字节（除去 `0x` 前缀后长度不为 64 字符十六进制串），一律直接拒绝为 `UNKNOWN` 并抛出错误停止当前单的后续流程，绝不误判为 `nonceclear`。
- **Health Supplier 强制要求**：
  - `PairedCollector` 构造函数强制要求显式传入 `HealthProvider`，禁止空供应商裸跑。
  - `fail_closed` 必须显式为 `False`（`assert data.get("fail_closed") is False`），为 None、True 或缺失均判定停止。
  - 防 NaN / Inf：使用 `math.isfinite` 对 `timestamp_wall`、`feedlag`、磁盘 `free_ratio` 等数值型字段进行有限性核查。
  - 每次 API poll 与每次 RPC call 之前均执行 fresh 检查：P4 文件存在、根磁盘剩余 $\le 15\%$、健康心跳年龄 $> 1.0\text{s}$、feedlag $> 1.0\text{s}$ 或 backlog 存在均立即停机。
- **HTTP 任何非 200 即停止**：
  - 公共 API 遇到任何非 200 HTTP 响应（包括 429、500 等）立即终止退出，严格无重试。
  - 单次 poll 返回多个 orders 时，收录总数严格受限于 `max_orders`（100 笔），绝不突破上限。
  - 每 call 超时时间 clamp 到 $\le \min(5.0\text{s}, \text{remaining})$（API 也使用 5.0s 而非 8.0s）。

### 2.2 修正项 2：第 8 个 post_header 使用 getBlockByHash 与严格 ResolvedOrder ABI 解析
- **post_header 规范**：
  - 第 8 个 RPC 调用将原 `eth_getBlockByNumber("latest")` 修正为 `eth_getBlockByHash([head_hash, False])`，固定查询块哈希；
  - 将 `eth_getBlockByHash` 列入 `ALLOWED_RPC_METHODS` 白名单；
  - 严格校验返回的头部哈希与编号与 RPC ID 及 RPC 2 获取的 head_hash 关联。
- **EIP-1898 规范**：
  - 所有后续状态 getter 均统一携带相同的 `{"blockHash": head_hash, "requireCanonical": True}` 上下文。
- **Quoter 结果纯 ABI 解析**：
  - 杜绝“非空即成功”的粗略判定；
  - 纯 Python 原生解析 `ResolvedOrder` 结构体：
    `((address reactor, address swapper, uint256 nonce, uint256 deadline, address additionalValidationContract, bytes additionalValidationData), (address inputToken, uint256 inputAmount, uint256 inputMaxAmount), (address token, uint256 amount, address recipient)[], bytes sig, bytes32 hash)`；
  - 严格核验解析出的 `order_hash`、`reactor`、`swapper`、`nonce`、`sig` 与输入订单是否 100% 一致，并确认 `outputs` 存在；
  - 记录 `clock_domain: "MAC_CLIENT"`。

### 2.3 修正项 3：AMM 配对代币修正与真实 Catalog 实核
- **修复代币配对**：
  - 彻底剔除原代码使用 `(input_token, REACTOR_ADDR)` 配对的逻辑缺陷；
  - 修正为从 Quoter 返回的 `ResolvedOrder` 中提取真实的 `output_token`，与 `input_token` 进行配对；
  - 原生 ETH（`0x000...000`）显式提案映射为 Robinhood 规范 WETH（`0x0bd7d308f8e1639fab988df18a8011f41eacad73`）进行 Catalog 查找，但不篡改订单签名输出。
- **Catalog 元数据实核**：
  - 支持 list 或 dict 格式的 catalog；
  - 最多挑选 2 个完整的 V3 非 hook 池（必须具备 address, token0, token1, fee, tickSpacing，且 hooks 为空或 `0x0`）；
  - 调用 6 个 getter（`slot0`, `liquidity`, `fee`, `tickSpacing`, `token0`, `token1`），严格核实链上返回的 tokens, fee, spacing 与 catalog 记录完全一致；无完整元数据则不发起 quote。

### 2.4 修正项 4：Bitmap 256 位符号扩展与动态 Tick 导出
- **Bitmap 符号扩展**：
  - 参数 `int16 word_pos` 为负数（例如 -1）时，在 EVM ABI 中使用 256 位符号扩展补码编码（-1 编码为 64 个 `f` 字符，即 32 字节全 `0xff`）；
  - bitmap word 基于实际 `actual_tick // actual_tick_spacing` 整数除法得到中心 word，取邻近 3 个 word（`[word_pos-1, word_pos, word_pos+1]`），不再写死固定值。
- **动态 Tick 导出**：
  - 从链上查询返回的 actual bitmap 非零 set bits 中按方向导出最多 8 个 initialized ticks（$\text{tick} = (\text{word\_pos} \times 256 + \text{bit}) \times \text{spacing}$）；
  - 对这 8 个 initialized ticks 查询 `ticks(int24)`（负数同样执行 256 位符号扩展）；
  - 遇到错误回包或 revert 标记为 `UNKNOWN`，绝不虚构 `CAPTURED` 状态；
  - 单单严格受限于最多 80 次 RPC 且总时长 $\le 25\text{s}$。

---

## 3. 测试套件验证结果（15/15 全部通过）

执行命令：`pytest -v tests/test_t009_node_paired_capture.py`

```text
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0 -- /Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13
cachedir: .pytest_cache
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-nodepairedcapture
plugins: respx-0.22.0, anyio-4.9.0, asyncio-0.23.7
asyncio: mode=Mode.STRICT
collecting ... collected 15 items

tests/test_t009_node_paired_capture.py::test_pure_keccak_against_vectors PASSED [  6%]
tests/test_t009_node_paired_capture.py::test_live_actual_45_public_abi_to_quote_calldata_compare PASSED [ 13%]
tests/test_t009_node_paired_capture.py::test_nonce_error_missing_and_width_unknown PASSED [ 20%]
tests/test_t009_node_paired_capture.py::test_health_provider_requirements PASSED [ 26%]
tests/test_t009_node_paired_capture.py::test_eip1898_fixed_hash_and_post_header_by_hash PASSED [ 33%]
tests/test_t009_node_paired_capture.py::test_amm_pair_tokens_not_reactor_and_native_map PASSED [ 40%]
tests/test_t009_node_paired_capture.py::test_signed_negative_bitmap_256bit_extend PASSED [ 46%]
tests/test_t009_node_paired_capture.py::test_global_budgets_and_per_order_80_cap PASSED [ 53%]
tests/test_t009_node_paired_capture.py::test_api_non_200_stops_without_retry PASSED [ 60%]
tests/test_t009_node_paired_capture.py::test_poll_multi_orders_capped_at_max PASSED [ 66%]
tests/test_t009_node_paired_capture.py::test_real_two_orders_offline_codec_demo PASSED [ 73%]
tests/test_t009_node_paired_capture.py::test_root_disk_threshold_stop PASSED [ 80%]
tests/test_t009_node_paired_capture.py::test_p4_window_stop PASSED       [ 86%]
tests/test_t009_node_paired_capture.py::test_malformed_abi_and_shape PASSED [ 93%]
tests/test_t009_node_paired_capture.py::test_taxunknown_and_empty_local_catalog PASSED [100%]

============================== 15 passed in 0.05s ==============================
```

- **45 笔真实历史订单对比详情**：
  在 `test_live_actual_45_public_abi_to_quote_calldata_compare` 中，成功加载历史 direct / stream / streaming 跨批次总计 45 笔订单，纯 stdlib ABI 解码全部 45 笔，并与 44 笔已执行的 `official_quoter` RPC 请求参数进行比特级逐字比对，**匹配率为 100.00%（44/44，差值 $\Delta = 0$）**。

---

## 4. 历史捕获证据回测与三大原则实施

对已存历史证据 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_fresh_quoter_capture_direct/order_captures.jsonl` 进行独立回测分析：

### 4.1 数值指标明细（禁止形容词替代计算）
- **读取总订单数**：$n = 30$；
- **完整记录数**：$n = 30$；
- **不完整记录数**：$n = 0$；
- **Permit2 Nonce 已占用（NONCE_USED）笔数**：$n = 26$（占比 $86.67\%$）；
- **Permit2 Nonce UNKNOWN 笔数**：$n = 0$；
- **Quoter 成功抓取笔数**：$n = 4$（占比 $13.33\%$）；
- **Quoter 失败笔数**：$n = 0$；
- **AMM 抓取记录数**：$n = 0$；
- **空本地目录记录数（EMPTY_LOCAL_CATALOG）**：$n = 0$；
- **总 RPC 次数**：$240$ 次（基线 8 次 $\times 30$ 笔）；
- **有效未占用订单数（eligible_clear）**：$n = 4$；
- **有效性统计阈值**：$5$；
- **距阈值差值**：$\Delta = 4 - 5 = -1$。

### 4.2 判据退化声明与拼装裁决
因为有效未占用样本容量 $n = 4 < 5$，差值为 $-1$：
- `degenerate_flag: true`
- `degenerate_reason: "ELIGIBLE_CLEAR_COUNT_BELOW_THRESHOLD"`

**拼装生成的裁决语句**：
> “读取总订单数 n=30，完整记录数 n=30，不完整数 n=0；Permit2 Nonce 已占用 (NONCE_USED) 笔数 n=26 (占比 86.67%)，UNKNOWN 笔数 n=0；Quoter 成功抓取笔数 n=4 (占比 13.33%)，失败笔数 n=0；AMM 抓取记录数 n=0，空目录记录数 (EMPTY_LOCAL_CATALOG) n=0；有效未占用订单数 (eligible_clear) n=4，对比有效性阈值 5 差值为 -1；判据退化声明: 样本容量不足 (n=4 < 5)，显式标记 DEGENERATE 并排除出总判，负向结论符合事实预期，无虚构数据。”

---

## 5. 缺失运行时输入（Missing Inputs）说明与后续主代理执行路径

在当前 Worker 阶段，仅在 Mac 执行本地测试与代码验证，**严格杜绝实际网络调用**，以下运行时输入属于预期缺失：
1. `LIVE_NODE_GATE_18600_FRESH_INSTANCE`：主节点新健康门 18600 端口服务尚未启动（旧 12:26 窗口已正常结束，禁止重启旧失败 scope）；
2. `NEW_HEALTH_JSON_WITH_TIMESTAMP_WALL_WITHIN_1S`：新窗口健康心跳文件未就绪。

**主代理后续启动指令（待主代理审查通过后在新窗口执行）**：
```bash
python3 tools/chain_census/t009_node_paired_capture.py \
    --out-dir "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_nodepairedcapture" \
    --max-duration 3600 \
    --max-orders 100 \
    --max-rpc 5000 \
    --catalog-path "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/registry_refresh_20261003/stage/pools_whitelist.20261005a.json"
```

---

## 6. 文件 SHA 校验与交付基准

- **`tools/chain_census/t009_node_paired_capture.py`**
- **`tests/test_t009_node_paired_capture.py`**
- **`ops/tri3/T009_NODE_PAIRED_CAPTURE_CN.md`**

所有写操作已停止（STOPwrites）。
