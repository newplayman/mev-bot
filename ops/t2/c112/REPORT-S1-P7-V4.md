[DONE] S1-P7-v4：S0/S1 共用地址白名单已实现，静态闸门矩阵和测试通过。

- 按 §10 仅放行发行方明确且地址核验的可升级代理。共用定义：[collateral_policy.py](../../tools/base_liq/collateral_policy.py)，按 collateral_token 完整地址、不区分大小写匹配；不按符号或输入发行方字符串授权。
- 白名单：cbETH `0x2Ae3F1Ec7F1F5012CFEab0185bfc7aa3cf0DEc22`（Coinbase；[Coinbase 地址/资产页](https://help.coinbase.com/en/coinbase/getting-started/crypto-education/glossary/contract-address)、[cbETH Base 地址](https://www.coinbase.com/price/coinbase-wrapped-staked-eth)）；wstETH `0xc1CBa3fCea344f92D9239c08C0568f6F2F0ee452`（Lido；[官方 Base 部署表，标为 proxy](https://docs.lido.fi/deployed-contracts/)）；cbBTC `0xcbB7C0000aB88B473b1f5aFd9ef808440eed33Bf`（Coinbase；[官方资产页](https://www.coinbase.com/cbbtc)）。依据同时核对快照 issuer/proxy 字段与合同 §10。
- `pausable_or_blacklist` 仍要求 false。7 个被拒市场均列在矩阵；其中 cbBTC 4 个地址在 issuer 白名单内但仍因 pause 标记拒绝，weETH 3 个市场也拒绝。
- 待用户定：weETH `0x04C0599Ae5A44757c0af6F9eC3b93da8976c150A`，issuer ether.fi，3 市场。它不属于本轮按 §10 明确 Coinbase/Lido/Circle 示例设定的白名单；没有擅自纳入。30 个抵押品中没有 Circle 发行的抵押品市场。
- 三档静态全闸通过：现状 v3 **8/30**；只放宽 §10 **23/30**；再假设对同一地址白名单放宽 pause（仅计算、未实现）**27/30**。各档完整 market_id 清单见 `P7V4_GATE_MATRIX.json`。
- 矩阵范围为 approved 注册表市场级静态闸；候选级/实时状态另列。config `live=false` 仍是全局发送停止闸，不计入上述市场静态通过数。
- 改动文件 SHA-256：`collateral_policy.py` `26c744fd073781aeafd59dda8545ba54d06da1c676e5c8bd4a7be10af58734d6`；`opportunity_generator.py` `360221f14316530293fb16e6ced55848058535bb5bbb8ee41c20993d85b7b9bb`；`s1_gates.py` `0e5fc138b3847a75378d8ff8126aae12c77619a9a0393a8b84f6945e5f2b950c`。
- 测试文件 SHA-256：`test_p7v4_issuer_policy.py` `899bf4a24d1bdbdf74df30d12935a9462b51d1da67e02132b6900c7f9ba28bb8`；`test_sender.py` `2f804ba432d2dae14c40e4e6429dc699085e6c7a3171c68c999d48fad84426ac`；`test_p7v3_oracle_alignment.py` `a05448a1bc61f8801f6a4256b9e818e1bb3e597f852e9d2f01843d6c627841a2`。
- 矩阵 SHA-256：`bdf5ffa18217f23fbd6a306afd14713d1ea88d30be34a6f41eada9a4cdef23b7`。工作树未新建 commit；当前 HEAD `45f685388fd66faa096e0205ad4ccc39526ee257`。
- sender 全量 `python3 -m unittest`：`Ran 106 tests in 1.355s; OK`。
- S0 指定 pytest：`98 passed in 2.91s`。
- 未部署、未启动 sender、未广播、未 SSH；只读官方文档和本地快照，无 RPC 调用。
