# 首轮 Sender 自包含资格材料包生成报告（9 代币版）

## 一、交付文件 SHA256 清单

| 文件相对路径 | SHA256 |
|---|---|
| `four-inputs.json` | `8b4616a36136dcf07aff4f37161e5b79c18a23e6d1bfc2b0024160e4e69914a3` |
| `inputs/gas-plan.json` | `4cadf641c1e677cda1d1d9c969cf6b4f38eed19680ed82d2ab6d8520bdcc2923` |
| `inputs/asset-plan.json` | `acf8168769045b450b83755ab3743b74d517a9a4076214fd4b421a4d0d8c782a` |
| `inputs/deployment-evidence.json` | `4845e132df8e0b54f8484904532a53281818e09aaed772724492910df84716cf` |
| `inputs/cross-sender-ledger.json` | `afa452f2eb448962893556094949d9d99c362ae9129c39d14fafef705d3dfb1f` |
| `inputs/create-closeout-archive.json` | `bc60e8e4396d4e5ec2c0f7c1ff7acd2c87efd5c4c667c57c9b2fe51c36f451ee` |
| `gas-review/GAS-BOUND-REVIEW.json` | `87c9624af15082e649faf8c34469b9be4aa1226f336a135d1e67fb74eba50d12` |
| `qualification/arb-qualification-draft.json` | `bbd5c21e663919222aa3008fc68281b9015abe81011ccbbb18f2de228198773f` |
| `qualification/v3-pool-registry.json` | `002dca837f3dd2d3d5ce9853959695449750c69688dac945f24755fe4bcdf17c` |
| `qualification/asset-tax-proof-0x020bfc650a365f8bb26819deaabf3e21291018b4.json` | `e9f3cb25961ac82efb7c13bcfad453f83c60e27055b4fbc2f559ca1e9714b7b1` |
| `qualification/asset-tax-proof-0x0bd7d308f8e1639fab988df18a8011f41eacad73.json` | `d7364cf84f7cc2a9b9719a3c0d8050f0e48bd45caceac031c4bd8c049e0e2871` |
| `qualification/asset-tax-proof-0x15f3385625d7e364c5a6216fbbceadf10fa90e7d.json` | `45d09401513ead233ee313457bb05dfdd41e914148a7d522e441fc40ce440467` |
| `qualification/asset-tax-proof-0x2e8c31162b855a2ffa90f6f8634643ad6f111e18.json` | `659e5ff25172902feb8ae32f77041a1022147352f36c48c3b4bc389f877fd4fb` |
| `qualification/asset-tax-proof-0x39dbed3a2bd333467115de45665cc57f813c4571.json` | `76a7069b290097e26623806970eabc25ca93ac4b91fc345d73cd11575420e784` |
| `qualification/asset-tax-proof-0x5fc5360d0400a0fd4f2af552add042d716f1d168.json` | `b7522640a631fb7dc77a3aa5f846ffeabca407fb34c0e05f5d1c8756ffaaf23c` |
| `qualification/asset-tax-proof-0x813d909bec3d16c10a6e1e5e0a6725c332f735ba.json` | `fbbca9cfab67f450a1369e11a1621ba9e6e48a75dcc3cf9a2e7b17e97c6cd99d` |
| `qualification/asset-tax-proof-0xaa07a0e9209e16ac99708c3ec70159c6ef3128a3.json` | `466a98768fc45148d8a1ec0d1d9db8ad5723034fc4f7da53108bc512b1fb98ec` |
| `qualification/asset-tax-proof-0xc6911796042b15d7fa4f6cde69e245ddcd3d9c31.json` | `7c661f274572f7b8cdc191fb6bbd00a0493f8c40ce37a3080739adcbc538412a` |

## 二、9 代币资格判定与差分/方向模拟核对表

| 代币地址 (Checksum) | proxy_kind | 实现地址 | 每地址完整 Runtime Keccak256 | 三档 D' 差分 | 两方向 (A/B) | 判定 |
|---|---|---|---|:---:|:---:|:---:|
| `0x020bfC650A365f8BB26819deAAbF3E21291018b4` | DIRECT | `null` | 0x020bfC...: `0x725781ccca82a0bf9b1f8920b2fe58ea1e4facf46d0db9f50226d6409de890fe` | ✓ (3/3) | ✓ / ✓ | **PASS** |
| `0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73` | EIP1967 | `0xc6b81b429797e0f555440b70cd99e032d7ae947e` | 代理: `0x5706be52f64875fee65a2cec0d80e47a23d8793cbe85d214b48445e2d05f5353`<br>实现: `0xbe1295f37be34ffe03ad779bda0ef278907e1856b51a3be2f35ee541d75d4650` | ✓ (3/3) | ✓ / ✓ | **PASS** |
| `0x15f3385625D7e364C5a6216FBbceadf10fa90e7d` | DIRECT | `null` | 0x15f338...: `0xf8417e03f3c68b61da2f6266abe66d0e8aa48b4f28823f1dc96cca1a090dc2ae` | ✓ (3/3) | ✓ / ✓ | **PASS** |
| `0x2E8c31162b855A2ffa90F6F8634643Ad6F111e18` | EIP1167 | `0x3be8b97fd0e713b5abe0649fa830223b6b4bc599` | 代理: `0xf10f86b05965a827a332e6c73086f18026fbe3917f4bffbec3f938b3b5397b56`<br>实现: `0x67a382a66d2b14a7032698e11c9ae4432435d2c803429d5c660692289ad10e12` | ✓ (3/3) | ✓ / ✓ | **PASS** |
| `0x39dBED3a2bd333467115dE45665cC57F813C4571` | DIRECT | `null` | 0x39dBED...: `0x16c3d3ede897688ddff79262606f13bead398332e65001f192460fbac4e1fb85` | ✓ (3/3) | ✓ / ✓ | **PASS** |
| `0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168` | EIP1967 | `0x68184c449e1a8f34fa18d289737129fd27b66f8f` | 代理: `0x864cc9ad53b338b82da1f7cab85ab0b3d5c8861acb422b6fec63cf36234f36a6`<br>实现: `0x3a551ac5c744af57e68a1d1431ac403c0f516ffd7d224a75746aee11fc4f3baf` | ✓ (3/3) | ✓ / ✓ | **PASS** |
| `0x813D909Bec3d16C10a6e1E5e0a6725C332F735ba` | DIRECT | `null` | 0x813D90...: `0x8c3767825af83d944bb61a91f760997fa6c12dc4bd3f9f46f3f4007be0440669` | ✓ (3/3) | ✓ / ✓ | **PASS** |
| `0xAa07A0e9209e16aC99708C3EC70159c6eF3128A3` | DIRECT | `null` | 0xAa07A0...: `0x67d7a9d1677c238d9dae8679f500586f7d189e7bcda59964f3ce634dcf7363cf` | ✓ (3/3) | ✓ / ✓ | **PASS** |
| `0xc6911796042b15d7Fa4F6CDe69e245DdCd3d9c31` | DIRECT | `null` | 0xc69117...: `0x4af7ed8b3f55d191fc8d6c2b5b3ab41c5291c07cc02aab43b58cc10bd9fcf25d` | ✓ (3/3) | ✓ / ✓ | **PASS** |

## 三、43 池计数与来源

- **池数量**：43 个，全部为纯 Uniswap V3 池，且与白名单 `whitelist-v3-9tokens.json` 的 `approved_v3_pools` 原顺序与大小写完全一致。
- **池代码哈希与费率**：`v3-pool-registry.json` 中包含 43 个池各自的 `pool_code_hash` 与 `pool_fee_pips`。
- **排除代币说明**：原候选第 10 名 `0xd0601ce157db5bdc3162bbac2a2c8af5320d9eec` 因属于 Beacon 代理闭包不可静态钉死，已被裁决判 FAIL，未为其生成任何资格证明文件，亦未包含在池与代币白名单中。

## 四、没做到 / 没把握

1. **transferFrom 真实测量**：因节点状态下持币方对套利合约或 EOA 的 allowance 为 0，9 个代币在模拟中 `transferFrom` 均无法直接触发转账，按裁决要求记录为 `ALLOWANCE_UNAVAILABLE; not directly measured; see ruling 修订 2.1`，未伪造任何 stateOverrides 授权额。
2. **review_verdict 终审留空**：严格遵守 spec 约束，`arb-qualification-draft.json` 中 `review_verdict` 保持空字符串 `""`，不得填写 `ACCEPT`，等待一级审核（T1M）核对通过后填写。
3. **跨池税率特化没把握**：两方向测量针对选定持币池 H 验证了零税与到账精确，但代币是否针对特定未知池单独设置税收逻辑（如 T7 的工厂池识别逻辑），测量本身无法排除，依赖生产环境逐笔 `eth_simulateV1` 净利事件断言兜底。
