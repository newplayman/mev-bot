# N015 Archway 交付摘要

**范围**：官方免 key HTTP GET；冻结样本 2026-10-11T02:35:02.716764Z–03:10:03.640113Z，共 2,100.79s。采 `rpc.mainnet.archway.io` status/block/block_results/tx_search，10s 周期、单请求间隔至少 2.1s（<=0.476 req/s），736 请求/736 HTTP 200/0错误。时序系统抽样，不是概率样本。

**主网核验**：`archway-1`，版本 `0.38.17`，`catching_up=false`，`tx_index=on`；末高 17,274,449。状态站 GET 200。官方 docs 说明 gas rebate、DIT、Contract Premium；比例可治理修改，reward record 需 withdrawal 才转 reward_address。Astrovault 在 Archway Connect 项目页可见（原始页 266,181 bytes），这不证明当前部署/成交。

**范围数字**：status 高度分母 371；184 个独立 block 高度（184/371=49.5957%），tx_search 页大小100、184次查询，total_count合计1、返回唯一交易1。block data / block_results 交叉一致：184 高度中仅1有交易。真实样本1<3，`DEGENERATE_EXCLUDED`，总裁决排除。没有全链零断言。

**实际交易**：高度17,272,201，hash `FFE89EDA8BE08E078192249C0372E75BB610D6420B52B4BBCBCDBF4C4D337AB8`，code0；唯一消息 `/ibc.core.client.v1.MsgUpdateClient`，不是DEX成交。auth_info fee=`257219100000000000aarch`，gas wanted/used=`285799/190443`，tip字段未见；FeeGrant grantee=`archway1yghndrffay859ma2ue4pa2cltw640vta3jlf42`，granter与实际 coin_spent spender=`archway1ktka5q3cnsy3ar7qwj2huzz6qj9q4ys7h74l9y`，coin_spent与声明金额相等。币价、USD费、套利毛利UNKNOWN。

**奖励核算**：184个抽样块 finalizer 含3,312条 BeginBlock validator `rewards`，合计`581806293427190812432.983359155282639417 aarch`；不认作 dApp rebate 或 DEX 毛利。官方奖励 params/pool/block_rewards_tracking REST 路径均501，当前比例/合约 owner/reward address/奖励提现UNKNOWN。

**严格闭环**：观察样本 DEX 成交0/1；候选、signer、top1、3–4跳、同 owner 同资产 gross 付出/回收、中间资产dust、净利、价格源 UTC、可达覆盖 UNKNOWN。日化未计算；公式`verified_net_profit / observed_window_seconds * 86400`。建议“待命”；未建议放弃全链，且不以100 USD为关闭阈值。

**来源与 raw**：官方 Docs、GitHub、Status、Connect 与接口 URL/HTTP 元数据见 `RESULT.json` 与外置缓存 manifest。实际奖励 REST探测501；docs直抓有5条空/超时 body，保留错误元数据；页面正文依据可浏览官方网页。外置缓存：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/ARCHWAY/20261011T023202Z`，约5.4 MB，逐响应SHA在manifest。

**实测命令**：
- `python3 -B tools/onchain_research/n015_archway_analyze.py --raw <cache>/raw/run5 --out ops/t2/nevm/N015/ARCHWAY/RESULT.json` → `unique_tx_hashes=1`, `DEGENERATE_EXCLUDED`, `body_sha_and_length_verified=736`, `body_integrity_failures=0`。
- `N015_ARCHWAY_RAW=<cache>/raw python3 -B tools/onchain_research/n015_archway_test.py` → `Ran 5 tests ... OK`；五项均针对真实保存的 HTTP 原文，无合成回执。
- `python3 -B -c '...'` 三个脚本 compile → `COMPILE_OK`。

**收尾**：commitSHA `1c135cd49f18a014daacc4ce3af208cb14460b08`；gitStatus `clean on nevm/n015-archway at primary artifact commit`；未修改 N003 或他线。
