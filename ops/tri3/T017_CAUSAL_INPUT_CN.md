> 主代理终检：本报告核定 T017 因果输入严格安全加固（Strict Causal Input Safety Correction）。修复了 bool("false")==True 布尔类型漏洞，建立 32-byte 规范哈希、严格非布尔非负整数、证据级别白名单与非空来源的严格语法防线；并在 classify_tx_timing 数据类入口实施相同语法与因果信任边界隔离。在真实 12,403 笔套利交易基准与 precursors.jsonl 上执行，全量 100.00% 保持为 UNKNOWN，绝无因果虚假升级与利润伪造；严格证实 QB+1 笔数 n=0 标为 DEGENERATE 排除出总判。

# T017 因果输入严格安全验证与因果信任边界报告

> **评定纪律与第一性原理声明**：
> 1. 本报告严守第一性原理与链上真实事实，所有结论句必须由判据变量与实测数据动态拼装，数据翻转结论自动翻转；**结论为负是可接受、甚至预期的结果，绝不粉饰**。
> 2. **严禁用形容词替代计算**。任何判定必须紧跟实测数值与差值；做不出换算显式注明「无法折算，原因是 X」。
> 3. **判据退化显式报告**。分母接近 0、某档位样本量 $n < 10$ 时显式标 `DEGENERATE` 并排除出总判，不得混入总裁决。
> 4. **严格区分声明时序与链上因果证实**：
>    - 分类器计算的时序类别属于「声明式证据时序（declared-evidence timing）」；
>    - 数据文件中的 `CAUSAL_VERIFIED` 仅代表声明标记（untrusted annotation），绝非链上密码学或物理因果必然性证明（*not cryptographic cause proof*）；
>    - 数据类中的 `source` 字符串无法在链外自证可信，实际输入的真实因果信任度未经验证依然属于 `UNKNOWN`。
> 5. **竞争对手延迟实现绝非 end-qb 可执行 EV 的证明**：全链已实现总额（$104.08/h）绝非可触达上限（*not an attainable bound without costs/capital/causality*）。

---

## 1. 核心安全漏洞修复与输入安全防线（Security Corrections）

在原 `t006_qb_split.py` 的实现中，存在因果输入校验过宽与类型穿透漏洞。T017 针对以下 5 处核心隐患进行了彻底重构与 fail-closed 防护：

### 1.1 布尔值严格 Fail-Closed 类型校验（Typed Booleans）
- **原隐患**：原代码使用 `bool(data.get("direction_verified", False))`，在 Python 中 `bool("false")` 值为 `True`，导致 JSON 中字符串形式的 `"false"` 被误判定为已验证，甚至数字 `1` 亦被当作 True 穿透。
- **加固方案**：严格要求 typed boolean，只有 Python 纯布尔且严格等于 `True`（`data.get("direction_verified") is True`）才判定为有效证实；若字段存在且 `type(val) is not bool`（如 `"false"`, `"true"`, `1`, `0`），解析器在诊断中显式记录 `TYPED_BOOLEAN_REQUIRED_FOR_...` 并安全 fail-closed 降级为 `False`。

### 1.2 32 字节（66 字符）十六进制哈希规范化（Exact 0x64hex）
- **原隐患**：原代码接受任意字符串或测试中的伪造短哈希（如 `"0xarb01"`），未校验以太坊标准 32-byte 交易哈希格式。
- **加固方案**：引入严格正则校验 `^0x[0-9a-fA-F]{64}$`，并规范化为小写：
  - `is_valid_0x64hex(val)`：严格判定是否为合法 66 字符十六进制；
  - `normalize_0x64hex(val)`：规范化清洗，非法格式直接拒绝并记录 `INVALID_OR_MISSING_TX_HASH` 或 `INVALID_OR_MISSING_TRIGGER_TX_HASH`。

### 1.3 严格非负整数（Strict Non-negative Integers）
- **原隐患**：直接使用 `int(...)` 进行未受保护的类型转换，可能接受浮点数、负数甚至布尔值（Python 中 `isinstance(True, int)` 为 True）。
- **加固方案**：实现 `parse_strict_nonnegative_int(val)`：
  ```python
  if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
      return val
  return None
  ```
  对所有区块号（`trigger_block`, `arbitrage_block`）及交易索引（`trigger_tx_index`, `arbitrage_tx_index`）执行强制拦截。

### 1.4 Evidence Level 白名单与 Source 必填校验
- **加固方案**：
  - 允许证据等级限定在白名单 `ALLOWED_EVIDENCE_LEVELS = {"CAUSAL_VERIFIED", "PRECEDING_POOL_SWAP_ONLY"}`，任何未授权或空等级直接被解析器拦截；
  - `source` 必须为非空且非全空格有效字符串，禁止任意匿名来源。

### 1.5 Classify Callable 数据类直接绕过防护（Direct DataClass Bypass Safety）
- **原隐患**：调用方若直接实例化 `TriggerEvidence` 数据类并传入 `classify_tx_timing(row, [ev])`，会绕过文件解析器的安全校验。
- **加固方案**：在 `classify_tx_timing` 开头注入 `validate_trigger_evidence_syntax(ev)`，对传入的数据类对象进行全量字段语法合法性审查。若存在非法哈希、非严格布尔、非法整数或违规等级，直接拦截并返回 `(TimingClass.UNKNOWN, "MALFORMED_EVIDENCE: ...", CandidateCategory.NONE)`。

---

## 2. 回归测试套件验证结果（Regression Test Suite）

全量回归测试套件包含 22 项测试，分为两个互补测试模块，全部在外部持久 TMPDIR 环境下执行且无任何文件删除动作：

### 2.1 测试执行日志
```
$ python3 -m unittest test_t006_qb_split.py test_t017_causalinput.py
......................
----------------------------------------------------------------------
Ran 22 tests in 0.246s

OK
```

### 2.2 核心安全回归覆盖清单
1. **旧 bug 翻转验证**：
   - `test_old_bug_string_false_routes_to_unknown_now`：注入 `"direction_verified": "false"`，证明底层 `bool("false") == True`，但在新解析器下严格 fail-closed 为 `False`，时序分类稳定保持为 `TimingClass.UNKNOWN`（原因：`DIRECTION_NOT_VERIFIED`），绝对无法错误路由至 `QB_PLUS1`。
2. **非布尔类型拦截**：
   - `test_string_true_and_integer_booleans_fail_closed`：验证 `"true"`、`1`、`0` 全部被安全截断为 `False`。
3. **整型非布尔非负防守**：
   - `test_integer_strictness_rejects_bool_and_negative`：验证 `True`、`False`、`-1`、`"100"`、`100.5` 均返回 `None`。
4. **32 字节哈希规范**：
   - `test_hash_regex_validation_and_normalization`：验证 66 字符合规性，大小写正常化，短哈希与超长哈希拒绝。
   - `test_parser_diagnostics_on_invalid_hash`：非法哈希计入 `INVALID_OR_MISSING_TX_HASH` 诊断。
5. **白名单与非空来源**：
   - `test_disallowed_evidence_level_rejected`：未知等级被拒绝并记录。
   - `test_empty_or_whitespace_source_rejected`：空白 source 被拒绝并记录。
6. **直接 DataClass 绕过安全**：
   - `test_direct_malformed_dataclass_intercepted`：绕过 parser 构造短哈希、字符串布尔、负数区块号 dataclass，分类器返回 `MALFORMED_EVIDENCE: ...`。
7. **格式损坏与真实前序安全**：
   - `test_corrupted_json_and_non_dict_rows_handled_gracefully`：损坏 JSON 行隔离并不导致进程中断。
   - `test_precursors_flag_false_preserves_unknown_no_adjacency_claim`：即使前序池交易与套利交易处于相邻区块（lag=1），因方向未验证且仅为池前序，严格保留为 `UNKNOWN`，严禁从相邻性妄断因果。
8. **现有测试夹具全面规范化**：
   - `test_t006_qb_split.py` 内原短哈希（`0xarb01`, `0xtrig01` 等）全面升级为真实 32-byte 规范测试哈希，12 项测试全绿。

---

## 3. 真实基准与前序池数据全量运行实测（Actual Benchmark Pipeline）

对真实输入运行全量分析管线：
- **基准交易文件**：`mev-bot-artifacts/ops/t2/census/T005_basis.jsonl` (12,403 笔套利交易)
- **触发证据文件**：`mev-bot-artifacts/ops/t2/census/precursors.jsonl` (12,403 行前序池记录)
- **输出产物目录**：`mev-bot-artifacts/ops/t2/census/T017_causalinput/`

### 3.1 运行实测统计输出
```
=== T006 QB Split 分析完成 ===
总交易笔数: 12403
总窗口小时: 19.9998 h
全链已知净额: $2081.6022 ($104.0810/h)

--- 严格时序拆分 (Strict Timing Split) ---
  SAME_BLOCK_LATER  :     0 笔 (  0.00%), 净额: $    0.0000 ($  0.0000/h) [DEGENERATE: 样本笔数 n=0，此档位无观测数据]
  QB_PLUS1          :     0 笔 (  0.00%), 净额: $    0.0000 ($  0.0000/h) [DEGENERATE: 样本笔数 n=0，此档位无观测数据]
  QB_PLUS2PLUS      :     0 笔 (  0.00%), 净额: $    0.0000 ($  0.0000/h) [DEGENERATE: 样本笔数 n=0，此档位无观测数据]
  UNKNOWN           : 12403 笔 (100.00%), 净额: $ 2081.6022 ($104.0810/h) [NORMAL]
  CONFLICT          :     0 笔 (  0.00%), 净额: $    0.0000 ($  0.0000/h) [DEGENERATE: 样本笔数 n=0，此档位无观测数据]

--- 候选关联 (Candidate Association) ---
  推测候选笔数: 11951 笔 (96.36%), 候选净额: $2053.7640 ($102.6890/h)

--- 5 维度重叠边缘分布 (Marginal Overlapping) ---
  2legplain         :  4486 笔 ( 36.17%), 净额: $  437.3529 ($ 21.8678/h) [NORMAL]
  3leg              :  5892 笔 ( 47.50%), 净额: $ 1341.1021 ($ 67.0556/h) [NORMAL]
  hooked            :  2860 笔 ( 23.06%), 净额: $  991.8692 ($ 49.5939/h) [NORMAL]
  crossfee          :  5340 笔 ( 43.05%), 净额: $  641.6627 ($ 32.0834/h) [NORMAL]
  whitelistoutside  :  3184 笔 ( 25.67%), 净额: $  669.4209 ($ 33.4713/h) [NORMAL]

--- 各类别候选分布与前序滞后范围 (Raw Candidate Per Category) ---
  2legplain         : candidate_tx= 4186, multi_prec=1541, lag_range=[0, 128]  , net=$  426.9764 ($21.3490/h)
  3leg              : candidate_tx= 5798, multi_prec=3701, lag_range=[0, 128]  , net=$ 1327.9157 ($66.3963/h)
  hooked            : candidate_tx= 2803, multi_prec=1413, lag_range=[0, 128]  , net=$  989.6188 ($49.4813/h)
  crossfee          : candidate_tx= 5023, multi_prec=1823, lag_range=[0, 128]  , net=$  634.7055 ($31.7355/h)
  whitelistoutside  : candidate_tx= 3103, multi_prec=1547, lag_range=[0, 128]  , net=$  646.5195 ($32.3262/h)
```

### 3.2 实测守恒性与第一性原理核定
1. **全样本守恒断言**：
   - 准入交易数：$12,403$ 笔（`CONFIRMED` 6,610 笔 + `CONFIRMED_SINK` 5,793 笔），去重计数守恒；
   - 已知净额交易数：$12,254$ 笔；未知净额交易数：$149$ 笔；
   - 总已知净额：**$2,081.602212**；总窗口小时：**19.999837 h**；总速率：**$104.0810/h**。
2. **严格时序分类判定**：
   - `UNKNOWN`：**12,403 笔 (100.00%)**，净额 $2,081.602212 ($104.0810/h)；
   - `QB_PLUS1`：**0 笔 (0.00%)**，显式标为 `DEGENERATE: 样本笔数 n=0，此档位无观测数据` 并排除出总判；
   - 因果证明数为 0 绝不代表实际因果利润为 0；在全样本无显式证实因果触发源的情形下，严格因果可执行收益处于 UNKNOWN 状态，当前无法折算，严禁主观宣称净额为 $0/h 或负收益。
3. **候选关联与多前序池歧义**：
   - 存在推测关联/前序池交互候选共 **11,951 笔（占比 96.36%）**，候选净额 $2,053.764046 ($102.6890/h)，滞后范围为 $[0, 128]$ 块；
   - 其中存在多前序池交互歧义的交易高达 **6,173 笔**；由于方向未证实（`direction_verified: false`）且仅为池前序交易，严格保留为候选，绝不挑选最小滞后（min lag）伪造因果触发。
4. **可执行 EV 边界警告**：
   - 竞争对手的延迟实现总额 $104.0810/h 绝非 end-qb 可执行 EV 的证明；
   - 在缺乏自身因果重放模拟、Gas 磨损扣减及资金成本核算前，全链总额不是可触达上限（*not an attainable bound*）。

---

## 4. 产物清单与文件 SHA256 校验

### 4.1 允许提交的代码与文档（4 项白名单）
| 文件路径 | 状态 | 说明 |
|---|---|---|
| `tools/chain_census/t006_qb_split.py` | 修改 | 因果输入严格安全校验、哈希/布尔/整型/白名单防线、dataclass 语法拦截 |
| `test_t006_qb_split.py` | 修改 | 将原有测试短哈希升级为合规 32-byte 规范测试哈希，12 项测试全绿 |
| `test_t017_causalinput.py` | 新增 | 10 项严格因果输入安全与回归测试（涵盖 "false" 翻转对比、畸变 dataclass 拦截等） |
| `ops/tri3/T017_CAUSAL_INPUT_CN.md` | 新增 | 本分析与技术评审报告 |

### 4.2 外部兄弟产物（External Artifacts）
产物目录：`../mev-bot-artifacts/ops/t2/census/T017_causalinput/`
- `summary.json`：全量时序拆分、边缘类别、候选前序统计及输入解析诊断元数据；
- `per_tx_split.jsonl.gz`：12,403 笔套利交易逐笔时序与候选分类详情压缩文件。

---

## 5. 验收结论

1. **类型安全与因果防线彻底修复**：`bool("false")` 漏洞已被根除，布尔、哈希、整型、证据等级与来源均建立严格 fail-closed 审查；直接传入数据类同样受阻。
2. **全量 12,403 笔真实交易全归 UNKNOWN**：无虚假因果提升，无收益粉饰，严格证实 QB+1 标注 DEGENERATE 并排除出总判；
3. **回归测试 22 项全量通过**：运行耗时 < 0.3 秒，全前台无人值守执行，未产生任何网络/RPC/删除行为；
4. **所有判据变量与数值严格计算**：无形容词替代计算，守恒性完美满足。
