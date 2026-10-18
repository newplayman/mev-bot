# 首轮真实套利上机执行计划 (STAGING-PLAN)

## 1. 实盘机目录规划与 SHA256 清单
实盘机目标目录：`/home/ubuntu/ohio_research/t1m-first-round-20261018/`
- `runtime-config.json` (`d34e5211f55df9c136d4e4f4c369509548b21f85a351f56ccdc52e5c11e49b92`)
- `readonly-extension-ledger.jsonl` (`bf94c808f0571d2da018816db14e133156afaaef6f9c808f8161e722049d624e`)
- `v3-pool-registry.json` (`002dca837f3dd2d3d5ce9853959695449750c69688dac945f24755fe4bcdf17c`)
- `USER-AUTH-R9.1-DRAFT.txt` (`2fe2ce84fffaa4d605e2c6cbcd54980bd0dce88d36d093b76f34f8e280c0ccc7`)
- `evidence/evidence-manifest.json` (`a462a34084ea7df4958bcbf2f60272b37c29afc701f856a67b02db588da3fedd`)
- `evidence/onchain_smoke.json` (`2ec8e40e274f093c9a2d6569742a02f7b7be10ca010652b5024cd6f8bd93ec39`)
- `evidence/onchain_smoke-source.json` (`abee2fef1a55a30dfacec70b628d22fcddefa5a1dd29cdd7e889b59cee7f14dd`)
- `evidence/six_hour_would.json` (`7903c552af295d2bc9617e4eb8c7db4525869e0f02e54f2e5082bfbe0aad9e6d`)
- `evidence/six_hour_would-source.json` (`d4352ff2f162bb35dfc8fd9c14cae6ba01ad7aa15cbeec618b89015984d288f2`)
- `evidence/posthoc_lite.json` (`360bf116b7a5e55d18a1d34aafb90499bdafc4583aac73ff36ea9d2462bee3f0`)
- `evidence/posthoc_lite-source.json` (`5c3e32c22cdbdd006f118eb04309e02fc55bb6035cdd58787e5e5a2871f7cebc`)
- `evidence/independent_review.json` (`e06ad76a3b9784281653291cdd4da2da006ddf909c3332da095f0f77ba7526f0`)
- `evidence/independent_review-source.json` (`5a868a07e1b25743481f597bafd4e23d04d12e37dc07a505e83e97e7cab7cf2f`)
- `evidence/readonly_review.json` (`96221440379831b0d8c6a68498f8a9eb4eb9a76cd308e9e137d2d902156bde57`)
- `evidence/readonly_review-source.json` (`c6102ed18cb31dfff17261d37d79fddf3e4ff0b55f3fcabc3d15dde485bd0421`)
- `evidence/arb_ledger_extension_approval.json` (`1031ccc7cc7b6423f1195ec70775e070dd60d33bfd3b00d0441f66ffa45fbd07`)
- `evidence/arb_ledger_extension_approval-source.json` (`72b0646c52195e08eec63da4324ffd82f230b1dfd2d09dcbebeed80fe7ba5152`)
- `evidence/user_batch_authorization.json` (`a42a10e59bc03ecac3e963e18359722d49820a5a19f9d1ff9cead1e6f7b2e943`)
- `evidence/signer_reference.json` (`2b2192de9af4452bb98452d185ae2b6d0f343fa783e2d968dd0901efd9d8c463`)
- `evidence/host_config_approval.json` (`82867fbf837648234910ac41f75802d981cf14e53602bcb8f53ace723c93ae81`)
实盘机既有文件只读引用：
- 原生账本：`/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl` (`b1a090720174fb1b90ad14b037f78b94d66cb78bfe28be4843be5278f3b5d41a`)
- 共享生产锁：`/home/ubuntu/ohio_research/probe-wallet.lock`
- 签名私钥：`/home/ubuntu/rh/secrets/probe_key` (`b2e6dfce3c12dde97dacb77964ff29777c5c01f1d9905c6537f7956cc7907eb8`)

## 2. r7_batch.py readonly 模式逐字 argv
```bash
python3 src/r7_batch.py \
  --mode readonly \
  --config /home/ubuntu/ohio_research/t1m-first-round-20261018/runtime-config.json \
  --evidence-manifest /home/ubuntu/ohio_research/t1m-first-round-20261018/evidence/evidence-manifest.json \
  --journal UNKNOWN_NEEDS_USER \
  --inputs /home/ubuntu/ohio_research/t1m-first-round-20261018/inputs \
  --producer-journal UNKNOWN_NEEDS_USER \
  --output /home/ubuntu/ohio_research/t1m-first-round-20261018/readonly-output.jsonl \
  --extension-ledger /home/ubuntu/ohio_research/t1m-first-round-20261018/readonly-extension-ledger.jsonl \
  --wallet-lock /home/ubuntu/ohio_research/t1m-first-round-20261018/readonly-wallet.lock \
  --final-level1-record /home/ubuntu/ohio_research/t1m-first-round-20261018/final-level1-record.json
```
说明：`--extension-ledger`、`--wallet-lock`、`--final-level1-record` 分别与 config 中的 `readonly_state` 及 `final_level1_record_path` 严格一致。

## 3. 还缺什么表 (UNKNOWN_NEEDS_USER)
| 缺失项 | 出现位置 | 为什么取不到 | 建议处理人 |
|---|---|---|---|
| `attempt_history_sha256` | `readonly-extension-ledger.jsonl`<br>`arb_ledger_extension_approval.json`<br>`arb_ledger_extension_approval-source.json` | 实盘机上尚未落盘真实 `attempt-history.json` 生产文件 | 实盘机运维/二级工程负责人在上机前落盘并实算 SHA |
| `reviewer_id` | `evidence/independent_review.json`<br>`evidence/independent_review-source.json` | 代码强制要求 `author_id != reviewer_id`，交付作者不得自审 | 非作者的独立审查人员审阅代码后签字 |
| `reviewer_id` | `evidence/readonly_review.json`<br>`evidence/readonly_review-source.json` | 需等待实盘机 readonly 运行产生输出后由审查人核验并签字 | 独立审查人员在完成实盘只读运行后签字 |
| `--journal` / `--producer-journal` 路径 | CLI readonly 命令入参 | 属于实盘上机运行时指定的新鲜 T551 日志流文件 | 实盘执行人员在上机时指定当前活跃的 journal 路径 |

## 4. 顺序依赖说明
1. **物料就绪**：将本 staging 目录同步至实盘机规划路径，放置资格包 `inputs` 目录。
2. **账本前置补全**：实盘机落盘 `attempt-history.json`，核算真实哈希并更新关联证据与 genesis 账本。
3. **独立代码终审**：独立审查人审查 `candidate-b1` 代码并在 `independent_review.json` 签署非作者 `reviewer_id`。
4. **实盘只读预检**：以 `--mode readonly` 运行 `r7_batch.py`，核验证据链与预检决策。
5. **只读审查签署**：审查人员对 `readonly-output.jsonl` 进行核验，签署 `readonly_review.json`。
6. **一级终审准入**：生成并签署 `final-level1-record.json`，满足 live 模式准入条件。
