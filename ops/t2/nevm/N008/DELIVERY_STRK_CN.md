# N-008 STRK 宽口径已定价正向净变动上界交付

- **提交 SHA**：`bf9026c1` (分支 `nevm/n008-strk`, git status: clean)
- **数据路径**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk/n008_upper_20261009T195841Z`
- **区块窗口**：2026-10-08T16:55:02Z..2026-10-09T16:55:02Z（600/47011块，π=0.01276297）
- **统计金额**：样本观测正变动 **105,831.64 USD**；折算日扩展 **8,292,085.73 USD/天**
- **资产分布**：USDC(原生) 50,725.66 USD，STRK 43,110.16 USD，ETH 11,808.33 USD，WBTC 165.30 USD，USDT 16.57 USD，USDC(桥接) 5.63 USD
- **交易分类**：总检验 2,828 笔，成功 2,168 笔，失败 571 笔，正变动 642 笔，未定价 67 笔，缺失 93 笔，zero PSUs 307
- **裁决判定**：**PRECISION_REQUIRED**（expanded_usd_per_day 8,292,085.73 USD/天 >= 100.00 USD/天，差值 +8,291,985.73 USD/天）
- **退化自检**：`is_degenerate: false`（样本充足，分母非零，无退化）
- **膨胀诚实**：未扣除负腿支出（单向买入本金）、未扣除失败手续费、未限定闭环及DEX数，严重高估，非已实现套利净利
- **验证命令**：
```bash
python3 "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk/n008_upper_20261009T195841Z/verify_samples.py"
```
- **3笔抽样实测**：
  - 1) 0x4250f54b64bc71d6...: block 16118872; signer 0x65c41a6e...; fee 0x178def5c680de80 FRI; 3357.91 USD (USDC); SHA 58e55bef... [PASS]
  - 2) 0xbaf90e7c2e087df9...: block 16119161; signer 0x3d79b365...; fee 0x19230f6e832c840 FRI; 2540.08 USD (USDC); SHA 35435559... [PASS]
  - 3) 0x4d17c93aeb75c68b...: block 16126851; signer 0x3d79b365...; fee 0x1b0cce8b5c4fa00 FRI; 2275.74 USD (USDC); SHA 03a898ba... [PASS]
- **结论**：三笔独立复核通过（diff 0.00 USD）；指标超闸门阈值，不予判关，进入下一阶段精确会计。
