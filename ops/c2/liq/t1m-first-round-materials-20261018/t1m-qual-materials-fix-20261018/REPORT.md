# 代币零税原件代码身份字段形状修复报告 (T1M 2026-10-18)

## 一、9 份原件新旧 SHA256 与身份标量对照表

| 代币地址 | proxy_kind | 旧 SHA256 (首8位) | 新 SHA256 (全量) | runtime_keccak256 | implementation_runtime_keccak256 |
|---|---|---|---|---|---|
| `0x020bfC650A365f8BB26819deAAbF3E21291018b4` | DIRECT | `e9f3cb25` | `a570aa29d104691567395263579545ae62d994a48f5c323474e5dc20d8b75cb7` | `0x725781ccca82a0bf9b1f8920b2fe58ea1e4facf46d0db9f50226d6409de890fe` | `null` |
| `0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73` | EIP1967 | `d7364cf8` | `9aebf3d5e9e0f41c94896b25e5ae1627c71ee5a8183f58dca5e169b6a79cf5d0` | `0x5706be52f64875fee65a2cec0d80e47a23d8793cbe85d214b48445e2d05f5353` | `0xbe1295f37be34ffe03ad779bda0ef278907e1856b51a3be2f35ee541d75d4650` |
| `0x15f3385625D7e364C5a6216FBbceadf10fa90e7d` | DIRECT | `45d09401` | `d3766ec13412386dbec80da9eec8cb9f3688486d60efd678dbc2f65743bb1a89` | `0xf8417e03f3c68b61da2f6266abe66d0e8aa48b4f28823f1dc96cca1a090dc2ae` | `null` |
| `0x2E8c31162b855A2ffa90F6F8634643Ad6F111e18` | EIP1167 | `659e5ff2` | `9eb51e665d61e475ba7452042df5f748599fd22184066be6d4142f3eb7dd730a` | `0xf10f86b05965a827a332e6c73086f18026fbe3917f4bffbec3f938b3b5397b56` | `0x67a382a66d2b14a7032698e11c9ae4432435d2c803429d5c660692289ad10e12` |
| `0x39dBED3a2bd333467115dE45665cC57F813C4571` | DIRECT | `76a7069b` | `b9083d1982607b2ed69e4b068342b84cc3bc7ea6515134af6bf57d294d1f14f3` | `0x16c3d3ede897688ddff79262606f13bead398332e65001f192460fbac4e1fb85` | `null` |
| `0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168` | EIP1967 | `b7522640` | `4309d71eeb841b594745008b01605923a2c11baea6f2b136d2ebbc5c47d30bc9` | `0x864cc9ad53b338b82da1f7cab85ab0b3d5c8861acb422b6fec63cf36234f36a6` | `0x3a551ac5c744af57e68a1d1431ac403c0f516ffd7d224a75746aee11fc4f3baf` |
| `0x813D909Bec3d16C10a6e1E5e0a6725C332F735ba` | DIRECT | `fbbca9cf` | `8c2966bdbd1b1e9f39165cb54a3f672cbf105f0e1718f9e3797e72cecc702080` | `0x8c3767825af83d944bb61a91f760997fa6c12dc4bd3f9f46f3f4007be0440669` | `null` |
| `0xAa07A0e9209e16aC99708C3EC70159c6eF3128A3` | DIRECT | `466a9876` | `843f88f20b92d48f4b8e723168f4b796c2db71402d5edc197e082bacd56311ed` | `0x67d7a9d1677c238d9dae8679f500586f7d189e7bcda59964f3ce634dcf7363cf` | `null` |
| `0xc6911796042b15d7Fa4F6CDe69e245DdCd3d9c31` | DIRECT | `7c661f27` | `b30594dc1e0bd72f2a683f4c45d5331626a5c5605bf94d03f8a1d6f7af2f5ffa` | `0x4af7ed8b3f55d191fc8d6c2b5b3ab41c5291c07cc02aab43b58cc10bd9fcf25d` | `null` |

## 二、原样复制文件列表 (SHA256 与 OLD 完全一致)

| 文件相对路径 | SHA256 (新旧一致) | 状态 |
|---|---|---|
| `inputs/asset-plan.json` | `acf8168769045b450b83755ab3743b74d517a9a4076214fd4b421a4d0d8c782a` | COPY_SAME |
| `inputs/create-closeout-archive.json` | `bc60e8e4396d4e5ec2c0f7c1ff7acd2c87efd5c4c667c57c9b2fe51c36f451ee` | COPY_SAME |
| `inputs/cross-sender-ledger.json` | `afa452f2eb448962893556094949d9d99c362ae9129c39d14fafef705d3dfb1f` | COPY_SAME |
| `inputs/deployment-evidence.json` | `4845e132df8e0b54f8484904532a53281818e09aaed772724492910df84716cf` | COPY_SAME |
| `inputs/gas-plan.json` | `4cadf641c1e677cda1d1d9c969cf6b4f38eed19680ed82d2ab6d8520bdcc2923` | COPY_SAME |
| `gas-review/GAS-BOUND-REVIEW.json` | `87c9624af15082e649faf8c34469b9be4aa1226f336a135d1e67fb74eba50d12` | COPY_SAME |
| `qualification/v3-pool-registry.json` | `002dca837f3dd2d3d5ce9853959695449750c69688dac945f24755fe4bcdf17c` | COPY_SAME |

## 三、重建引用文件

- `qualification/arb-qualification-draft.json`: `ba4457ddc9e7d561dfe29bb9f0d9ae3263ce9ddadbf7a84494119e9666d77dde` (仅更新 source_files 9 份原件 SHA256，review_verdict 逐字保持为空字符串)
- `four-inputs.json`: `c2a92019ea170d277e12531abd67fecc31302f7905148a599efbb8db63591ac9` (仅更新 arb_qualification.sha256 为上述 draft 的新 SHA256)

## 四、没做到 / 没把握

1. 无任何代币取不到标量：9 份原件中 token 与 implementation 均已成功从原字典取得 32 字节摘要标量。
2. 严格保持六个必检字段逐字不变，未伪造、替换任何时间来源或网络/RPC/Key数据。
3. `review_verdict` 依规保持空字符串 `""`，待消费端及后续审核确认。
