[DONE] N014 SOL 14正净额签名者画像交付

基本信息与状态
- 状态：DONE (无子代理/无模型监督; 耗时<=30min; 仅用冻结数据集)
- 源码提交：`49d3c729e075fd79b58ef4466f2dd6c66305b750`（工作树clean，仅文档与工具）
- 14地址群组SHA256：`5225c0c878f7e619b8c57b544018eb454888b90b6015113d972fa65102507073`

保守筛选器判定（0失败 ∩ 0小费 ∩ p90本金≤$300）
- 14签名者分布：正净额合计 $21,717.83/天 vs 负净额 -$20,620.95/天，已知净额 $1,096.88/天；>$300有9个，$10–300有5个。
- 筛选统计：0失败4个，0小费6个，小本金(p90<=$300)10个。
- 严格交集：仅1个（`AXmnRBrNtYYyyo82cLBBhnWJ7o1iqNLZbuEVpDB3V666`，已知净额$303.06/天，6候选套利，0失败，0小费，p90本金$97.94）。
- 敏感性交集(失败<=候选)：2个（增加 `CzYQ2kFnBxsNEt9Zy34vQ3n5fSDhvA4o4XaTnq1rLvyr`，4失败/6候选，p90本金$11.70）。
- 裁决结论：唯一样本通过者在同窗口发送3,531笔非套利交易(98%调用其专有合约)，样本套利仅6笔；费率竞争与我方捕获度UNKNOWN。零失败不等于未来无损，不构成上线授权；SOL维持低成本待命，不做执行投资。

抽样复核与外部附件
- 3笔原始数据断言通过：cCWqDX.. (0tip/0fail, PASS), 9XxgFX.. (tip/0fail, PASS), JLp4Aw.. (664fails, PASS)；14签名者失败数与费用对账100%一致；测试退出码0。
- 外部数据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol/n014_20261009T221115Z/`
  - `signer-profiles.json.gz` (SHA: `64439429550cb77dea41c4059ec6e4d0ab669925285851fbbb6fa1696555dce4`)
  - `signer-profiles.csv.gz` (SHA: `9645472acedf842850132226622ffe69c257aff2dab970df4db2341cc53e8340`)
  - `raw-recheck.json` (SHA: `730b04fde036a75c5334305c16692d2f15c22e7c8c0db0aad26a01a91d6eb4ec`)
  - `RESULT.json` (SHA: `95fdc5490ea686c68b8cb48236cd3aaff6c15db5e66c36c7a7aa294660857811`)
