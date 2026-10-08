# T066: 借贷事件源与 Topic 身份审计报告 (Lending Topics & Identity Audit)

**任务编号**: `T066_lendingtopics`  
**总判决**: `AUDIT_COMPLETED_NEGATIVE_AND_UNKNOWN_FINDINGS_ACCEPTED`  
**退化指标检测**: `无退化`  

## 一、 动态拼装执行裁决 (Assembled Verdicts)

- 借贷事件 Topic 审计：共解析 9 个配置项，Keccak256 独立重算一致项为 9 个，差异项为 0 个（差异字符数 0）。
- Robinhood 链 Morpho Blue 配置地址为 0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010（行号 92），主审注释存在但独立当前链上证明为 False，状态记为 UNVERIFIED_BY_CURRENT_CHAIN。
- 跨链隔离审计：BSC Venus 白名单项长度为 0，候选 crUSDT 地址与 RH Morpho 重叠数为 0，跨链隔离验证结果为 True。
- 证据阶梯与清算结算：5000 块探针中 Liquidate 报告声明观测值为 0（证据类型为 REPORTDECLARED，非重新扫描解码），全链活跃度按规范判定为 UNKNOWN（缺失不等于零）；已确认结算利润为 null（无法折算，原因是当前本地证据窗口内无清算执行结算日志）。

## 二、 借贷合约配置审计 (Morpho Blue Config)

- **配置地址**: `0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010`
- **配置行号**: `line 92`
- **源文件 SHA256**: `b518302ab7f373d31f2ed1411ca1e2903b5cc3f70576bd02c8492950ad2b3233`
- **主审注释存在**: `True`
- **独立链上证明**: `False`（根据反造假规范：注释提及主审核实不构成独立当前链上证据，判定为 UNVERIFIED）

## 三、 9 组事件签名与独立 Keccak256 校验清单

| 事件名称 | 配置行号 | 规范事件签名 | 配置 Topic0 | 独立 Keccak256 计算值 | 匹配状态 | 字符差 | 布局出处 |
|---|---|---|---|---|---|---|---|
| `CreateMarket` | 74 | `CreateMarket(bytes32,(address,address,address,address,uint256))` | `0xac4b2400...8683ac` | `0xac4b2400...8683ac` | **EXACT_MATCH** | 0 | `MODEL_SPEC_UNVERIFIED_WITHOUT_SOURCE_SHA` |
| `Borrow` | 81 | `Borrow(bytes32,address,address,address,uint256,uint256)` | `0x57095454...d42a43` | `0x57095454...d42a43` | **EXACT_MATCH** | 0 | `MODEL_SPEC_UNVERIFIED_WITHOUT_SOURCE_SHA` |
| `Repay` | 88 | `Repay(bytes32,address,address,uint256,uint256)` | `0x52acb05c...ccaa09` | `0x52acb05c...ccaa09` | **EXACT_MATCH** | 0 | `MODEL_SPEC_UNVERIFIED_WITHOUT_SOURCE_SHA` |
| `Supply` | 95 | `Supply(bytes32,address,address,uint256,uint256)` | `0xedf88704...a30fe0` | `0xedf88704...a30fe0` | **EXACT_MATCH** | 0 | `MODEL_SPEC_UNVERIFIED_WITHOUT_SOURCE_SHA` |
| `Withdraw` | 102 | `Withdraw(bytes32,address,address,address,uint256,uint256)` | `0xa56fc0ad...f58fbf` | `0xa56fc0ad...f58fbf` | **EXACT_MATCH** | 0 | `MODEL_SPEC_UNVERIFIED_WITHOUT_SOURCE_SHA` |
| `SupplyCollateral` | 109 | `SupplyCollateral(bytes32,address,address,uint256)` | `0xa3b9472a...0c6184` | `0xa3b9472a...0c6184` | **EXACT_MATCH** | 0 | `MODEL_SPEC_UNVERIFIED_WITHOUT_SOURCE_SHA` |
| `WithdrawCollateral` | 116 | `WithdrawCollateral(bytes32,address,address,address,uint256)` | `0xe80ebd7c...321142` | `0xe80ebd7c...321142` | **EXACT_MATCH** | 0 | `MODEL_SPEC_UNVERIFIED_WITHOUT_SOURCE_SHA` |
| `Liquidate` | 123 | `Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)` | `0xa4946ede...a67e41` | `0xa4946ede...a67e41` | **EXACT_MATCH** | 0 | `DECLARED_CAPTURE_PROVENANCE_ONLY_IN_T005I` |
| `FlashLoan` | 130 | `FlashLoan(address,address,uint256)` | `0xc76f1b4f...fc4f12` | `0xc76f1b4f...fc4f12` | **EXACT_MATCH** | 0 | `MODEL_SPEC_UNVERIFIED_WITHOUT_SOURCE_SHA` |

## 四、 跨链隔离对照审计 (Cross-chain Contrast)

- **BSC 白名单文件 SHA256**: `91f08b93616461604eeb4434baf1284e457b0c18849d1f9b62f3a43ff728552c`
- **BSC Venus LiquidateBorrow 配置列表长度**: `0` (空列表)
- **BSC 探针候选地址**: `0xef6d459fe81c3ed53d292c936b2df5a8084975de` (Cream Finance crUSDT 伪仿)
- **与 Robinhood 链地址重叠数**: `0`
- **跨链隔离验证状态**: `True` (严禁 BSC Venus 成为 RH 地址)

## 五、 证据阶梯分析 (Evidence Ladder)

1. **Level 1 (Topic Match)**: 状态 `PASS`，匹配 9/9，差异 0
2. **Level 2 (Emitter Allowlist)**: 状态 `PASS`，链上独立证明 `UNKNOWN_WITHOUT_ONCHAIN_BYTECODE`
3. **Level 3 (Verified Indexed ABI)**: 状态 `UNKNOWN`，发现候选文件数 2（缺失判定为 UNKNOWN，非零活跃）
4. **Level 4 (Raw Log Decoding)**: 状态 `REPORTDECLAREDOBSERVATION`，5000 块短窗 Liquidate 观测数 0（证据类型 `REPORTDECLARED`，非重新扫描解码；短窗为 0 不代表全链为 0，判定为 UNKNOWN）
5. **Level 5 (Liquidation Settlement)**: 状态 `NO_SETTLEMENT_RECORDED`，结算利润 `None`（无法折算，原因是当前本地证据窗口内无清算执行结算日志，绝对零盈利声明）

二级最终更正：调用方提供的 ABI 来源字符串只是声明，不能独立认证源码或发射者。public decoder 即使结构解码成功，也只标记 DECODED_UNDER_DECLARED_MODEL_ABI、is_verified_raw_log=false，真实身份与布局信任保持UNKNOWN；model_only及source参数严格拒绝字符串布尔/布尔伪源。表中签名是配置来源的声明，不是9事件均取得官方源体的证明。
