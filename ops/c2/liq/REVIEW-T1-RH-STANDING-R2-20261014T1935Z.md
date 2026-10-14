# 一级终审：RH 常设信封 R2（2026-10-14T19:35Z）

对象：`ops/c2/liq/RH-LIVE-STANDING-USER-AUTH-DRAFT-R2-20261014.md`，文件 SHA-256 `5358cf6c87faa28f7efbd95b9a94798e3a2f609b34583438cbabed2ac53e933b`。
结论：**ACCEPT**，作为用户明早本人在 t2-liq 贴出的版本（用户已睡，不叫醒）。本审不生效、不授权任何签发；生效只凭用户本人贴出。

一级独立核实（只读）：
- 引用 A `root-r2-audit-20261014T1853Z.json` SHA a2bdf778…ac0f ✔；引用 B `root-mutex-ast-and-lock-20261014T1925Z.json` SHA 021fda29…7495 ✔。
- 家庭 RH 节点：PM 0x8366…0951 代码 24009B sha 6eb21c69…（与 A 一致）；Morpho 0x9D53…1010 代码 15582B；WETH 0x0bd7…ad73 代码 2202B、symbol=WETH。
- 合约源 `ArbExecutorV3.sol` SHA 1244a476… ✔；MORPHO_BLUE 常量=信封地址；executeArbN/Guarded 均 onlyOwner+whenNotPaused+nonReentrant；BAD_LEG_COUNT(n∈[2,4])；链上 `afterBal >= beforeBal + minProfit`。
- wei 额度自洽：CREATE 上界 2.798e14 ≤ 3e14；余额 1.868e15 − CREATE 最坏 − 底线 4e14 ≈ 1.19e15 可用；早退 3e13 对早退调用宽裕。R1 四条必改均已落实。

给用户摘要时须写明（非阻断）：
1. 利润留在合约余额里（_execute 只校验合约余额增量），提到 EOA 需调用 withdraw，本信封"不授权提款"→ 提取利润需用户另批。原文"利润归还EOA"措辞与合约实际不完全一致，以合约为准。
2. 借款币仅 WETH，其他借款币需另批。
3. 锁获取失败即停：若贴出当轮 C006 恰持锁，部署会停，需再贴（概率低：c109 预测为空）。

夜间 c2-liq 待办（不需用户）：
- 早退冒烟三验在部署前预做：用预测 CREATE 地址（EOA+当前 nonce）+ stateOverride 注入冻结 runtime，在实际发送机做到签名前一步的只读 dry-run；非作者复核 ACCEPT；交一级终审。目标：用户贴出同一轮内部署后可直接冒烟。
- 正式套利 sender：P0 影子端到端 → would-send 样本 → sender 四验。三级一律 agy flash-medium 优先。
