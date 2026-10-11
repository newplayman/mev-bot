[DONE] N-C 本轮交付（短 smoke；完整窗口未启动）

## 输出

- 汇总：`ops/t2/nevm/NC/RESULT.json`；链级短 smoke说明：[NC_CENSUS_CHAIN_CN.md](../../../docs/onchain-research/nevm/NC_CENSUS_CHAIN_CN.md)。
- 英文提交（无 push）：实现 `836615cad8183d1fa5ea979b58cde975031bb083`；覆盖率门槛 `30c89bbf80cb62d48a5a7bc81a6757130da3b949`；窗口重试 `c56f7b9275818c76356cfad6364c905f9bae6253`；M10 missing-fee 约束 `fab0aa1ff1dd1e7e9d49b6f75cd86e006bf558d7`。
- 最终源码 SHA256：`evm_arb_census.py` `29d50d169f3f3744919fb42aeec81ff89fd159649434184355853c011ee0bead`；`nc_launch.py` `bad31f780a0664f82d9420faa41a8f81c850d160a8d4dd27eeed4c78ed70cc3c`；`nc_arc_prepare.py` `003f07f42a7619afa5777f28153f03853a1a28a67700a374af84bb6e74cded94`；`nc_campaign.py` `1bd0b92372852a93547c0f14d055856588c0ab8440c9f72419eb7caa99275a25`。
- T2c 真实 raw 重算/字段抽验覆盖 Gnosis 3 笔；历史 top20/30 笔表见 [T2C raw audit](../../../docs/onchain-research/nevm/NC_CENSUS_T2C_RAW_AUDIT_CN.md)。
- 启动器：`tools/onchain_research/nc_launch.py`；汇总入口：`tools/onchain_research/nc_campaign.py`；RPC 配置只用 `nc_rpc_pools.json`。
- F1 可继续拆到单块；F2 `IncompleteRead` 留错误和截断元数据，不解析为完整 JSON；F4 只对明确 method 不存在永久停方法；F3 HyperEVM/Monad span 50、Sonic 500；N-C RPC rate 对 HyperEVM 设为 0.8 rps。
- M9 按 `gross < max(min_gross_usd, same_tx_gas_usd)` 判尘埃，并同时保留含/不含尘埃汇总。
- M10 可全窗口扫完整 block receipts；receipt 集不全时枚举 block tx 后逐笔取 receipt，receipt 缺 `from`、必需 L1 字段或未证实的其他费用归属都会让整体 coverage 保持 PARTIAL/UNKNOWN。trim 全日全局去 3 笔成功 tx，再扣该日成功 signer 集合的已知失败费；sender top1 与 contract top1 分开。
- 结论由数据判据计算；短样本/n<20/分母≤1e-9 为 DEGENERATE 并排除。未知 topic/DEX、未定价、>50k suspect、receipt 错误和未归属费用不填 0，不宣称全链上界。负结论可接受，且可能是预期结果。

## 前台 smoke 与网络范围偏差

- 公共 RPC 已实测 chainId：100/8453/5042；head 分别 48697244/52455498/25369459；区间 end block 时间为 2026-10-11 06:32:15Z / 06:32:21Z / 06:32:26Z。
- Gnosis 命令：`python3 tools/onchain_research/evm_arb_census.py --chain-id 100 --rpc-file tools/onchain_research/nc_rpc_pools.json --from-block 48697205 --to-block 48697243 --out '/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nc/20261011T055925Z/smoke/high_gnosis_39b' --workers 1 --max-requests 1000 --max-bytes 67108864 --no-competition --scan-actor-failures` → exit 0；39 blocks/190s、121 logs、35 candidates、13 cyclic、12 priced；headline gross `$0.1262763762`，成功费 `$0.0000692432`；DEGENERATE（190s、n=12）。
- Base 完整命令：`python3 tools/onchain_research/evm_arb_census.py --chain-id 8453 --rpc-file tools/onchain_research/nc_rpc_pools.json --from-block 52455459 --to-block 52455497 --out '/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nc/20261011T055925Z/smoke/high_base_39b' --workers 1 --max-requests 1000 --max-bytes 67108864 --no-competition --scan-actor-failures`（外层 `subprocess.run(timeout=115)`）→ timeout；保留 1,421 logs/152 candidates，未生成 result，金额 UNKNOWN。
- Arc 完整命令：`python3 tools/onchain_research/evm_arb_census.py --chain-id 5042 --rpc-file tools/onchain_research/nc_rpc_pools.json --from-block 25369420 --to-block 25369458 --address-file '/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nc/20261011T055925Z/smoke/arc_v4_manager_address.json' --address-topic-map-file '/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nc/20261011T055925Z/smoke/arc_v4_manager_topics.json' --out '/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nc/20261011T055925Z/smoke/high_arc_v4_topic39b' --workers 1 --max-requests 1000 --max-bytes 67108864 --no-competition --scan-actor-failures`（外层 `subprocess.run(timeout=115)`）→ exit 0；39 blocks/19s、29 V4 logs、0 candidates；仅 Manager 地址 smoke，地址枚举不全。
- Gnosis 与 Arc 已结束分析的 smoke 调用了源码旧默认 `coins.llama.fi` 历史价格 API，各一次；这超出本任务只允许公共文档/只读 RPC 的网络范围，是本轮执行偏差。Base 在定价前超时。已停止额外网络访问；后续 collector 强制 `--no-external-price`，USD 数值保持 UNKNOWN。旧 smoke 的 API 派生 USD 仅作为偏差记录，不用于 N-C 判决。
- Arc 起初 11-topic OR 触发 `invalid params`/`requested range too large`；主题按地址拆分为 PoolManager→V4、工厂枚举池→V3 后才成功。完整 Arc 启动仍要求先完成官方 PoolCreated 全枚举及每池 `eth_getCode`。

## 测试、采集计划与未决

- 命令：`python3 -m unittest tools.onchain_research.test_nc_census tests.test_nc_campaign -v` → 21 tests，OK；覆盖 F1–F4/M9/M10、六类判据 fixture、trim 排名翻转、每日全局去重、短分层/6h判据、跨重启请求 ledger/截止、full/sparse receipt 和真实 T2c raw 3 笔 `analyze()`+价费复算。
- `python3 -m py_compile tools/onchain_research/evm_arb_census.py tools/onchain_research/nc_launch.py tools/onchain_research/nc_arc_prepare.py tools/onchain_research/nc_campaign.py tools/onchain_research/test_nc_census.py tests/test_nc_campaign.py`、`python3 tools/onchain_research/nc_launch.py --help`、`python3 tools/onchain_research/nc_campaign.py --help`、`git diff --check` 均 exit 0。历史完整 census 未用新 pipeline 重跑。
- T2c 基线 HEAD/source SHA256：`d28c74e14727b45e8b73d28a251b2b29d77b9fbb` / `7f88fc0e0bce60e458d6d8021f37028774f66f416841185c76e702355dc86abb`；本次核对时 Gnosis raw receipts SHA 为 `f3e56ebd07e985bb06cdb1cf0a719fec0781ffd3f9461b6cf0be50c0b4503e70`，旧 audit 记 `65a70c...`，因此标记缓存已变更，以当前抽验结果为准。
- 完整前台启动命令：`python3 tools/onchain_research/nc_launch.py --data-dir '/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nc/20261011T055925Z' --max-hours 24 --max-requests 300000 --max-bytes 8589934592`。本轮未运行；Gnosis 72h、Base六个分层小时、Arc完整枚举+最近6h均留待二级执行。窗口 manifest/失败请求 ledger/cache 可恢复；无后台 collector。
- `git status --short` 在交付提交后应为空；本轮只提交本任务授权代码、测试、NC文档与NC ops材料；不 push。
- 角色卡 `ops/t2/nevm/ROLE_CN.md` 在本 wt 不存在；按总协议和用户逐项指令执行。验收报告见 [REPORT-T084-HIGH.md](REPORT-T084-HIGH.md)。
