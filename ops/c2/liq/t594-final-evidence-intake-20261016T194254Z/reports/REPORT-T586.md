# T586 独立审查报告：T578 原 final 固定 20 补证非作者实物审

- **审查任务**：T586 T578 原 final 固定 20 补证非作者独立实物审
- **审查角色**：C3 Independent Data Integrity Reviewer (Non-Author)
- **审查基准**：严格遵循 C3 数据真实性规则（>= 14/20 原 final 完整字节实 eth_call 且 result 0x），0 外连，本地只读
- **最终裁决**：**ACCEPT**（达成 14/20 原 final 真实 eth_call 成功项，其余 6 条保留 UNKNOWN 仍计入分母）

---

## 1. 审查背景与历史缺陷纠偏记录

### 1.1 历史审查缺陷与本次审查基线
- **旧 T576 缺陷记录**：在旧审查 `T576`（review commit `62c8f117`）中，审查逻辑错误地将作者在 `T569` 中发起的 `minProfit=1` 的 CD0 诊断用例当做了 C3 final 成功项并给出了 ACCEPT 裁决。
- **纠偏声明与隔离**：该缺陷已在 `T582` 中得到明确纠偏。本审 `T586` 作为针对 `T578` 补证数据的独立非作者首轮实物审，**绝不复用 T576 的错误裁决**，并且严格要求：
  1. 必须审查真实 `eth_call` 原始请求中的 `params[0].data`；
  2. 该 calldata 必须为未篡改 minProfit 的原始 final calldata，其 SHA256 必须与冻结源 POPULATION `would_send` 及 TARGETS `expected_calldata_sha256` 逐字节一致；
  3. 实际解码该 calldata 的 `minProfit` 字段，绝对不能为 1（若为 1 则判定为 CD0 诊断冒充，一票否决）。

### 1.2 审查权限与安全规范遵循
- 本审全程遵循最高安全规范：
  - 严禁 `rm`, `unlink`, `rmtree`, `os.remove`, `os.replace`, `TemporaryDirectory` 等破坏性与临时自动清理操作，所有物料均保留于独立目录 `evidence-t586-20261016T192434Z/`；
  - 严禁宽 `ps`, `pgrep`, `args`, `environ` 搜索；
  - 严格保持 **0 链 RPC / 0 SSH / 0 外连**，测试与审计脚本均在入口处打桩阻断全部 `socket` 网络调用；
  - 纯本地只读作者冻结的实物证据原件。

---

## 2. 冻结输入原件核验与字面纠偏

### 2.1 冻结输入哈希核验
对依赖的全部上游冻结原件进行独立 SHA256 校验，结果如下：

| 文件类别 | 路径 | 期望 SHA256 | 实测 SHA256 | 状态 |
|---|---|---|---|---|
| Frozen POPULATION | `official/POPULATION.jsonl` | `709eb8005a51452dc3c9ec106481214355f287182bef6a6487628855a83ec561` | `709eb8005a51452dc3c9ec106481214355f287182bef6a6487628855a83ec561` | 匹配 |
| Frozen TARGETS | `official/TARGETS.jsonl` | `a0926021b071af3f966e96a06f13e9b448bb835df81a419f6bc7748e6b593d33` | `a0926021b071af3f966e96a06f13e9b448bb835df81a419f6bc7748e6b593d33` | 匹配 |
| Frozen Replay | `official/replay_results.jsonl` | `9d72ada20604869c88bf6845817bf1ca68a099993d534ed41ea86794205f921a` | `9d72ada20604869c88bf6845817bf1ca68a099993d534ed41ea86794205f921a` | 匹配 |
| T578 AMD Tar | `results/T578-AMD-final-state.tar` | `bdde1d703aa47d7a709c8923ac75a3c5457e507d92dc8f3012cff2742c7c7c28` | `bdde1d703aa47d7a709c8923ac75a3c5457e507d92dc8f3012cff2742c7c7c28` | 匹配 |
| T569 Full Tar | `preserved/T569-full-readonly-state.tar` | `99ba52a84cac3d0dc9ddbe75104960d04be011cd94eeec05fd2ddffd9f233e59` | `99ba52a84cac3d0dc9ddbe75104960d04be011cd94eeec05fd2ddffd9f233e59` | 匹配 |

### 2.2 T578 任务描述中 Population 错拼文字纠偏
- **字面差异**：T578 任务需求文本中给出的 population SHA 字面值为 `709eb8005a51452dc3c9ec106f13e9b448bb835df81a419f6bc7748e6b593d33`（中间拼接了 targets 的后半段哈希，产生错拼）；
- **实物核实**：核验 T578 作者目录中的实际使用文件，确认其底层物理文件正是原始冻结的 `POPULATION.jsonl`（真实 SHA 为 `709eb8...c561`），20 条样本的 `source_line` (130..149)、identity、target 均与原件完全一致；
- **裁决结论**：作者未根据错拼字面值另构人口，实际沿用了冻结原件，本审予以认可并如实记录。

### 2.3 归档打包未含 `inputs/POPULATION` 现象
- 作者在初版 `audit_final_t578.py` 中因试图从 tar 内部解压 `inputs/POPULATION.jsonl` 而遭遇 `KeyError` 退出（留存于 `logs/final-audit.stderr`）；
- 经核实，`T578-AMD-final-state.tar` 是远程 AMD 执行机上的执行产物归档，原打包未包含 inputs 属原打包选择；作者在 v3 审计中已纠偏为从既有冻结源读取，本审独立审计亦直接从本地已冻结 official 目录读取，全过程不新增任何 RPC。

---

## 3. 固定 20 分母与 14 条原 final calldata 实物核验

### 3.1 门禁定义与总体结果
- **C3 门禁规则**：固定 20 条样本中，必须有 `>= 14` 条原 final 完整字节实测 `eth_call` 返回无 error 且 `result == "0x"`；其余 6 条明确记录为 `UNKNOWN` 并完整保留在分母中；**不存在全 20 成功或整批 rc=0 的要求**。
- **本审核查结论**：
  - 总样本分母：**20**（source_line 130..149，无遗漏，无重复）；
  - 达标成功项：**14**（source_line 130..143）；
  - 未尝试项：**6**（source_line 144..149，因达到 14 条安全门槛主动停机，保留 `UNKNOWN_NOT_ATTEMPTED`）；
  - 成功项占比：**14 / 20 = 70.0%**，正式达到 `>= 14/20` 门槛。

### 3.2 14 条成功项原 final calldata 逐字节核查
对全部 14 条成功项，直接读取原始请求文件 `req_05516_eth_call.json` ~ `req_05659_eth_call.json`：
1. 提取 `params[0].data`，剔除 `0x` 后解码为十六进制字节流；
2. 计算其 SHA256，与 POPULATION `would_send.calldata_sha256`、TARGETS `expected_calldata_sha256`、Replay `expected_sha256` 进行全量逐字比对；
3. 解析 ABI 数据结构，提取其中的 `minProfit`、`amountIn`、`deadline`、`maxBlock` 等字段，确认其与 TARGETS 100% 精确匹配；
4. **关键排查**：确认解码出的 `minProfit` 均为真实预设值（11.87 ~ 54.16 ETH 不等），**绝对不等于 1**，绝无 CD0 诊断用例冒充 final 的情况！

### 3.3 固定 20 条样本全量核验总表

| source_line | 原块高 N | 原 N blockhash (前8/后8) | 原 final calldata SHA256 | 原 minProfit (wei) | 最终状态 | eth_call raw seq / id | eth_call result |
|---:|---:|:---|:---|---:|:---|:---:|:---:|
| 130 | 90199811 | `0xd9ad318e...695c6cc` | `98caa9b444571654e290272534ae6e60afa3f07831916a1378d813321c998f2b` | 14,373,384,492,287 | FINAL_SUCCESS | 5516 / 6139 | `0x` |
| 131 | 90199860 | `0x94d143c9...eb0d94e5` | `168a9747c0f6863f66f3ba97576792bc14e344dd146b5edd6dae8a739fdc0b44` | 23,965,914,524,855 | FINAL_SUCCESS | 5527 / 6150 | `0x` |
| 132 | 90200664 | `0x5f4e46b5...573a609e` | `80fe1773b46a11a4732983f6f109c4502fce26eb571c766f8abb99615e7ac9ba` | 24,094,827,897,232 | FINAL_SUCCESS | 5538 / 6161 | `0x` |
| 133 | 90204499 | `0xe8955f9a...a3b4a970` | `71c21f88fa78fe92bef4faad31b716ba04e191fc95de59d847307b7e8c86c54b` | 15,341,208,789,898 | FINAL_SUCCESS | 5549 / 6172 | `0x` |
| 134 | 90204537 | `0x0fb11ba1...19a33475e` | `83bf94610580b7372da1a058b6f600fb017184bbf2cf0f7c0f92b8d6112b5d69` | 15,659,069,074,160 | FINAL_SUCCESS | 5560 / 6183 | `0x` |
| 135 | 90206005 | `0xd8ab1e73...e33b608e` | `81a2c71f20a2ecac2bb779454351934383104a89af3ca4e6c2f6b90f22720155` | 36,410,040,811,826 | FINAL_SUCCESS | 5571 / 6194 | `0x` |
| 136 | 90206007 | `0x59c98e88...5c1c9bf3c` | `35a369d11ab31bf2b72dff23552ec55f44e3993d648b5b5226466e09e4acb9d3` | 29,052,919,815,374 | FINAL_SUCCESS | 5582 / 6205 | `0x` |
| 137 | 90206458 | `0x64914ea6...35074822` | `1691e178078f733cf74aa97e56e31ddae3ea6103bb34626461fc9297d048518c` | 39,648,729,801,451 | FINAL_SUCCESS | 5593 / 6216 | `0x` |
| 138 | 90206599 | `0x504fe0b4...68d2749b` | `06855666f7462889c4c41298543b50eb1325b50310bfded861d42be540f33e3c` | 34,578,111,921,729 | FINAL_SUCCESS | 5604 / 6227 | `0x` |
| 139 | 90208617 | `0xb27b1a6d...d6b5d2b` | `1aa418ba49e79c56eb67cba69adb85c4f1e3ae8c1f8d8e18f4b09240de07dee5` | 11,878,108,187,015 | FINAL_SUCCESS | 5615 / 6238 | `0x` |
| 140 | 90210245 | `0xb15193ce...c160a54a` | `41b28573d7299ff85f32bce67f56cbdb27c4bc752199727856d7ce1933ac7868` | 22,768,483,030,652 | FINAL_SUCCESS | 5626 / 6249 | `0x` |
| 141 | 90210248 | `0x173319d2...b24a660` | `77160a4eba2806b4929cf2bfdee990f78190fea46097c5cf73eac65ec7c658fd` | 18,157,001,637,099 | FINAL_SUCCESS | 5637 / 6260 | `0x` |
| 142 | 90210253 | `0x8a8e4ec8...4bc3dc0b` | `15072169c959fe2b688514e57ceb2acdd448f832618a2dcd131ccfaa27374a29` | 54,164,712,871,675 | FINAL_SUCCESS | 5648 / 6271 | `0x` |
| 143 | 90211074 | `0x1e72fa08...ec99e895` | `670c96f49982736b74797aa36bb71f7f9a1781713a9b9c7f0b146a66d2b94fb9` | 36,598,387,595,494 | FINAL_SUCCESS | 5659 / 6282 | `0x` |
| 144 | 90211526 | `0x71aaa202...c0675ae` | `351b3b654a9cd64cd2fd23be24468c972416b1e84f16f4670fad559dd868b55f` | 385,513,446,374,421 | UNKNOWN | — | — |
| 145 | 90211527 | `0xf316f24e...fea866e7` | `1031b9ec396c0a9b4fa1652343a3cd76e693d3fdaf034d0ed0bbd9468f76b5c4` | 20,185,970,290,266 | UNKNOWN | — | — |
| 146 | 90211660 | `0x53c50930...28eb95c9` | `6fa751d76588938a1cd72ce42602d22347eac7ad3084671c5d363225a11b10b6` | 20,084,391,244,222 | UNKNOWN | — | — |
| 147 | 90211712 | `0x50a98ae1...ff4ec91` | `ee1797c6f86062257032ded2b792414ad784e850293cde0841060d41740d9953` | 29,152,948,630,407 | UNKNOWN | — | — |
| 148 | 90211813 | `0xc7d98317...0aa87065` | `9a704271c3aa9efe4104fc8fc323fcf642c5ab7301bb1326b3fba1ca01786216` | 25,070,577,696,522 | UNKNOWN | — | — |
| 149 | 90213478 | `0xa5c445e1...646b0d862a3` | `0a9b020085be64a1de7f08ae9eade8a7faa1c46633dc821f0e353b0ff7fe8211` | 37,388,024,566,493 | UNKNOWN | — | — |

*注：完整明细见产物表格 [population_20_final_call_table.csv](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t586-final20-call-independent-20261016T192434Z/evidence-t586-20261016T192434Z/reports/population_20_final_call_table.csv)*。

### 3.4 原始 RPC 请求与响应严格格式核验
对 14 份原始文件逐一核验：
- **请求方法**：严格限定为 `eth_call`；
- **参数格式**：`len(params) == 2`，无第 3 个参数（无 stateOverride 或其他调试字段）；
- **调用身份**：`from` 严格为 owner `0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a`，`to` 严格为部署合约 `0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE`，`value` 严格为 `0x0`；
- **区块高度**：`params[1]` 严格为十六进制 `hex(block_N)`，无 `latest`、`pending`、`earliest` 或 `N-1` 偏差；
- **响应有效性**：全部 14 份响应的 JSON-RPC 无 `error` 字段，`result` 均为 `"0x"`，且响应 `id` 与请求及会计记录严格一致。

---

## 4. 原 N 身份与合约运行时非元数据自证

原 N 身份不能依靠元数据自我声明，本审复用归档中的真实 `eth_getCode` 与 `eth_getBlockByNumber` 响应原件进行多维交叉校验：
1. **合约代码验证**：
   - 合约地址 `0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE`；
   - 提取 14 组 `eth_getCode` 原始响应，解 hex 得到的实际 bytecode 长度均为 **14,231 字节**；
   - 其 SHA256 均为 `adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4`；
   - 证实为链上真实部署的执行合约，绝非空 EOA 或 override 伪造。
2. **区块哈希校验**：
   - 14 组 `eth_getBlockByNumber` 返回的区块 `hash` 与 TARGETS 及 POPULATION 中的 `block_hash` 100% 精确一致；
   - 证明调用处于原 N 真实区块高度的末态语义下。
3. **C3 规则边界**：
   - C3 门禁不要求全 20 均为纯 V3（首轮路线已单独筛选）；
   - 不因下游角色（producer/sender）或生产税前置未齐而拒绝本阶段实物数据的真实性。

---

## 5. 完整会计 Carry、Ohio Head Refs 与限额审计

### 5.1 会计账本单调延续
本审对 `accounting.jsonl` 全部 5,579 行记录进行了全量单调性与连续性审计：
- **历史 Carry 前缀**（前 5,425 行）：
  - 终止点：`logical=6128`，`raw_seq=5505`，`cumulative_bytes=3,448,722`；
  - 历史失败保留：保留 `seq=82` (id 705) 与 `seq=83` (id 706) 的 2 个 `TRANSPORT_ERROR`，未被篡改或抹除；
  - 历史无 ID 锚点：保留 `seq=81` 的 `CARRY` 锚点行，且预算未被重置。
- **本轮新增记录**（后 154 行）：
  - 起始点：`logical=6129`，`raw_seq=5506`；
  - 终止点：`logical=6282`，`raw_seq=5659`，`cumulative_bytes=3,571,161`；
  - 新增逻辑 RPC：**154 条**；新增字节数：**122,439 字节**；
  - 新增方法分布：
    - `eth_blockNumber`: 56
    - `eth_chainId`: 28
    - `eth_getBlockByNumber`: 28
    - `eth_syncing`: 28
    - `eth_call`: 14
    - 合计：56 + 28 + 28 + 28 + 14 = 154（新失败 0）。

### 5.2 Ohio Head 路由参考追踪
- 历史 Carry 中的 Ohio `eth_blockNumber` 记录：**48 条**；
- 本轮 controller 记录的新增 Ohio `eth_blockNumber`：**28 条**；
- 全 Carry 累计 Ohio 探针记录：**76 条**（全部与 `ohio_bridge_t578.jsonl` 及本地 raw 对应一致）。
- 路由合规性：历史及 final eth_call 严格仅走家庭节点 `192.168.3.111:8547`；Ohio 探针仅走已获授权的 Mac SSH 控制通道访问 `172.31.20.134:8547` 的 `eth_blockNumber`。

### 5.3 预算与限额合规核定
- 累计 RPC 计数：`6,282 <= 25,000`（预算充裕，未超限）；
- 累计 Payload 字节：`3,571,161 <= 268,435,456 (256 MiB)`（未超限）；
- 单响应体积：最大不足 15 KB，远小于 16 MiB 限制；
- 速率限制：全程未超过 10 rps。

---

## 6. 进程退出、脚本哈希与并发写入审查

- **Controller 进程**：PID `53555`，已在 `2026-10-16T19:16:54Z` 正常退出，exit_code 为 0；
- **AMD Runner 进程**：PID `1985455`，已正常退出，exit_code 为 0；
- **历史 Scope 审查**：旧 T569 scope `t569-fixed20-sim-start-path-only-20261016T184234Z-v3.scope` 状态确认为 `inactive / dead`，旧 runner 不存在；
- **无并发写入者**：现场确认为独立执行完成状态，无任何残留后台写入者；
- **执行脚本哈希复核**：
  - Runner 脚本 SHA256：`97d50efa09c089f8cdd1afff7248f2373fbd795ef873908b470e9832d9af604a`；
  - Controller 脚本 SHA256：`9ec274bddbaaee617ad92bbd123b4d2d65bf70734bf0404c56d22ed66d5c0aec`。

---

## 7. 对抗性负例测试验证

为确保证审逻辑真实有效且具备防御性，本审编写并执行了 [`test_negative_cases.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t586-final20-call-independent-20261016T192434Z/evidence-t586-20261016T192434Z/scripts/test_negative_cases.py)，直接调用审计核心验证路径，8 组变异攻击测试均成功被拦截（测试 exit_code = 0）：

1. **Case 1 (CD0 回滚伪装攻击)**：将真实请求的 calldata 篡改为 CD0 (minProfit=1) 的 calldata，即使同步伪造 metadata 及请求文件自身 SHA，验证核心依然因与 POPULATION `would_send` SHA 不符且 `min_profit == 1` 坚决拒绝！
2. **Case 2 (Tag N-1 偏移攻击)**：将 block tag 篡改为 `hex(block_n - 1)` 并重算 refs，验证核心因 block tag 与原 N 不符坚决拒绝！
3. **Case 3 (分母剔除 UNKNOWN 攻击)**：试图剔除 6 条 UNKNOWN 项并将分母改为 14 (宣称 14/14 达成)，验证核心因分母不为 20 坚决拒绝！
4. **Case 4 (重复成功计数攻击)**：重复添加某成功样本试图虚增计数，验证核心因检测到重复 source_line 坚决拒绝！
5. **Case 5 (RPC Error / 非 0x 注入攻击)**：响应中注入 error 结构或 result 变为非 0x，验证核心坚决拒绝！
6. **Case 6 (合约代码篡改攻击)**：返回空 EOA (0x) 或变异代码，验证核心因 runtime SHA/字节数不符坚决拒绝！
7. **Case 7 (Owner / Target 篡改攻击)**：篡改调用方或合约地址，验证核心坚决拒绝！
8. **Case 8 (Extra Params / stateOverride 注入攻击)**：向 eth_call 注入第 3 个参数（如 stateOverride），验证核心因 params 长度不等于 2 坚决拒绝！

---

## 8. 审查结论与限制声明

- **最终结论**：**ACCEPT**。T578 补证数据真实有效，固定 20 分母下，14 条原 final calldata 真实 `eth_call` 响应无 error 且 result 为 `0x`，达成 C3 门禁 `>= 14/20` 标准；其余 6 条保留为 `UNKNOWN` 并计入分母，未作任何伪造；会计 carry 与限额完全合规。
- **限制与免责声明**：
  1. 本项测试属于历史归档状态下的只读可执行性证明（read-only execution simulation）；
  2. 审查裁决仅针对数据真实性与实物证据链，**绝不构成对实际利润实现、gas 成本或套利收益的保证**；
  3. **非真钱放行、非生产启停批准**。

---

## 9. 证据文件清单

- **裁决文件**：[`review.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t586-final20-call-independent-20261016T192434Z/evidence-t586-20261016T192434Z/review.json)
- **独立审计脚本**：[`scripts/independent_audit_t586.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t586-final20-call-independent-20261016T192434Z/evidence-t586-20261016T192434Z/scripts/independent_audit_t586.py)
- **对抗负例测试**：[`scripts/test_negative_cases.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t586-final20-call-independent-20261016T192434Z/evidence-t586-20261016T192434Z/scripts/test_negative_cases.py)
- **20 样本全量表**：[`reports/population_20_final_call_table.csv`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t586-final20-call-independent-20261016T192434Z/evidence-t586-20261016T192434Z/reports/population_20_final_call_table.csv)
- **Calldata 逐字节核验**：[`reports/calldata_14_sha_verification.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t586-final20-call-independent-20261016T192434Z/evidence-t586-20261016T192434Z/reports/calldata_14_sha_verification.json)
- **原 N 身份清单**：[`reports/n_identity_manifest.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t586-final20-call-independent-20261016T192434Z/evidence-t586-20261016T192434Z/reports/n_identity_manifest.json)
- **会计 Carry 统计**：[`reports/accounting_carry_summary.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t586-final20-call-independent-20261016T192434Z/evidence-t586-20261016T192434Z/reports/accounting_carry_summary.json)
- **原始 RPC 归档清单**：[`reports/raw_rpc_manifest.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t586-final20-call-independent-20261016T192434Z/evidence-t586-20261016T192434Z/reports/raw_rpc_manifest.json)
- **主审计执行日志**：[`logs/audit_independent.stdout`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t586-final20-call-independent-20261016T192434Z/evidence-t586-20261016T192434Z/logs/audit_independent.stdout)（RC: 0）
- **负例测试执行日志**：[`logs/negative_tests.stdout`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t586-final20-call-independent-20261016T192434Z/evidence-t586-20261016T192434Z/logs/negative_tests.stdout)（RC: 0）
