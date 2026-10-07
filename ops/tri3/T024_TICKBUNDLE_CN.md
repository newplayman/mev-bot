# T024: 基于固定区块哈希 EIP-1898 局部 Tick-State Bundle 采集器原型规范与设计文档

## 1. 假设与背景

### 1.1 独立实际测量假设
在 Uniswap V3 的流动性状态感知中，如果仅采集全局 `slot0()` 或单一池元数据（如 T010 所示），无法获得当前活跃价格区间两侧的精确离散流动性深度分布；但若尝试在链上全量扫描所有 tickBitmap 或遍历全量 ticks，将导致极其高昂的 RPC 子调用开销、延迟膨胀以及超出节点近端保留窗口的风险。
本项 T024 提出并实现全新假设与采集器原型：
> **核心假设**：在单次会话中，先通过单个固定区块哈希（pinned blockhash）配合 EIP-1898 规范读取池核心元数据（确定当前 tick 与 tickSpacing），继而在同区块哈希下定向批量读取当前价格中心 word 及其左右相邻的局部 3 个 word（共 768 个 tick 槽位）的 `tickBitmap(int16)`，最后从位图中高效解码出已初始化的 tick 索引，并在同哈希下受限批量提取至多 32 个 `ticks(int24)` 详细状态。该方案能够在严格的调用预算与时间预算内，原子一致地捕获当前价格附近的局部订单薄深度。

### 1.2 认证边界声明
- **局部 3-Word 覆盖范围**：本采集器仅对中心 word 及其左右各 1 个相邻 word 进行定向采样（共 3 个 word），当池内流动性分布跨度较大或初始化 tick 数量超过 32 个时，采集器显式记录截断标记（`is_truncated = True`），因此**不构成全池完整 Tick 状态证明**。
- **只读静态自洽性认证**：本采集仅认证同块静态数据的存在性与自洽性，**不构成链上可执行套利净利润（executable EV）保证**，亦不包含价格滑点后跨越超出 3-word 范围的动态穿越模拟。

---

## 2. 测量架构与严格安全护栏

### 2.1 驱动与网络限制
- **严格 RPC 端点**：默认且仅限 `http://127.0.0.1:18600`，绝不回退至 8547 或其它节点，任何未授权端点直接拒绝。
- **链 ID 白名单约束**：强制校验 RPC `eth_chainId` 必须为 `4663`（十六进制 `0x1237`），非 4663 立即抛出 `ChainIdMismatchError` 阻断。
- **强制健康守卫**：每次 RPC 调度前，必须重新校验 `--health-file`：
  - 鲜度要求：文件时间戳年龄必须 $\le 1.0\text{ s}$（差值 $> 0\text{ s}$ 且 $\le 1.0\text{ s}$）。
  - 禁止未来时间戳：当前时间领先超过 $0.5\text{ s}$ 直接判为非法。
  - 严禁宽泛类型：时间戳必须为有限数值，严禁 `bool`、`NaN`、`inf`。
  - 状态对齐：必须 `healthy == True` 且状态显式包含 `ALIGNED` 或 `aligned == True`。
  - 故障闭合（Fail-Closed）：任何异常均在向网络发包前阻断，抛出 `UnhealthyFailClosedError`。
- **P4 暂停守卫**：检测到 `--pause-file` 存在时，立即退出 `sys.exit(42)`，不设自动恢复。
- **预算硬上限**：
  - 墙上时钟预算 $\le 60.0\text{ s}$（超时抛出 `WallBudgetExceededError`）。
  - 总 RPC 子调用次数预算 $\le 200$ 次（包含单次查询与批处理子调用，超限抛出 `SubcallBudgetExceededError`）。
  - 最大初始化 Tick 提取数 $\le 32$（超限自动截断并在元数据中显式记录）。
- **禁止文件删除**：遵循规范，全流程严禁调用 `os.unlink` / `shutil.rmtree` / `os.remove` / `TemporaryDirectory`；临时 fixture 写入外部 `tempfile.mkdtemp` 目录并永久保留。

### 2.2 方法白名单与 EIP-1898 规范
白名单仅允许 4 项只读 RPC 方法：
- `eth_blockNumber`
- `eth_getBlockByNumber`
- `eth_call`
- `eth_chainId`

严禁任何交易发送、私钥签名、账户查询或状态覆写操作。

---

## 3. ABI 编解码与批处理流程

### 3.1 函数选择器计算
通过本地 Keccak-256（支持 `Cryptodome` 及纯 Python 回退实现）离线计算：
- `slot0()`: `0x3850c7bd`
- `liquidity()`: `0x1a686502`
- `fee()`: `0xddca3f43`
- `tickSpacing()`: `0xd0c93a7c`
- `token0()`: `0x0dfe1681`
- `token1()`: `0xd21220a7`
- `tickBitmap(int16)`: `0x5339c296`
- `ticks(int24)`: `0xf30dba93`

### 3.2 符号扩展与局部 Word 定位算法
1. **压缩 Tick 计算**：
   根据 Uniswap V3 数学规范，压缩 tick 采用向下取整除法（floor division）：
   $$\text{compressed} = \lfloor \text{tick} / \text{tickSpacing} \rfloor$$
2. **中心 Word 与局部 3 Words**：
   $$\text{word\_pos} = \text{compressed} \gg 8$$
   局部相邻 3 个 word 取值范围：
   $$[\text{word\_pos} - 1, \text{word\_pos}, \text{word\_pos} + 1]$$
   有效边界必须符合 EVM `int16`（$[-32768, 32767]$）。
3. **Calldata 补码编码**：
   - `int16`：转换为 256 位补码并左侧填充 0/f 至 64 个十六进制字符。
   - `int24`：转换为 256 位补码并左侧填充至 64 个十六进制字符。

### 3.3 四步批处理与状态捕获流程
- **Preflight & 基准块捕获**：
  验证 `eth_chainId` 为 4663，通过 `eth_getBlockByNumber("latest", false)` 锁定当前基准高度 $N$ 及其区块哈希 $H$。锁定块引用：`{"blockHash": H, "requireCanonical": true}`。
- **Batch 1（核心元数据批次）**：
  单批次 12 个 `eth_call` 查询 2 个池的 `slot0, liquidity, fee, tickSpacing, token0, token1`。严格静态解码并提取当前 tick 与 tickSpacing。
- **Batch 2（局部 3-Word 位图批次）**：
  同一哈希 $H$ 下，单批次 6 个 `eth_call` 查询 2 个池各 3 个 word 的 `tickBitmap(int16)`。解码为 256 位无符号整数。
- **Batch 3（受限已初始化 Ticks 批次）**：
  按位扫描位图（bit $0 \dots 255$ 为 1 时表示该 tick 已初始化）：
  $$\text{actual\_tick} = ((\text{word\_pos} \ll 8) \mid \text{bit}) \times \text{tickSpacing}$$
  若总数超过 32，截断至 32 个。在同一哈希 $H$ 下发起 `ticks(int24)` 批量查询。严格解码 8 个 32-byte 字，严密区分有效 8 字结构与未知/残缺 ABI 结构。
- **Batch 4（区块哈希复验与头块跨度）**：
  在时钟预算内，重新查询基准高度 $N$ 的区块哈希。若前后哈希不匹配或未能复验，裁决结果标记为 `UNKNOWN`。

---

## 4. 判据退化自检与动态结论组装

### 4.1 动态组装规则
- **禁止硬编码死句**：脚本中没有任何预置的静态结论文本，所有句子根据实际解码结果、差值、状态变量动态拼装，能够随输入数据即时翻转。
- **禁止形容词替代计算**：所有评估必须明确指出计划值、实际解码值与差值（例如：计划 12，成功 12/12，差值 0）。
- **可接受负向结论**：明确将 `PARTIAL_UNKNOWN_DECODE_DEFICIT`、`UNKNOWN_HASH_UNVERIFIED` 作为预期合规状态，不作任何粉饰。

### 4.2 退化检测（Degeneracy Detection）
若满足以下任意条件，系统将 `is_degenerate` 置为 `True`，并在 `degenerate_reasons` 中记录，排除出总判定：
1. 评估池数量为 0（分母为 0）。
2. 在局部 3 个 word 中未检索到任何已初始化的 tick（`total_initialized_ticks_found == 0`）。
3. 任何核心调用或位图调用失败。

---

## 5. Primary 部署运行规范

### 5.1 运行前置条件
1. **P4 预检**：必须确保节点 RPC 端口 18600 已就绪，无活跃写冲突。
2. **只读约束**：严禁自动拉起后台服务，严禁进行任何交易签名、资金调用、私钥暴露或环境导出。
3. **零外部依赖**：仅依赖标准 Python 3 环境（优先使用现有 `Cryptodome`，内建纯 Python keccak-256 回退）。

### 5.2 启动命令参考
- 离线/Worker 纯注入模式（安全默认）：
  ```bash
  python3 tools/chain_census/t024_tickbundle.py \
    --out "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T024_tickbundle/T024_tickbundle_offline.json"
  ```
- Primary 授权真实只读采集模式：
  ```bash
  python3 tools/chain_census/t024_tickbundle.py \
    --execute-primary-rpc \
    --health-file "/path/to/health_sentinel.json" \
    --pause-file "/path/to/RPC_PAUSE" \
    --out "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T024_tickbundle/T024_tickbundle_actual.json"
  ```

---

## 6. 测试与交付证明

自动化离线测试套件执行：
```bash
python3 -m unittest -v test_t024_tickbundle.py
```
- 测试用例数：14 项
- 失败数：0 项（100% 通过）
- 耗时：$\approx 0.047\text{ s}$
- 临时夹具：全部存放于外部 `TMPDIR` 下，无任何文件删除行为。
