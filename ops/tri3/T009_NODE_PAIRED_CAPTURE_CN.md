# T009 节点同机配对采集器工程测量报告 (T009_NODE_PAIRED_CAPTURE)

## 1. 测量目标与工程约束背景

### 1.1 背景与性能测量现状
- **测量现状与延迟对比**：
  - 现 Mac 客户端各 RPC 单次平均耗时约为 0.5s（跨网络延迟）；
  - 单笔订单 8 次基线 RPC 完整捕获耗时达到 5.7s；
  - 历史实测中 2 笔成功成交单（Fill）分别在 Quoter 捕获后 `Q+1` 块（`0x4f70dbf` -> `0x4f70dc0`，块高度差值 $\Delta = 1$）与 `Q+6` 块（`0x4f70dbf` -> `0x4f70e3f`，块高度差值 $\Delta = 128$ 次交易间隔 / 块高度差值 6）发生，因 Mac 远程调用耗时 5.7s 未能及时在同块抓取 AMM 深度状态。
- **采集器设计目标**：
  - 构建下一 60 分钟（3600s）新测量窗口的高效采集器；
  - 运行模式：同机部署架构（Node 同机 + Public API + 健康门 Gate 18600），去除跨网络 SSH/HTTP 开销；
  - 约束边界：Worker 阶段严格仅在 Mac 执行本地 stdlib-only 离线编程与注入测试，不执行任何实际网络/RPC/SSH，等待主代理（Primary）审核后在独立新窗口启动 Node。

---

## 2. 采集器架构与防御设计

### 2.1 纯标准库（stdlib-only）编码与解码
- **纯 Python Keccak-256**：
  - 严格禁止使用 `hashlib.sha3_256` 冒充 Keccak（二者 Padding 差异：Keccak 为 `0x01 ... 0x80`，SHA-3 为 `0x06 ... 0x80`）；
  - 原生实现 Keccak-f[1600] 状态置换算法，通过空串、`quote(bytes,bytes)`（选择器 `0x41d88d69`）、`nonceBitmap(address,uint256)`（选择器 `0x4fe02b44`）等标准测试向量 100% 验证。
- **纯标准库 ABI 解码与 Dutch_V3 Order**：
  - 原生解析 Dutch_V3 Order ABI 结构：
    `((address,address,uint256,uint256,address,bytes),address,uint256,(address,uint256,(uint256,int256[]),uint256,uint256),(address,uint256,(uint256,int256[]),address,uint256,uint256)[],(uint256,address,uint256,uint256,uint256[]),bytes)`
  - 严格校验 `chainId == 4663`，Reactor 合约固定为 `0x000000007a1c8e570011eedf86a2a35593013cba`，签名长度严格为 64 或 65 字节。
  - Permit2 `nonceBitmap` 解码：严格计算 `wordPos = nonce >> 8` 与位掩码 `bitPos = nonce & 0xff`，判断 Nonce 是否已被占用。

### 2.2 白名单 RPC 与 EIP-1898 规范
- **允许的 RPC 方法（仅 6 种）**：
  `eth_chainId`, `eth_getBlockByNumber`, `eth_getCode`, `eth_call`, `eth_getLogs`, `eth_getTransactionReceipt`。
  禁止调用任何非白名单方法。
- **EIP-1898 标签**：
  所有状态调用绑定头部哈希：`{"blockHash": head["hash"], "requireCanonical": True}`，保证状态一致性。

### 2.3 严苛健康门（Gate）与停机准则
在**每一次**网络请求（API poll 或 RPC call）之前，必须执行 fresh 健康核查：
1. **P4 窗口存在**：`P4_WINDOW` 文件存在，立即 `P4_WINDOW_STOP`；
2. **磁盘空间不足**：根分区 `f_bavail / f_blocks <= 0.15`（剩余空间 $\le 15\%$），立即 `ROOT_DISK_STOP`；
3. **健康凭据丢失**：`health.json` 不存在，立即 `HEALTH_FILE_MISSING_STOP`；
4. **健康凭据过期**：当前时间与 `timestamp_wall` 差值 $> 1.0\text{s}$ 或 $< 0\text{s}$，立即 `HEALTH_AGE_EXPIRED_STOP`；
5. **健康状态失效**：`healthy` 不为 `True` 或 `fail_closed == True`，立即 `HEALTH_UNHEALTHY_STOP`；
6. **Feed 延迟超标**：`feedlag > 1.0\text{s}`，立即 `FEEDLAG_EXCEEDED_STOP`；
7. **Backlog 阻塞**：`backlog == True`，立即 `BACKLOG_STOP`；
8. **预算超额**：
   - 最大时长：3600s；
   - 最大订单数：100 笔；
   - 最大总 RPC：5000 次；
   - 单订单预算上限：25s clamp；
   - 单次 RPC call 超时：$\le 5\text{s}$ 且 clamp 剩余预算；
   - API 429 或 transport 异常：立即停机无 retry。

### 2.4 两阶段时序联动（Quoter 成功 -> AMM 6getter）
- 触发条件：**当且仅当** Nonce 未被占用（clear）且 Quoter 报价成功返回非空时，触发 AMM 抓取；
- 抓取范围限制：
  - 匹配显式输入目录（Catalog），最多探测 2 个池；
  - 每个池抓取 6getter（`slot0`, `liquidity`, `fee`, `tickSpacing`, `token0`, `token1`）+ 最多 3 个 `tickBitmap` 字 + 最多 8 个 `ticks`；
  - 单订单总 RPC $\le 80$ 次且总时长 $\le 25\text{s}$；
  - 无目录输入时，严格记录 `EMPTY_LOCAL_CATALOG`，绝不虚构流动性或利润判词。

---

## 3. 测试覆盖与验证结果（12/12 全部通过）

测试套件位于 `tests/test_t009_node_paired_capture.py`，采用依赖注入（Injected Providers）方式测试，完全不发起外部网络连接，且测试目录保留于外部 `TMPDIR`（无任何 unlink/rmtree 删除操作）。

| 测试用例名称 | 测试目标与触发条件 | 预期判定 | 测试结果 |
| :--- | :--- | :--- | :--- |
| `test_pure_keccak_against_vectors` | 验证纯 Python Keccak-256 标准测试向量 | 与标准哈希一致（选择器 0x41d88d69 等） | **PASSED** |
| `test_nonce_bitmap_bit_arithmetic` | Permit2 nonceBitmap 字解码与位运算 | 位占用与未占用位判定精确翻转 | **PASSED** |
| `test_malformed_abi_and_shape` | 错误 ChainId、短字节序、异常签名长度 | 拒识并精确抛出对应错误类别 | **PASSED** |
| `test_rpc_id_mismatch` | RPC 返回 ID 与请求 ID 不匹配 | 精确抛出 `RPC_ID_MISMATCH` | **PASSED** |
| `test_root_disk_threshold_stop` | 根分区剩余空间比例 $\le 15\%$ | 立即触发 `ROOT_DISK_STOP` | **PASSED** |
| `test_p4_window_stop` | `P4_WINDOW` 标记文件存在 | 立即触发 `P4_WINDOW_STOP` | **PASSED** |
| `test_missing_or_expired_health` | 缺失 health.json、age > 1s、fail_closed | 立即触发对应健康门停机 | **PASSED** |
| `test_api_429_stop_no_retry` | 公共 API 返回 HTTP 429 速率限制 | 立即停机且严格 0 次重试 | **PASSED** |
| `test_deadline_clamps_and_overbudget` | 达到最大 RPC 配额或 25s 预算耗尽 | 预算钳位停止并抛出 `RPC_BUDGET_STOP` | **PASSED** |
| `test_taxunknown_and_empty_local_catalog` | Nonce clear 且 Quoter 成功但无 catalog | 记录 `EMPTY_LOCAL_CATALOG` 无虚构 | **PASSED** |
| `test_two_stage_chronology_quoter_to_amm` | 验证两阶段时序：Quoter 成功后触发 AMM | 时间戳严格单调递增，Quoter 优先 | **PASSED** |
| `test_real_two_orders_offline_codec_demo` | 历史 2 笔真实成交订单（0xae6a0923... / 0x1810589f...）离线解码 | 成功解码并生成正确 calldata | **PASSED** |

---

## 4. 历史捕获证据回测与无偏裁决计算

通过 `tools/chain_census/t009_node_paired_capture.py --eval-captures` 对已存历史证据 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_fresh_quoter_capture_direct/order_captures.jsonl` 进行独立回测分析：

### 4.1 数值指标明细（无形容词计算）
- **读取总订单数**：$n = 30$；
- **完整记录数**：$n = 30$；
- **不完整记录数**：$n = 0$；
- **Permit2 Nonce 已占用（NONCE_USED）笔数**：$n = 26$（占比 $86.67\%$）；
- **Quoter 成功抓取笔数**：$n = 4$（占比 $13.33\%$）；
- **Quoter 失败笔数**：$n = 0$；
- **AMM 抓取记录数**：$n = 0$；
- **空本地目录记录数（EMPTY_LOCAL_CATALOG）**：$n = 0$；
- **总 RPC 次数**：$240$ 次（基线 8 次 $\times 30$ 笔）；
- **有效未占用订单数（eligible_clear）**：$n = 4$；
- **有效性统计阈值**：$5$；
- **距阈值差值**：$\Delta = 4 - 5 = -1$。

### 4.2 判据退化声明与拼装结论
```text
读取总订单数 n=30，完整记录数 n=30，不完整数 n=0；
Permit2 Nonce 已占用 (NONCE_USED) 笔数 n=26 (占比 86.67%)；
Quoter 成功抓取笔数 n=4 (占比 13.33%)，失败笔数 n=0；
AMM 抓取记录数 n=0，空目录记录数 (EMPTY_LOCAL_CATALOG) n=0；
有效未占用订单数 (eligible_clear) n=4，对比有效性阈值 5 差值为 -1；
判据退化声明: 样本容量不足 (n=4 < 5)，显式标记 DEGENERATE 并排除出总判，负向结论符合事实预期，无虚构数据。
```

---

## 5. 缺失输入（Missing Inputs）说明与后续主代理操作

由于当前处于 Worker 离线测试阶段，以下运行时输入尚未就绪：
1. **LIVE_NODE_GATE_18600_FRESH_INSTANCE**：远程 Node 18600 门禁实例未启动（旧 12:26 窗口已正常结束，禁止重启或延长旧失败 scope）；
2. **NEW_HEALTH_JSON_WITH_TIMESTAMP_WALL_WITHIN_1S**：远程健康心跳文件未在新窗口中生成。

**主代理执行路径**：
1. 审核本采集器脚本与测试结果；
2. 在 Node 同机启动新健康门及 18600 端口实例；
3. 执行采集命令：
   ```bash
   python3 tools/chain_census/t009_node_paired_capture.py \
       --out-dir "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_nodepairedcapture" \
       --max-duration 3600 \
       --max-orders 100 \
       --max-rpc 5000 \
       --catalog-path "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/registry_refresh_20261003/stage/pools_whitelist.20261005a.json"
   ```
