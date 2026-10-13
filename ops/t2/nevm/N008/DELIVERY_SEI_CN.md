# N008 SEI 链上界普查与归因交付报告

- **最终裁决 (Decision)**: `PRECISION_REQUIRED` (宽候选池框架) / `UPPER_BOUND_CLOSE` (严格闭环套利子集)
- **判定依据 (Criteria)**: 宽候选池 449 笔实测 Signer Pos 上界 527.6113 USD，折算 2110.5430 USD/day (≥ 100.0)；严格闭环 48 笔实测 0.1008 USD，折算 0.4031 USD/day (< 100.0)。
- **诚实披露 (Disclosure)**: 宽候选池上界严重被 DEX 聚合兑换单向流入膨胀，非套利已实现利润；纯闭环套利实际收益低于阈值。
- **观测窗口与标度**: Block 236591359..236638834 (47476 PSUs)，耗时 21599s (5.9997h)，标度系数 4.00018519。
- **未定价与缺失字段**: 未定价代币正向交易 80 笔 (金额按 0 计)，缺失字段交易 0 笔，原生 SEI 内部 Trace 为 UNKNOWN。
- **Git 状态 (gstatus)**: 分支 `nevm/n008-sei`，Commit `8c121070`，Working tree clean。
- **固定检测器 SHA256**: `419e1eaaffb97841e487eaee8aee7dd67a67e7737ddd4226b056b3e7161e9227` (未变)。
- **原始凭证与价格源 SHA256**: receipts: `b2876950b53f655f39e854e82d348499a5b5ea98e038905e61e101d8327c8994`；price source: `fbf5d1221ddc6a7f0218eee9c5e5fa2f9964dbf4f65970d037f8348623949efb`。
- **执行验证命令 (command)**: `python3 tools/onchain_research/nevm_sei_upper_n008.py --verify-samples`
- **三笔抽样核验 (3 rawSHA + signer + amount)**:
  1. Tx `0x2b939307...` (聚合换出 wSEI): SHA `ec529e18...`，Signer `0x8f12932a...`，金额 +151.6328 USD;
  2. Tx `0x9dcad829...` (聚合换出 USDC): SHA `41fbaaef...`，Signer `0x60502700...`，金额 +65.4670 USD;
  3. Tx `0xedb7c958...` (严格闭环套利): SHA `5795691a...`，Signer `0x7eb99570...`，金额 +0.0101 USD。
- **外部数据归档 (data)**: `externaldata/nevm/sei/n008_upper_20261009T195500Z/` (含 intdeltas/prices/psuledger/summary.json)。
- **Primary 交付物**: `N008/SEI-row.json` (已原子写入)。
