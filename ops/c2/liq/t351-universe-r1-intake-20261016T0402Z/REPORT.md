# T349 K1 宇宙注册表真实构建交付报告

## 一、任务元数据与执行器
- **任务编号**：T349 (K1全量池宇宙原证注册表真实构建，第1次)
- **执行模型**：agy2 gemini-3.8-flash (effort high)，独立单模型
- **模型实际 PID**：54502 (读取自 dispatch.json，不用 shell/test 子进程代替)
- **交付 ROOT**：`evidence-20261016T032725Z`；AMD review 路径：`/data2/liq-k1-pool-universe-20261016T032725Z`
- **规范依据**：T349 spec (`00778de6be83bf16b88590005596e40b3a80a7c6dbc853157d8890d51ce3fd9e`)

## 二、池宇宙注册表统计与分母 (rh-pool-universe.v1)
- **候选总池数**：849；**验证支持池数**：387；**排除池数**：462
- **支持池构成**：
  - **V4 支持池**：121 (全部校验 hooks=0x0，5元组完整，keccak256 pool_id 与 manager 匹配)
  - **V3 支持池**：266 (全部经链上 token0/token1/factory/fee/tickSpacing 及 bytecode 验证)
  - **V2 支持池**：0 (共 49 个候选，因链上无 getter 证明费率且分母不可证排除，绝不用默认 30bps)
  - **夹具对比**：相较此前影子仅 2 个夹具池 (V3 1/V2 1)，V3 净增 265 (+26500%)，V4 净增 121
- **排除原因拆解**：
  - `hook_nonzero`: 368 (V4 hooks 非零，现 ArbExecutorV3 未建模，直接剔除)
  - `missing_pool_key`: 45 (来自 competition_rows 赢家日志，缺 5 元组无法独立重构，直接剔除)
  - `fee_unverified`: 49 (V2 池链上无费率 getter，无工厂分母证据，依规排除)
- **K1 EXEC 覆盖率**：总事件 203 笔，route_exec_rows 覆盖 95 笔 (46.798%)，余 108 笔为旧仿真行

## 三、自家节点 RPC 采集与原件落盘
- **只读节点**：`http://127.0.0.1:8547` (socket 硬阻其他 IP/port，0 外部连接，0 密钥)
- **控速与健康**：通过 `rpc_pacer.py` claim 控速 (间隔 ≥0.205s)，全线 ≤5 physical HTTP/s
- **批量与容量**：batch ≤ 16，共 119 个 HTTP batch (1891 个逻辑 call)，落盘 119 个 `resp/*.json`
- **总字节量**：10,890,492 字节 (10.39 MiB)，单响应最大 158 KiB (≤16 MiB)，总容量远低于 1 GiB
- **固定锚点**：统一固定于 block 89768837 读取 (age=0.90s ≤ 30s，syncing=false)
- **断点链连续性**：`checkpoints.jsonl` 共 119 行，seq 严格连续递增无跳序，SHA 链完整闭合

## 四、独立离线复跑核验与安全审计
- **独立离线复跑**：`verify_decoding.py` (网络完全阻断)，对 119 个 raw 请求逐一校验，SHA 错配 0
- **原始原件独立抽核 (≥3条)**：
  - seq 1: req_sha=`90b112f...`，resp_sha=`18ef642...` (verified 100% 匹配)
  - seq 50: req_sha=`5f6af2c...`，resp_sha=`ee13df7...` (verified 100% 匹配)
  - seq 119: req_sha=`45ed3c5...`，resp_sha=`3dd1345...` (verified 100% 匹配)
- **池字段逐字节解码核对 (5池)**：
  - 3 个 V3 池 (`0x4f1D...`, `0xfBac...`, `0xF896...`) 原字节解码与 universe.json 逐字段全等
  - 2 个 V4 池 (`...#0xec34...`, `...#0xaeab...`) keccak pool_id 与 hooks=0 校验全等
- **禁删指令扫描**：扫描全部脚本，rm/unlink/os.remove 等禁止调用命中 0 项，verdict=CLEAN
- **资金与准入状态**：所有池 `production_eligible: false`，universe 仅提供池元数据，不放行资金
