# N-G2 NAVI 交付记录（T097 参数澄清续作）

## 当前口径

机器结果为 `CURRENT_PARAMETER_SCENARIO_STANDARD_MODE`，不等于30天历史实际参数或完整可达净利润。NAVI Move `calculate_liquidation` 明确区分 liquidation_ratio 上限、liquidation_bonus、treasury_factor；事件 `debt_amount` 在 Move 发射前剔除多还退款。按事件实际偿还USD × 当前抵押reserve bonus，扣 treasury_factor 得执行者bonus。RAY尺度以官方 Move RAY 语义/示例与reserve原始值交叉核对；没有把ratio/threshold当bonus。

当前reserve来自链上Storage父对象 `0xe6d4c6610b86ce7735ea754596d71d72d10c7980b5052fc3c8cdf8d09fea9b4b`，asset IDs 0–34（包含32–34新映射）。原始返回：单独ID32 req `ed9bc82a1d85fa49430711b5636a3eb38162d53d74673c670a5dc4010fa5146b` / response `8ae91a13a09e369a5df7b00fb0d9eba1bc2a2f73ab1b1c79d6b5454ab5f2ad83`；ID33 `2978ce4e3242153538ff6b2e0ce18df0b00cbed6387fd545f6f580f9664a6b6c` / `1854c3c8f1ab7614eab3b7e0b58b33445559e47dfe14bef495776662a8a62abd`；ID34 `ef9fdcbd9d1d2a2839dba2ed13b9cafcba8021d04f0898f975bc26359f774fed` / `bc2852b15466e799dd67751a59f1238d82bbfd4e68dc5d237a3e227776c7003c`。ID0–31批量请求 `e0e23fbcdfbff759e846beead58a1be2a4e6d1039e072dece9ca2bebfa0e6122` / response `6851bf460e4257336975c63f7aedf871a952fc5e714bf040c21101c0edf97d91`。均HTTP200；query与字段原文在新raw ledger。GraphQL没有返回checkpoint sequence；按当前读时参数场景，保留每reserve last_update_timestamp。

`RESULT.json` 的情景值：gross bonus `$1,106,693.53`；扣treasury执行者bonus `$470,629.05`，事件覆盖 2,242/2,242；30锚点日中位 `$3.61`、峰 `$249,506.71`（2026-09-20 09:42:25Z），峰/中位 `69,201.70`。锚点桶、actor数量及top1事件份额见机器结果。最大事件actor 0x7da6…8155：事件份额56.51%、情景bonus份额26.56%、gas后且未扣flashfee net份额25.93%。

Gas复用旧effects，每unique tx扣一次，2,236/2,236，执行者承担gas `$7,608.68`。按tx known-net去top3后30日均值 `$10,647.45`；5%/10%假设达到 `$532.37/$1,064.74`，比50美元多 `$482.37/$1,014.74`。达到50美元的锚点日为6/7天。条件情景判据MEETS，但实际share未测，flash fee `0/2,236`覆盖、完整net UNKNOWN，因此不给无条件推进裁决。Debt mark到事件时间差中位22,505.55秒、最大45,163.91秒。$16.51m旧collateral-debt mark明确作废，不再叫奖励。

已有sample PTB仅用于样本内oracle/flash函数证据，flash借还金额、当时有效费率与手续费未解码；emode分支、历史reserve参数变化、DEX滑点、失败费和设施成本 UNKNOWN。首次可清算延迟 UNKNOWN。合成值不代替raw。

## 可复跑 / 实测 / 验收

复跑：`python3 tools/onchain_research/ng2_navi_current_params.py`。测试：`python3 -m unittest tools.onchain_research.test_ng2_navi_current_params -v`（2 tests OK）；`PYTHONPYCACHEPREFIX=<外置data_dir>/pycache python3 -m py_compile tools/onchain_research/ng2_navi_current_params.py tools/onchain_research/test_ng2_navi_current_params.py`。CSV `navi_liquidations.csv`、`navi_transactions.csv`、`navi_daily.csv`；报告 `docs/onchain-research/nevm/NG2_SUI_LIQ_ECON_CN.md`（≤40行）。

新增current参数raw位于外置 `.../high/current_params_t097/`，4请求/4响应，Sui间隔2.6秒，响应最大86,806 bytes；manifest SHA `e26a43fb4f9c4323a8bee932a8dfb0f9cdbaabb4717bab4793f08821d8fceade`。旧NF/NG2 raw只读未改。旧manifest SHA：high `c920e7ef07150b6a8de085353592e33d8af0f105918dc2cf7069a45cfd8e64e2`；continuation `d5348aa5e15a692454511682c4aa7acf149ded3677cc75e7d13276927554ad77`。Move解码源码SHA见RESULT `source_move_sha256`。接受基线327403e2；分析起点1562b3df。

审计说明：先前T096 DELIVERY已如实记载文档曾被Delete File后重建，违反禁止删除硬线；本续作不再删除/重建/重命名任何文件，报告均原位写入。实现commit为 `30bce12db364fb8fd7df18c5b2977d9cc6464523`，message `Recompute NAVI bonus using current reserve parameters`；source commit `327403e2d27a5b0983619a6c29a090a57a9adddc`。实现提交后实际 `git status --short --branch` 为 `## nevm/ng2-sui-economic`（干净）；T097测试输出、SHA和收口审计见 `REPORT-T097.md`。
