[NEED-APPROVAL] 用户 CREATE 同意原文定稿，已补一级15:24要求的元数据与历史路径证据；仅交一级，仍不是用户授权，未发送 t2。

同意按本人已贴 RH 常设 R2 信封（SHA 5358cf6c87faa28f7efbd95b9a94798e3a2f609b34583438cbabed2ac53e933b），使用 T197 冻结发送器 ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b、源清单 1066ceb6494438d39da80db4f280fd9a0192908a149da2bb04e6dfbcaf975642、runtime-config 257d19a27aab5d4f208e0e144258130c0a3074009aa9844daec9e044baa26cf1、CREATE 资格 manifest ada38e608ea25b0d15087b798092c779b394f936e0ab8c75621c1a687d98acd5，仅由 t2-liq 依下列精确 live 命令执行 RH 4663 的一笔 CREATE，value=0，部署者及 owner=0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A；initcode SHA 789a9f874035d837486b0b09e1d07a258f36046b5045e1f63161446ed4c7444d。沿用 R2 窗口至 2026-10-21T19:38:20Z 和全部 wei 闸：CREATE≤300000000000000、UTC日≤1000000000000000、信封累计≤2000000000000000、余额底线400000000000000；仅 rh_official 单路由，签前同 SHA 现取 latest 核 nonce/余额/baseFee，maxFee=min(准备maxFee,3×latest baseFee) 且≥latest baseFee，重核所有费用帽；bootstrap proof 60ad5b4dc7c5e77b0db0683c345f3f21557004be2e81e4648c22b8d4c642cc5b 只在2026-10-16T00:00Z前及nonce318/余额绑定仍有效时使用。发送预算余31不扩大；UNKNOWN/失败/预算耗尽即停，不重试不回退不重发，发后待只读对账。至少15块确认后核 getCode SHA=adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4、owner=部署者、PoolManager正确，并核nonce恰+1、余额差=gasUsed×effectiveGasPrice及账本收尾。以下只读命令与 live 命令除 --mode、--ledger、--lock 外逐字一致；只读录制回放不是当前链上状态预飞，实际签发必须走发送器现核，不使用回放适配器。

实际发送机工作目录（两命令相同）：
```sh
cd /home/ubuntu/ohio_research/rh-create-t197-cli-20261015T145845Z
```

已验证 readonly 命令（调用前按 commands.json 注入 PYTHONPATH=adapter 与只读回放环境；key-file 仅传路径，审计0次读取）：
```sh
/home/ubuntu/probe_venv/bin/python3 /home/ubuntu/ohio_research/rh-create-t197-cli-20261015T145845Z/package/create_entrypoint.py \
  --mode readonly \
  --stage create \
  --out /home/ubuntu/ohio_research/rh-create-t197-cli-20261015T145845Z/execution \
  --bootstrap-dir /home/ubuntu/ohio_research/rh-create-t197-cli-20261015T145845Z/bootstrap-dir \
  --bundle /home/ubuntu/ohio_research/rh-create-t197-cli-20261015T145845Z/ops/c2/liq/rh-create-t197-final-qualification-20261015T145845Z/manifest.json \
  --authorization /home/ubuntu/ohio_research/rh-create-t197-cli-20261015T145845Z/package/RH-LIVE-STANDING-USER-AUTH-DRAFT-R2-20261014.md \
  --key-file /home/ubuntu/rh/secrets/probe_key \
  --ledger /home/ubuntu/ohio_research/rh-create-t197-cli-20261015T145845Z/verification/temp-ledger.jsonl \
  --lock /home/ubuntu/ohio_research/rh-create-t197-cli-20261015T145845Z/verification/temp-wallet.lock
```

待用户确认后仅由 t2-liq 执行的 live 命令（必须清除测试回放环境：PYTHONPATH、REPLAY_RAW_DIR、INSTRUMENT_LOG_PATH、PACKAGE_DIR、GUARD_LOG；不得加载测试adapter；本线未执行）：
```sh
/home/ubuntu/probe_venv/bin/python3 /home/ubuntu/ohio_research/rh-create-t197-cli-20261015T145845Z/package/create_entrypoint.py \
  --mode live \
  --stage create \
  --out /home/ubuntu/ohio_research/rh-create-t197-cli-20261015T145845Z/execution \
  --bootstrap-dir /home/ubuntu/ohio_research/rh-create-t197-cli-20261015T145845Z/bootstrap-dir \
  --bundle /home/ubuntu/ohio_research/rh-create-t197-cli-20261015T145845Z/ops/c2/liq/rh-create-t197-final-qualification-20261015T145845Z/manifest.json \
  --authorization /home/ubuntu/ohio_research/rh-create-t197-cli-20261015T145845Z/package/RH-LIVE-STANDING-USER-AUTH-DRAFT-R2-20261014.md \
  --key-file /home/ubuntu/rh/secrets/probe_key \
  --ledger /home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl \
  --lock /home/ubuntu/ohio_research/probe-wallet.lock
```

仅三处 argv 差异：

|参数|readonly|live|
|---|---|---|
|--mode|readonly|live|
|--ledger|/home/ubuntu/ohio_research/rh-create-t197-cli-20261015T145845Z/verification/temp-ledger.jsonl|/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl|
|--lock|/home/ubuntu/ohio_research/rh-create-t197-cli-20261015T145845Z/verification/temp-wallet.lock|/home/ubuntu/ohio_research/probe-wallet.lock|

- 同解释器 /home/ubuntu/probe_venv/bin/python3，已只读核 Crypto/eth_account 可导入；系统 /usr/bin/python3 缺 Crypto，未用作候选命令。
- 测试环境差异仅录制传输与安全审计仪器，冻结发送代码未改；真实live不加载adapter。原--out路径已用rename保留到verification/retained-readonly-execution，原件未删，future live同--out现为空位。
- 发送机 CLI exit0、资格ACCEPT、真实bootstrap load/genesis PASS、15/15 raw、停点BEFORE_SIGNER_FACTORY；key/socket/flock均0，160项传输源前后不变。CLI status标签DATA_READY_QUALIFICATION_BLOCKED有已知命名反直觉，只采实际qualification/gates。
- 原件 ops/c2/liq/rh-create-t197-actual-cli-evidence-20261015T152118Z，ROOT-T206；本轮0新链RPC、0真实key/锁账/签发，余31。

补充验收（一级15:24要求，0 RPC）：

- 实盘机15:24:57Z仅lstat：同一--key-file路径存在、普通文件、非链接、mode0600、ubuntu(uid1000/gid1000)、65字节（64–67范围）；不读内容。原件 ops/c2/liq/rh-create-key-metadata-proof-20261015T152828Z/sender-key-lstat.json，SHA 6b64ec8b4e841399b20f8c3f5e2b1be5abb2202e4b715dcaf57d988b6441190c。
- 历史R033成功probe路径链：同一EOA/4663，原config SHA ea7d800fb6391da7facff42b84d50085a9526a1efb463b7a5b90798444518737 与live-exit、artifact清单三处同；live-start明确--config指向该文件；冻结b854a1b8发送器从config[key_file]加载签名；5笔canonical receipt均status1，nonce219–223，余额差=gas费。详 ops/c2/liq/rh-create-key-metadata-proof-20261015T152828Z/historical-path-provenance.json，SHA f2dd99a9ad88f9daa2ed7409c44a7cd1a82f477f613bcd6676204f29dde6e2d3。
- 该证据证明历史成功发送配置使用同路径，不声称比对当前密钥内容；真实signer仍须核地址=冻结EOA。不读key/0新RPC/余31。
