# T009 公开订单原件独立复核旁证保存器操作手册

## 1. 架构定位与安全硬线

1. **旁证保存定位**：
   - 本程序（`tools/chain_census/t009_input_capture.py`）仅作为 UniswapX 链下公开 Dutch_V3 订单的独立旁证保存器（Independent Witness）。
   - **不是第二套影子引擎（No Second Shadow Engine）**：不执行订单模拟、不进行链上路径搜索。
   - **不修改/重启现有服务**：不碰现有 owner、gate supervisor、collector、nitro 容器或相关 systemd 单元。
   - **不伪造因果关系**：旁证记录的第一接收时刻（`response_end_epoch`）严格标为独立旁证时间，绝不伪造为 collector firstseen。
   - **不解释为 collector 原输入**：数据源分类标记为 `INDEPENDENT_WITNESS_RAW_CAPTURE`，`is_collector_input = false`。
2. **安全纪律硬线**：
   - 严禁读取任何私钥、钱包、助记词或秘密信息。本程序仅提取链上已公开签名的订单原文（`encodedOrder`、`signature`、`orderHash`、`nonce` 等）。
   - 严禁发出任何修改链状态的交易，不签名，不转账，零资金交互。
   - 绝不删除任何文件（代码库内零 `os.remove`、零 `os.unlink`、零 `shutil.rmtree`）。
   - 严格遵守官方 Feed 禁令：内嵌 `assert_no_forbidden_feed`，禁止直连 `feed.mainnet.chain.robinhood.com`。
   - 零 RPC、零 WebSocket：本程序为 100% 独立的无状态 HTTPS 客户端，不向节点 RPC 发送请求，不占用 18600 或 8548 连接。

---

## 2. 接口与限频规则

- **公开端点**：
  `https://api.uniswap.org/v2/orders?orderStatus=open&chainId=4663&orderType=Dutch_V3&limit=50`
- **速率限制（Rate Limit）**：
  - 本程序单进程严格限制网络请求间隔 $\ge 1.0$ 秒（即严格 $\le 1.0$ RPS）。
  - 精确记录真实网络生命周期时间戳：
    - `request_start_epoch`：实际发起网络连接时刻（排除节流 sleep 耗时）；
    - `response_start_epoch`：收到 HTTP 响应头时刻；
    - `response_end_epoch`：读取完响应体时刻；
    - `network_roundtrip_ms`：$(response\_end\_epoch - request\_start\_epoch) \times 1000$。
  - 与既有 collector（约 1 RPS）合计总速率 $\le 2.0 \text{ RPS} \le 4.0 \text{ RPS}$，符合 API 规范。
- **报文上限与错误隔离**：
  - HTTP 响应体上限严格设定为 2MB（`2,097,152` 字节）。若 `Content-Length > 2MB` 或读取数据流超限，记录 `OVERSIZE_BODY` 并安全中止解析。
  - HTTP 非 200 响应、非法 JSON、非标准 schema 均落盘至 `capture_errors.jsonl`。
- **原件提取与落盘**：
  - 提取字段：`order_hash`、`encoded_order`（raw hex）、`signature`、`nonce`、`quote_id`、`created_at`、`chain_id`。
  - Body 去重：按原始响应报文的 SHA256 哈希去重保存至 `bodies/<sha256>.json`。
  - 索引记录：向 `capture_index.jsonl` 追加结构化索引行。

---

## 3. 请求前置护栏（Pre-request Guards）

在每次发起网络请求前，强制调用 `check_pre_request_guards` 执行五重只读检查：
1. **v6 机器 Owner 状态**：
   读取 `owner_state.json`，核验 `owner_pid`（如 554354）且 `status == "COLLECTOR_RUNNING"`。若处于 `STOPPED`、`WAITING` 或任何未知状态，立即终止（`OWNER_NOT_RUNNING`）。
2. **fresh1 节点健康文件**：
   读取 `health.json`，核验 `healthy is True` 且 `timestamp_wall` 延迟 $\le 1.0$ 秒。若超时或不健康，立即终止。
3. **P4 时段标记**：
   检查 `/data/census_work/P4_WINDOW`，若存在立即终止（`P4_WINDOW_DETECTED`）。
4. **根磁盘空间（root <= 85%）**：
   检查根目录可用空间比例 $\ge 15\%$。若使用率 $> 85\%$，立即终止。
5. **绝对截止时间**：
   硬截止时间 `2026-10-08T20:10:00Z`（epoch `1791490200.0`，最晚不超 00:30Z）。超时立即终止。

**终止原则**：一旦任何守门条件失败，进程记录状态到 `witness_state.json` 后退出，**绝不自动重启**，不发 RPC/WS，不造历史。

---

## 4. 关联分析与三大禁令落地

提供 `correlate` 命令比对旁证原件与 collector 采集数据：
```bash
python3 tools/chain_census/t009_input_capture.py correlate \
  --witness-index /path/to/capture_index.jsonl \
  --collector-api-evidence /path/to/api_poll_evidence.jsonl \
  --evaluations-evidence /path/to/evaluations.jsonl \
  --out-report /path/to/correlation_report.json
```

### 三大禁令遵守规范：
1. **禁止预先写死结论性句子**：
   所有输出 verdict 由数值变量动态拼装（如 `all_orders_count={n}; common_orders_count={c}...`），随着输入数据翻转，明确不粉饰负向结果。
2. **禁止用形容词替代计算**：
   严禁使用“一致”、“接近”、“稳健”等修饰词。所有差值均给出确切数字（如 `p50_seconds`、`min_seconds`、`max_seconds`）；若无法计算，显式写明原因。
3. **判据退化自动识别（DEGENERATE）**：
   若共同订单数 $n < 5$ 或分母为 0，程序显式标记 `SAMPLE_DEGENERATE:n_common={n}<5:EXCLUDED_FROM_DECISION`，从最终决策汇总中剔除。
4. **业务事实界定**：
   - 缺少原件时标记 `UNKNOWN`；
   - 确认已使用的 nonce 标记 `NON_FILLABLE`；
   - API 返回空订单列表时不认证为“无机会”；
   - 不在未捕获到完整原件或未测算 exactcall gas 时将净 EV 分析为 0。

---

## 5. 运维操作命令与 STOP 指南

### 1) 本地/Loopback 测试命令（Explicit Test Mode）
```bash
# 仅供 Mac/本地 loopback 测试使用，明确 --test-mode 且仅允许 127.0.0.1/localhost 注入；节点生产严禁 --test-mode
python3 tools/chain_census/t009_input_capture.py run \
  --test-mode \
  --api-url "http://127.0.0.1:8080/v2/orders" \
  --out-dir evidence/sample_witness_capture \
  --no-disk-check
```

### 2) 节点生产 stage 与参数化启动命令（须待新 run identity 且父签 SOURCE_ACCEPTANCE）
在父级发出准确 `SOURCE_ACCEPTANCE.json` 且 source SHA 精准匹配后：
> **重要警示**：当前旧 v6 已停机（运行 294.703 秒后处于 STOPPED，`status="STOPPED"`），严禁启动旧 v6 旁证或伪称当前 healthy。
> 必须等待新 T009 lagrepair 修复完成生成全新父 run identity 后，再将真实活跃的 PID 与路径参数注入以下启动模板：

```bash
# 1. stage 包解压到 /data 唯一独立目录（禁止任意目录，禁止覆盖原件）
mkdir -p /data/census_work/T009_inputcapture_witness
tar -xzf /data/census_work/t009_inputcapture_bundle.tar.gz -C /data/census_work/T009_inputcapture_witness/

# 2. nice 19 有界后台启动（写入独立 pid 和 log；强制固定公开 API，强制 /data 目录，强制磁盘守门）
# 占位符说明：${NEW_OWNER_RUN_DIR}、${ACTUAL_OWNER_PID}、${ACTUAL_COLLECTOR_PID}、${DEADLINE_EPOCH}
nice -n 19 /usr/bin/python3 -u /data/census_work/T009_inputcapture_witness/tools/chain_census/t009_input_capture.py run \
  --out-dir "/data/census_work/T009_inputcapture_witness/run" \
  --owner-state-file "${NEW_OWNER_RUN_DIR}/owner_state.json" \
  --health-file "${NEW_OWNER_RUN_DIR}/health.json" \
  --p4-marker "/data/census_work/P4_WINDOW" \
  --expected-owner-pid ${ACTUAL_OWNER_PID} \
  --expected-collector-pid ${ACTUAL_COLLECTOR_PID} \
  --hard-deadline-epoch ${DEADLINE_EPOCH} > /data/census_work/T009_inputcapture_witness/witness.stdout.log 2>&1 &
```

### 3) 停止与状态检查（STOP 指南）
- **查看状态**：
  读取 `/data/census_work/T009_inputcapture_witness/run/witness_state.json`。
- **正常守门自律停止**：
  在限速 sleep 之后、每次实际发起网络请求前，强制再次校验全部守门：
  若 owner 停止/死亡、health 变旧（$>1.0\text{s}$）/未来时间/损坏、P4 创建/stat 失败、根盘 $>85\%$ 或 total $\le 0$、硬截止到达，程序自动安全退出并写 `witness_state.json`（`status="STOPPED"`），且 HTTP 请求计数严格为 0，绝不干扰其他服务。
- **应急手动停止（保持仅停止自身有界进程，绝不影响 collector）**：
  ```bash
  kill $(pgrep -f "t009_input_capture.py")
  ```
- **40min 前台守护纪律**：
  本批优先源码闭合与交付物齐备，node 不写不 start；前台 worker 退出时不向后台进程发送 SIGKILL。
