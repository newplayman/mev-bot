# T556 独立非作者审查报告：T545 第二笔 Nonce Delta 实际执行收口

**任务编号**：T556（T552 唯一同档重试，直接执行交付）  
**业务目标**：T545 R4 扩展账本第二笔串行 Nonce 推进与原生 SHA 锚定独立审查  
**审查者**：Antigravity 2.0 (Gemini 3.8 Flash High)  
**审查者会话 ID**：`4b25a2d2-cd70-4d1c-b5f7-fcc37ebda7e4`（非作者独立审查，新真实会话）  
**派单控制器**：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t556-t552-real-delta-review-only-retry-20261016T174454Z`  
**派单实际 PID**：`77990`（来自 `dispatch.json`）  
**派单规格 SHA-256**：`50c42126746c0484ec4f2ab68b28961e446137ccca02145021ffaf1c2012a6fc`  
**前审绑定**：T542 `review.json` SHA-256 为 `d62d62a809eb96e5d3c64089c00233ab8264c791b385d97bbd4dbb36310df5b4`  
**候选作者**：`01a14430-dcf5-75a1-83bc-ce2dc26a0623` (luna)  
**候选目录**：`candidate-r4-two-attempt-native-anchor-t545-20261016T170942Z`  
**候选源清单 SHA-256**：`e379510e5bfc6dcd8f38527feaa4ffe5e1f607cbeccf56c877ac24f0bbb365a0`（51 项）  
**候选最终输出清单 SHA-256**：`473a605501258fcda4832b82629f41ff1fd5540d5468ab4256cd62b144ff6ea0`（369 项）  
**最终裁定**：**ACCEPT**（组件级窄修认可；生产保持 NOT_READY）  

---

## 1. 核心审查结论摘要

依据用户 17:08 与 17:35 指令，本轮独立审计直接在唯一新 ROOT 目录下完成原字节候选复制、静态调用链审计、真实 T544 样本解码验证、87 项离线沙箱回归（含 17 项独立新增反例）以及禁删静态扫描，各项核心结论如下：

| 审查维度 | 判定 | 核心证据与事实依据 |
| :--- | :---: | :--- |
| **两笔生产共享路径** | **PASS** | `ArbCoordinator.send_once` 在统一生产流水线下顺利完成两笔串行发送（320 与 321），链上 mock 观测严格按 320/320 -> 321/321 推进 |
| **Native SHA 锚与 Genesis 不变** | **PASS** | 11 行 native raw 副本 SHA `b1a09072...` 保持字节级不变；`NativeWeiLedger._load()` 累计支出锁定 `70810646466000 wei`，`next_nonce` 锁定 320 |
| **Extension 闭环连续推进** | **PASS** | `ArbExtensionLedger` 严格基于真实已签名期望哈希、提交哈希与链上确认收据绑定推进，两笔完成后 `next_nonce` 达到 322，不自宣推进 |
| **计费不双算与费用硬顶** | **PASS** | 两笔合成交易各产生 21000 wei 真实模拟费用，扩展账本累计支出仅增加 42000 wei；无任何重复记账；冻结费用帽与安全阈值无松动 |
| **异常状态全面拒绝** | **PASS** | 覆盖链/扩展跳号（321 vs 320）、latest!=pending、未闭环 reserve、UNKNOWN、STOP、伪造签名/提交哈希、损坏收据绑定等全部被 fail-closed 拦截 |
| **一级首轮路线限制** | **PASS** | 严格限定为纯 V3 路线（所有腿 venue==3）；包含 V2 候选保留既有解码拒绝（`HOOK_OR_NONEMPTY_POOL_KEY_REJECTED`），计前置拒绝，不计真实发送；不改 decoder、不清 pool_key |
| **真实 T544 Calldata 解码** | **PASS** | 真实 T544 source130 纯 V3 calldata (`98caa9b4...`) 解码通过且 venues 为 [3, 3]；source131 (`168a9747...`) 含 32 字节 key 被安全拒绝 |
| **测试隔离与资源控制** | **PASS** | 87 项测试 exit 0；0 外部网络出口尝试；70 次环回连接全指向 127.0.0.1；峰值 RSS 64,258,048 字节（~61.3 MiB），远低于 4 GiB 上限 |
| **AST 禁删扫描** | **PASS** | 扫描所有审计与测试脚本，0 违规删除/清理调用，完全满足无删除硬线要求 |

---

## 2. 详细审查依据与规范核实

### 2.1 用户 17:08 裁定核对
1. **Genesis 不变性**：
   - Native 原始账本以文件字节 SHA-256 作为 genesis 锚定，不随后续扩展交易被覆写或修改。
   - `require_native_nonce_match` 验证中显式核查 `ledger_state["source_ledger_sha256"] == native_state.source_sha256`。
2. **严格闭环推进**：
   - 链上观察门严格要求 `latest_nonce == pending_nonce == extension_state.next_nonce`。
   - 扩展账本只随完整生命周期事件（`reserve` -> `signed` -> `submit_started` -> `submitted` -> `settled`）闭环推进。
   - 结算事件强制绑定收据三元信息：`transaction_hash`、`confirmations >= 15`、`receipt_sha256`，且必须校验 `actual_fee_wei == gas_used * effective_gas_price_wei`。

### 2.2 冻结 Pin 与安全守卫未倒退
审查核验全部冻结原件 pin：
- `src/base/native_wei.py`: `62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59`
- `src/base/r2_sender.py`: `98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262`
- `src/base/early_smoke.py`: `9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd`
- `src/frozen_bridge.py`: `d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9`
- `src/runtime.bin`: `adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4`
- 11 行账本 fixture: `b1a090720174fb1b90ad14b037f78b94d66cb78bfe28be4843be5278f3b5d41a`
所有原件哈希与规范要求 100% 吻合，无任何松动。

### 2.3 一级首轮路线限制与真实样本核验
- **首轮路线限制（first_batch_restrictions）**：
  - 首轮仅支持纯 V3 路由，所有腿必须满足 `venue == 3`。
  - 含有 V2 的历史或新候选必须保留既有解码器的安全阻断（`arb_candidate.py:253 HOOK_OR_NONEMPTY_POOL_KEY_REJECTED`），按前置拒绝处理，不得计入生产真实发送。
  - 严禁擅自修改解码器或清空原始 pool key。
- **真实 T544 样本实测**：
  - **source130**（block 90199811）：calldata SHA `98caa9b444571654e290272534ae6e60afa3f07831916a1378d813321c998f2b`，900 字节，包含 2 条腿，venue 分别为 `[3, 3]`，解码完全通过（PASS）。
  - **source131**（block 90199860）：calldata SHA `168a9747c0f6863f66f3ba97576792bc14e344dd146b5edd6dae8a739fdc0b44`，1252 字节，包含非空 32 字节 pool_key，解码直接触发 `HOOK_OR_NONEMPTY_POOL_KEY_REJECTED` 安全拒绝。
  - 试验证明两笔合成 nonce 测试仅验证状态机闭环推进，绝不冒充真实混合路线可发送。

---

## 3. 独立测试执行记录 (87 Tests)

测试运行器：`run_t556_tests.py`  
原始记录目录：`raw-tests/T556-run/`  
- `stdout.raw` SHA-256: `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` (0 bytes)  
- `stderr.raw` SHA-256: `b374fc0d7f750169a225c8e7b0babdeb91a7b262d96daca2d8602fa576034301` (16,860 bytes)  
- `exit.json` SHA-256: `7a0065f86a42289e553ef1cfb2b0fdb1104e02f0b1e196b1b21cb283607640f6` (149 bytes)  
- `egress.json` SHA-256: `cf61b2e0f07035938b829ecdd3128b6bb169c7fa0f84a64e7ae731b6d5ee17c7` (3,138 bytes)  

**执行指标**：
- 退出码：`0`
- 总运行测试：`87`（70 候选原有测试 + 17 独立新增反例与审计测试）
- 失败数：`0`，错误数：`0`
- 外部网络拦截数：`0`
- 环回网络连接数：`70`（全部指向 `127.0.0.1` 假服务）
- 峰值内存 RSS：`64,258,048` 字节（约 61.3 MiB，远低于 4 GiB 上限）

---

## 4. 外部条件与集成限制声明 (Integration Limitations)

本报告结论为**组件级审计 ACCEPT**，仅对 T545 窄修（第二笔串行 Nonce 推进与原生 SHA 锚定）的代码与离线状态机正确性负责。
以下外部必要条件在本审查阶段明确属于外部待定事项，**不得越权放行**，也**不构成本组件的拒绝理由**：
1. **实机只读检查（Live Readonly Verification）**：需在生产节点执行只读环境与配置校验；
2. **POSTHOC 通道门槛**：`POSTHOC >= 14/20/v31e` 实时通道与全量重放验收；
3. **完整 A 级一级审计签署**：需完成全系统一级复核；
4. **用户批次明确授权**：真实发盘需经用户会话当面显式授权。

**当前生产环境保持关闭（NOT_READY / DISABLED）。**
