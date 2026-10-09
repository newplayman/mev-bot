[DONE] 结论：伪影（0.5% challenge 阈值转述错误；观测到的价格偏离真实）。
截至 Ethereum block 26154254（2026-10-09 10:28:23Z），独立同区块 Multicall3 读取三实例；10:24:35Z 前一快照一致。
相对偏离按源码公式 abs(primary−backup)/backup：9F983 1.542253%、D08d 1.542253%、ecE51 1.559578%；三者均 primary 高于 backup，切换备价会降低抵押品报价。
实际配置阈值分别 2%、2%、5%，所以当前 `isDeviant=false`；`isChallenged=false`、`isPrimary=true`、`challengeExpiresAt=0`，当前无可接受 challenge。
9F983 / D08d 备价/主价=0.9848117；ecE51=0.9845249；同区块记录了原始 1e36 oracle 值，偏离计算不依赖代币 decimals。
primary/backup 源地址：9F983 `0x8c9464d99512dcd6f80be72aac20dafd9ea2c831` / `0x0acdc416c592a592edf2e64b178aa8d4d47e05a8`；D08d `0x63fb75cc9c48ce6b5113fffccc4fafe368c5ee59` / `0x5aea8f818f9c8c1d73d3d805bfe0e6602d23d017`；ecE51 `0x6234e432c23ba23e115be0067805290984b0c186` / `0xc513894cef11173a6aed21722806cfb19cfdc435`。
四市场（Morpho快照 08:32:14Z，美元债务）：9F983 cbBTC/USDT，LLTV 86%，$18,095,121.70，ID `0x4fe72543c5c95cd6b5f3cb516cd235ba882e2e705fe3424db6f99dfe5811d0d3`。
9F983 cbBTC/USDC，LLTV 86%，$839,118.35，ID `0xbc99de6a88904cd0e69042ad6f266e63182801f030c636507c3caf590ffd84fe`。
D08d cbBTC/EURCV，LLTV 86%，$3,096,582.35，ID `0xb5f8d5554d85b782d7080314bba3544983755a75eb5c432f5eae1c47c6af4da4`。
ecE51 mHyperBTC/USDC，LLTV 77%，$2,486,715.32，ID `0x51c6fa2e3ab990af15e95a8c91e93482d7a87068c60133e1c7e8000f91ec7618`；总借款快照 $24,517,537.72。
Morpho positions 快照 08:43:18Z（T10，过滤 HF≤1.05、borrowShares≥1）：覆盖记录中只有第一市场一个候选，HF 1.038186、借款 $68,034.14。
按备价/主价折算后该仓位估算 HF=1.022418；其余三市场无该过滤范围记录；新增跨 HF<1 数量及债务均为 0，额外清算 gross=$0（snapshot估算，费用未知）。
此结论只覆盖保存的 T10 过滤快照；原始文件保存 2,508 行、查询最多分页至 3,000，未保留 `pageInfo.countTotal`；<1 borrow share、未覆盖页、当前仓位变化均 UNKNOWN。
9F983 与 D08d 是 45-byte EIP-1167 proxy，固定区块代码嵌入同一 implementation 0x9B4655239E91dc9E1f7599bB88FBA41B4542de5B；该 implementation 的 verified 源码与 spotcheck 源码逐字一致。
ecE51 proxy 指向不同 implementation 0xcC319eF091BC520cf6835565826212024B2D25EC（代码哈希已留档），未独立验证源码；视图返回 challenge/healing duration=10800/28800秒，但权限、押金及这些值如何用于实际切换仍 UNKNOWN，不能套用前两实例源码结论。
已验证源码中 `challenge()`/`acceptChallenge()` 无角色限制、非 payable、无押金条件；调用者自行承担原生币 gas；挑战需偏离严格大于阈值。
两实例 challenge lock 各 7,200 秒，healing lock 各 28,800 秒；到期不会自动切换，`acceptChallenge()` 仍要求偏离存在并需有人调用。
源码层面可由调用合约在同一交易先 `acceptChallenge()` 再调用 Morpho `liquidate()`；仅为原子路径可行性分析，未执行或构造发送代码。
Blockscout 地址日志 API 返回三实例各一个 `Initialized` 且 `next_page_params=null`，没有可见 Started/Revoked/Accepted/Healing 事件；私有准备意图不可观测，UNKNOWN。
稀疏历史同区块读数：约 1 周前偏离 0.6415–0.6712%，1 天前回落至 0.1322–0.1334%，1 小时前及当前分别为 1.4455–1.5865% / 1.5423–1.5596%；只能确认采样点，无法证明连续性或精确起点。
证据、完整原始 RPC/Blockscout 响应及 SHA256 清单：外置盘 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g006/gen_g006_manifest.json`。
