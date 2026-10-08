# T-007 影子扩展前向预飞与真实输入清单分析报告 (TASK_STATUS.md)

**任务代号**：T-007  
**交付模式**：预飞/真实输入清单交付，不启动任何 engine / RPC / gate / 构建 / 服务。  
**交付状态**：**[DONE / STOP]**  
**时间戳**：2026-10-08T22:50:30+08:00 (本地) / 2026-10-08T14:50:30Z (UTC)  
**当前工作树分支**：`r20/census-t007-preflight`  
**提交 SHA**：`569ff4f60a72022379c2f608901106e1550e9181`  
**工作树状态**：干净 (Working tree clean，无未跟踪文件，无其他分支改动)  

---

## 一、三级阅读证据与事实核对

### 1.1 本机 T018 证据与节点 Block-Final 二进制核对
依据：
- `B/ops/t2/p4/REPORT-T018.md`（第 20 行）
- `B/ops/rusthot/SHADOW_FILLSIM_R2_CN.md`（第 15–17 行）
- `B/ops/t2/p4/T018-logs/experiment_config.json`（第 17–21 行）
- `B/ops/t2/p4/T018-logs/shadow-config-identity-1ba20f331c22.json`

| 检验项 | 期望值 (来自 T018 证据) | 节点实测值 (只读 SSH 命令输出) | 差值与判定 |
|---|---|---|---|
| **源码 Commit** | `9c6884f0f1c923ffa84c197da8913b9856125939` | `9c6884f0f1c923ffa84c197da8913b9856125939` | 差值=0 (一致) |
| **节点二进制路径** | `/home/ubuntu/hotpath/t018_build_9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow` | `/home/ubuntu/hotpath/t018_build_9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow` | 路径存在 |
| **完整 SHA256** | `8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab` | `8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab` | 差值=0 (64位全等) |
| **文件大小** | `10664896` 字节 | `10664896` 字节 (`stat` 验证) | 差值=0 (一致) |

### 1.2 节点输入清单路径推导与 SHA256 核验
推导自 `experiment_config.json`，输入基准目录为 `/home/ubuntu/hotpath/t018_inputs_601901e86935/`：

| 输入文件名 | T018 记录 SHA256 | 节点现场 `sha256sum` | 现场大小 (字节) | 差值 |
|---|---|---|---|---|
| `watchlist.json` | `83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3` | `83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3` | 2,421,585 | 0 |
| `pool_whitelist.json` | `73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308` | `73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308` | 236,828 | 0 |
| `pair_persistence.json` | `ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61` | `ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61` | 54,230,145 | 0 |
| `plan_config.json` | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` | 797 | 0 |
| `tax_cache.json` | `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc` | `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc` | 600,536 | 0 |

---

## 二、节点环境与安全护栏实查 (SCOPE 2)

执行授权只读检查命令，严格禁止 RPC，禁止运行 agent / 部署 / 构建 / 停止生产。

1. **P4 窗口存在性检查**：
   - 检查路径：`/tmp/*P4*`、`/data/*P4*`、`/home/ubuntu/*P4*`、`/data/census_work/P4_WINDOW`
   - 实测结果：全部 `ABSENT` (不存在)。
   - 对账依据：`CURRENT_DECISION_STATE.json` (最新时间戳 `2026-10-08T14:35:00Z`) 明确记录 `user_windows_active: false`，`rh_engine_shadow_allowed: true`。
2. **根盘容量与占用率**：
   - 实测：`Filesystem /dev/root Size 48G, Used 30G, Avail 18G, Use% 63%`
   - 判定标准：根盘使用率 <= 85%
   - 实测数值：63% <= 85%，安全余量为 22% (可用 18G)。
3. **系统负载与影子/构建冲突检查**：
   - 节点负载：`loadavg: 0.44 0.41 0.62`
   - 冲突进程核查 (`ps -eo pid,ppid,user,comm,etime,%cpu,%mem,stat`)：
     - `rh-engine`: 0 个
     - `cargo`: 0 个
     - `rustc`: 0 个
     - `supervisor`: 0 个
     - `fillsim`: 0 个
     - `sampler`: 0 个
   - 判定：无任何影子研究、构建或 CPU 冲突进程。
4. **own 旧任务状态检查**：
   - 路径：`R=/data/census_work/t009_uniswapx_nodepaired_20261008T1250Z`
   - `gate_final.json`：`started_epoch: 1791465851.956`, `finished_epoch: 1791469752.914` (运行 3900.958s，自然到期退出)；`children.log_guard exit 0`, `children.observer exit -15`, `children.gate exit -15`, `p4: false`。
   - `health.json`：`healthy: true`, `status: ALIGNED_HEALTHY`, `feed_age_s: 0.039`, `node_age_s: 0.076`。
   - 判定：自有旧进程已自然收尾，无残留孤儿进程。本项目未重启。

---

## 三、集合运算与清单分析 (SCOPE 3 & 4)

拉回原件至 `B/ops/t2/census/T007_shadow_expansion/preflight/`，不可覆盖原件，并执行严格集合运算：

### 3.1 集合代数与守恒律验证
- 白名单总量 ($|W_{list}|$): **3674**（无格式畸变，无重复项，包含 848 个 V2/V3 池与 2826 个 V4 池）
- 当前监视名单总量 ($|W_{atch}|$): **3023**（无格式畸变，无重复项，包含 720 个 V2/V3 池与 2303 个 V4 池）
- 交集 ($|W_{list} \cap W_{atch}|$): **2938**
- **差集** ($|W_{list} \setminus W_{atch}|$): **736**（其中包含 212 个 V2/V3 池与 524 个 V4 池）
  - 恒等式：$2938 + 736 = 3674$
  - 守恒差值：$2938 + 736 - 3674 = 0$ (**严格守恒**)
- 监视名单反差集 ($|W_{atch} \setminus W_{list}|$): **85**

### 3.2 差集元数据覆盖度诊断
- 差集总数：**736** 个池
- **具备有效元数据 (Resolved)**：**78** 个池（来自候选标准扩展 `extended78_watchlist.json`，包含完整的 token0, token1, fee, pool_type, venue 等）
- **缺失元数据 (Unresolved)**：**658** 个池（标记为 `UNKNOWN_METADATA_UNRESOLVED`，禁止伪造支持）
- 元数据覆盖率：$\frac{78}{736} = 10.5978\%$

### 3.3 税率缓存 (tax_cache.json) 覆盖与状态分析
- 缓存条目总量：443 个 slots, 1524 个 tax_results（状态全部为 `OK`，`deficit_bps: 0.0`）
- 缓存覆盖的独立代币地址数：**490** 个
- 对 78 个已解析元数据的新增候选池进行税率覆盖诊断：
  - 双代币均具备有效税率记录 (`clear_pools`): **35** 个池 (44.87%)
  - 代币未被税缓存收录 (`missing_tax_pools`): **43** 个池 (55.13%)
  - 明确检测出税率未清 (`tax_refused_pools`): **0** 个池 (0.00%)

### 3.4 拓扑条件与路由可构建约束
1. **拓扑连通新增**：新增 78 个池引入了 24 组新代币配对，但仅 35 个池满足税率已清 (`require_base_tax_clear`) 条件。
2. **多币不可合计 L**：不同资产间的储备流动性由于缺乏统一的折算基准，**严禁合计为标量 Liquidity**。
3. **不可折算为 EV 的原因**：纯拓扑数据仅反映静态连通性，不包含瞬时深度与实时交易费用损耗，**无法折算为 EV 或 $/h**。

---

## 四、动态裁决与翻转机制 (动态组装)

依据真实判据变量组合，动态拼接得出的当前结论为：

> **动态裁决陈述**：  
> 全部 4 项核心输入文件物理存在且哈希校验一致。白名单与监视名单集合运算严格守恒 (交集=2938 + 差集=736 == 白名单总量=3674，差值=0)。差集 736 个池中仅 78 个具备有效元数据，剩余 658 个池未解析 (标记为 UNRESOLVED，禁止伪造支持)。已具备元数据池的税率检查通过率=44.87% (35/78)。  
> **基准单组影子执行就绪度**：`READY`（Baseline 3023 池完整具备输入）。  
> **全量扩展影子就绪度**：`PARTIAL_BLOCKED`（658 个池缺失 metadata，不可冒充全量支持）。

---

## 五、单元测试执行标准输出 (Test Stdout)

在 worktree 内执行 `PYTHONPATH=. python3 tools/chain_census/test_t007_preflight.py -v`：

```text
test_compute_set_relations_conservation (__main__.TestT007Preflight.test_compute_set_relations_conservation) ... ok
test_dynamic_verdict_flipping_logic (__main__.TestT007Preflight.test_dynamic_verdict_flipping_logic) ... ok
test_end_to_end_preflight_on_actual_pulled_data (__main__.TestT007Preflight.test_end_to_end_preflight_on_actual_pulled_data) ... ok
test_evaluate_metadata_coverage_and_degeneracy (__main__.TestT007Preflight.test_evaluate_metadata_coverage_and_degeneracy) ... ok
test_evaluate_tax_cache_coverage_cleared_and_refused (__main__.TestT007Preflight.test_evaluate_tax_cache_coverage_cleared_and_refused) ... ok
test_evaluate_tax_cache_coverage_degeneracy (__main__.TestT007Preflight.test_evaluate_tax_cache_coverage_degeneracy) ... ok
test_parse_and_normalize_pool_whitelist_valid_and_duplicates (__main__.TestT007Preflight.test_parse_and_normalize_pool_whitelist_valid_and_duplicates) ... ok
test_parse_and_normalize_watchlist_valid (__main__.TestT007Preflight.test_parse_and_normalize_watchlist_valid) ... ok

----------------------------------------------------------------------
Ran 8 tests in 0.038s

OK
```

---

## 六、真实命令记录与退出码 (Command Logs)

| 序号 | 执行命令 | 目标/作用 | 退出码 | 关键输出摘要 |
|---|---|---|---|---|
| 1 | `ssh ... "df -h /; ls -la ...P4*"` | 节点根盘与 P4 检查 | 0 | 根盘 63%，无 P4 文件 |
| 2 | `ssh ... "sha256sum .../rh-engine-shadow"` | 9c6884f0 binary SHA 校验 | 0 | `8c5c52dc39d2...` |
| 3 | `ssh ... "ls -la ...t018_inputs...; sha256sum ..."` | 节点五项输入 SHA 校验 | 0 | 全部哈希匹配 |
| 4 | `ssh ... "ps -eo pid,... | grep -E ..."` | 冲突进程检查 | 0 | 无影子/构建冲突 |
| 5 | `scp ... watchlist.json ...` | 拉回原件到本地预飞目录 | 0 | 4 个文件全部拉回完成 |
| 6 | `python3 tools/chain_census/t007_preflight.py` | 运行本机预飞分析计算 | 0 | 生成 `preflight.json` |
| 7 | `PYTHONPATH=. python3 tools/chain_census/test_t007_preflight.py -v` | 运行完整单元测试 | 0 | 8/8 测试通过 |

---

## 七、交付产物与未决路径

### 7.1 已交付机读产物
- `preflight.json`:  
  `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_shadow_expansion/preflight/preflight.json`  
  SHA256: `fe86192ebb752d7f4eec989a4d5cf9a4e28566c85480670cb8cc2bc4f6947e83`
- `delivery.json` (供 `t007shadowprep` 直接消费):  
  `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_shadow_expansion/preflight/delivery.json`  
  SHA256: `8f54b378f27487c5ab6eff17d46c179095a4e2eaef37cff3e7a7a85d032844d2`
- 本机预飞代码与测试:
  - `tools/chain_census/t007_preflight.py`
  - `tools/chain_census/test_t007_preflight.py`

### 7.2 未决事项与未知项声明 (UNKNOWN)
1. **658 个未解析池元数据**：白名单差集 736 个池中，有 658 个未在公开输入中提供解析元数据，状态保持 `UNKNOWN`，未假定具备。
2. **影子运行持续时间**：本任务为严格预飞任务，未启动任何影子进程，未执行 RPC，持续时间声明为 `NONE`，**不得汇报已测 60min**。
3. **交付状态**：本任务全部 SCOPE (1–5) 已执行完毕，**交付即 STOP**。
