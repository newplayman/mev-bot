[DONE] PASS
审查对象：冻结 commit `79a64680573b05797f06f547751dab1dccdf60f4`；runner SHA `242c7106eea38d8c57d83be9a6f76a4ebdfea2613b307ee6df2f3dc7402db0fa`。
文件 SHA：pack `a4327fd8baa46dca4558343fff4f354ae784336016c2e6346017e34da48d04ff`；config `3f2a70915252ed3adc8f26e606e60b7a02711c257984273e2c6559cd41f9fda0`；checker `bd25f18bc44c043028f54b4d0de2d9cb27034c7a9dbfed0fdca6351e3b2c8e18`。
核对：schema必填字段、auth refs、显式 gas_hard_limit、报价时效/预算、nonce与route硬闸门、journal复用及超时保留、依赖说明与待一级审真钱命令均符合 R021。
限制已明确：`fee_semantics_confirmed` 是操作者确认字段；preflight route identity PASS 不代表 send capability，`send_support` 保持 UNKNOWN。
验证命令：`PYTHONDONTWRITEBYTECODE=1 python3 ops/t2/liq/T001/r011c_preflight_offline_check.py`。
输出：`OFFLINE_FAKE_PASS`，`reserve_usd=0.356400`，8 fake calls，credential/key/sign/send=0；checker 命中 credential path 会立即拒读。
反例：synthetic stale quote、reserve>$1、nonce mismatch 均 STOP；5 个用户 bash block `bash -n` 通过。未执行用户命令，未访问网络或真实凭据。
