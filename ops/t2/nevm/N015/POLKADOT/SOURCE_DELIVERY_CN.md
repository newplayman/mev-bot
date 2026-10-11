# N015-POLKADOT 普查审计交付说明

## 1. 执行范围与环境
- 工作树：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-polkadot`
- 分支：`nevm/n015-polkadot`
- 缓存目录：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/POLKADOT/20261010T235114Z`（磁盘占用 31MB，符合 `<=2GB` 限制）
- 无子代理派发、无脱管后台、无私钥/账户注册/广播交易。

## 2. 真实端点探测与数据可得性
- 探测 6 个公共节点：
  - `https://statemint.api.onfinality.io/public`（200 OK，延迟 1.121s）
  - `https://polkadot-asset-hub-rpc.polkadot.io`（200 OK，延迟 2.298s）
  - `https://rpc-asset-hub-polkadot.luckyfriday.io`（200 OK，延迟 2.292s）
  - 另外 3 个端点（dwellir, ibp, dotters）因 TLS/SSL 握手超时失败。
- Subscan API 测试：`https://assethub-polkadot.api.subscan.io` 返回 403（严格要求 API Key，禁止免鉴权）。
- 历史区块事件可得性：公共 RPC 节点成功返回完整 V14 Metadata（1,278,574 字节，SHA `0ce6b8206f5867a3087c29f05d03779fe0e7c78af213f6f602b7962503a3181b`）及区块头与交易 hex；但对历史 `System.Events` 存储键返回 `None`（节点状态裁剪），因此单笔成功/失败事件及实际 payer fee 标记为 UNKNOWN。

## 3. 冻结窗口与普查指标
- 冻结 1 小时等效窗口：区块 21677761 至 21678060（共 300 块，100% 普查覆盖）。
- 总 extrinsics：612 笔（其中 600 笔为 ParachainSystem 与 Timestamp inherent，12 笔为用户签名交易）。
- 独立用户 Signer：8 个。
- 用户交易分布：
  - Balances 转账：6 笔
  - NominationPools 质押：3 笔
  - Staking 提名：1 笔
  - Utility 批处理：1 笔
  - System 备注：1 笔
  - AssetConversion DEX swap：0 笔
- 证实严格闭环原子套利：0 笔（Strict Cycle = 0）。
- 套利覆盖比：分母为 0，数学标记 `DEGENERATE`。

## 4. 证据样本核验
- 样本 1：区块 21677774 索引 2，哈希 `0xc2e15bbcb240bd8cb948b168276143e1c4cb8fab1fab2a6a5f4f5a55d867260d`，SHA256 `ac314549de585de6d0f2ef82cc4cbf5f3d445cc142c17df714aebf752b674871`，为 Balances 转账（非 DEX）。
- 样本 2：区块 2167845 索引 2，哈希 `0x0b21dd5b6000e8a9c1a27bf62d5363dbc464262ffe869c196c17447f944f9dd3`，SHA256 `8483d711c8f42c5b30fbdb571811c058dbce67605fa14df6b7ef70808cd3d6ec`，为 NominationPools 质押（非 DEX）。
- 样本 3：区块 21677972 索引 2，哈希 `0xbdad0b54aed9a1d7c4acf4c4fc741120e65335711620fd024cee45f986f0dabd`，SHA256 `4f55364fc0c4f56a5ae339741edf9ba45be381f8e620c2facf9a02dca25ff3d6`，为 Utility 批处理提名（非 DEX）。

## 5. 测试与运行命令输出
- 收集命令：`python3 tools/onchain_research/n015_polkadot_collector.py`
  - 成功写入 `window_blocks.json`（SHA `6413bde598674ea21b4da64476f4b9a4663d37052c16d82dadf720a4d1b1b16e`）与 `http_requests_ledger.json`（34 条 HTTP 记录）。
- 测试命令：`python3 -m unittest tools.onchain_research.test_n015_polkadot_strict_gate -v`
  - 实际输出：`Ran 8 tests in 0.038s ... OK`。

## 6. 研究建议
- 低成本待命（建议交一级裁决）。保留免鉴权低频观察，不因 100USD/day 阈值强行关闭。
