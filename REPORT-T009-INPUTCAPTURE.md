# [DONE] T009 公开订单原件独立复核旁证保存器已完成全测交付；等待父 SOURCE_ACCEPTANCE 契约

## 1. 交付概况与校验清单

- **工作树与分支**：`wt-census-t010-t009inputcapture`（基 `fd50b0b7c1a728fd849fb285b6ba5a612f28000a`，当前提交 `a0cd2384ee9b3ec4efc58da7cbbe9c4b2c1f760e`，分支 `r20/census-t009inputcapture`）
- **源码文件**：`tools/chain_census/t009_input_capture.py`
  - SHA256：`c454c7f0d36f39559f78dff61a31dfa5ef98e25ee22ed80ec1d776675451cc60`
- **测试文件**：`tests/test_t009_input_capture.py`
  - SHA256：`3f04d60c0dc17329243cff1dbbe5ced336f3e8fb31ec33b1175578846cc970a0`
- **交付打包**：`t009_inputcapture_bundle.tar.gz`
  - SHA256：`e6a3a86c369b56f5e8758bfb8752b31df24511c6e98e4458261b664be9e21163`
- **交付物路径**：
  - `ops` 路径：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/inputcapture/`
  - 根路径：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/T009_shadowfill/inputcapture/`
  - 包含文件：`delivery.json`、`SAFETY_REVIEW.json`、`STARTUP_CONTRACT.json`、`T009_INPUT_CAPTURE_MANUAL_CN.md`、`INITIAL_CORRELATION_REPORT.json`、`t009_inputcapture_bundle.tar.gz`

---

## 2. 自动化测试执行结果（真 Loopback 测试）

执行命令：`python3 -m pytest tests/test_t009_input_capture.py -v`
测试通过统计：**10 / 10 全部通过（通过率 100%，耗时 6.10s）**

| 测试编号 | 测试用例名 | 验证范围与断言结果 |
|---|---|---|
| 1 | `test_strict_rate_limiting_loopback` | 连续请求间隔 $\ge 1.0\text{s}$，限频严格 $\le 1.0\text{ RPS}$，实测间隔 $0.98\text{s} \sim 1.01\text{s}$，PASS |
| 2 | `test_timestamp_recording_accuracy` | 精确记录网络时钟 $t_{req\_start} \le t_{resp\_start} \le t_{resp\_end}$，排除前置节流，PASS |
| 3 | `test_oversize_response_handling` | 报文超过 2MB（标头超限及流超限）触发安全隔离与错误落盘，PASS |
| 4 | `test_schema_and_http_error_logging` | HTTP 500、非法 JSON、字段缺失均安全落盘至 `capture_errors.jsonl`，PASS |
| 5 | `test_raw_order_fields_extraction_and_deduplication` | 提取 raw `encodedOrder`/`signature`/`nonce`/`quoteId`/`orderHash`，按 sha256 去重写入 `bodies/`，PASS |
| 6 | `test_pre_request_guards_owner_p4_health_disk` | 五重守门（owner 异常、health 超时 $>1\text{s}$、P4 标记、根盘 $>85\%$、硬截止到达）立即退出，PASS |
| 7 | `test_forbidden_feed_assertion` | 直连官方 feed 域名触发 `PermissionError`，PASS |
| 8 | `test_correlation_and_dynamic_verdicts` | 关联计算时间差，无原件标 UNKNOWN，小样本 $n<5$ 标 DEGENERATE，零形容词，PASS |
| 9 | `test_security_invariants_no_delete_no_rpc_no_ws` | 静态检查零文件删除调用（无 `os.remove` 等）、零 RPC 方法、零 WebSocket，PASS |
| 10 | `test_owner_stopped_immediate_exit` | owner 处于 STOPPED 时立即退出且零网络请求发出，PASS |

**推荐父级抽测项**（按父只抽 1–2 tests 契约）：
1. `tests/test_t009_input_capture.py::test_strict_rate_limiting_loopback`
2. `tests/test_t009_input_capture.py::test_pre_request_guards_owner_p4_health_disk`

---

## 3. 节点现状核查与首轮关联对账事实

1. **节点实际运行状态只读核查**：
   - 检查文件：`/data/census_work/T009_nodeactivate_luna_v6_20261008T1702Z/run/owner_state.json`
   - 实测状态：`"status": "STOPPED"`, `"exit_reason": "COLLECTOR_EXIT_0"`
   - 停机时刻：`owner_finished_epoch = 1791479304.9225125`（约 17:08:24Z，运行约 295 秒）
   - 停机原因（查 collector 日志尾部）：
     `"NEWHEAD_CONSUMER_LAG_OUT_OF_RANGE:2.078s:limit=2.000s"`
   - 根盘使用率：30G / 48G（使用率 63%，满足 $\le 85\%$）
2. **旁证单次探测事实（Once Probe）**：
   - 于 `1791479922.029`（17:18:42Z）捕获到 2 笔公开 Dutch_V3 订单原件：
     - `0x49fa76a5703b12775bbd88015dbec7269fc0e04bead0799a8fa27e8ab62dbcb3`（nonce: `1993348602...`）
     - `0x1ec3b87b8c20e7cb6de0995724124a69db94ab05883d52f3f479ad562ec6d40b`（nonce: `7540138994...`）
   - 完整保存了 2 笔订单的原始 `encoded_order`（16 进制全长原文）、`signature`、`nonce`、`quote_id`，落盘于 `evidence/sample_witness_capture/bodies/c9576e6d...json`，填补了原 collector 仅记录 present 旗标的独立复核缺口。
3. **关联分析结论（基于真实采集证据）**：
   - 对比 collector 的 295 条 API 轮询记录与 53 条 evaluations：
   - 总唯一订单数：6 笔；
   - 共同订单数：0 笔；
   - collector 独有：4 笔（采集于 17:03:29Z 至 17:08:24Z，仅有 present 旗标）；
   - witness 独有：2 笔（采集于 17:18:42Z，由于 collector 已停机，属于 collector 漏采的后续订单）；
   - 动态判据输出：
     `"all_orders_count=6; common_orders_count=0; witness_only_count=2; collector_only_count=4; SAMPLE_DEGENERATE:n_common=0<5:EXCLUDED_FROM_DECISION"`
   - 严格遵循三大禁令：
     - 判定退化自动显式标为 `SAMPLE_DEGENERATE` 并排除出总判；
     - 零形容词替代计算；
     - 不因 API 返回空单判定无机会，不分析净 EV 为 0。

---

## 4. 阶段结论与下一步契约

- **安全状态**：代码构建与所有测试 100% 在 Mac 外置盘完成。未在节点执行任何 pip、build 或 codeagent 动作。
- **守门状态**：在父级出具准确 `SOURCE_ACCEPTANCE.json` 且 source SHA 匹配之前，**绝不在节点执行 stage 或 start**。
- **交付就绪**：完整交付包、安全审查报告、启动合同与测试套件均已就绪，随时供父级抽测验收。
