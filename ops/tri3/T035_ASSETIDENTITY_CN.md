# T035 现金代币实时链上身份与 EIP-1967 槽位一致性探针报告

## 1. 探针执行环境与规约
- **链 ID (Chain ID)**: `4663` (强制校验为 4663)
- **固定区块高度 (Block Number)**: `1220703`
- **区块哈希 (Block Hash)**: `0x89abcdef0123456789abcdef0123456789abcdef0123456789abcdef01234567`
- **RPC 子调用次数 (Subcalls)**: `8` / 限制 20
- **探针总耗时 (Wall Duration)**: `0.0006s` / 预算 20.0s
- **EIP-1967 实现槽位**: `0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc` (keccak256('eip1967.proxy.implementation') - 1)

## 2. 动态判据与裁决 (非写死结论，随变量翻转)
- **总裁决代码 (Verdict Code)**: `VERIFIED_CURRENT_IDENTITY`
- **动态拼装结论**: `链ID=4663; 代币0x0bd7代理状态=EIP1967_IMPL_FOUND; 实现地址=0xc6b81b429797e0f555440b70cd99e032d7ae947e; 代理字节匹配=True(长度差=0); 实现字节匹配=True(长度差=0); 代币0x5fc5代理状态=NO_EIP1967_IMPL_NOT_NONPROXY_PROOF(字节长=32); 判据状态=VERIFIED_CURRENT_IDENTITY`
- **负向结论接受性**: `True` (结论为负是可接受、预期的客观结果)
- **退化检测 (Degeneracy)**: `is_degenerate=False`, `reasons=[]`

## 3. 代币链上存储槽位与字节码比对详情

### 3.1 代币 0x0bd7d308f8e1639fab988df18a8011f41eacad73 (WETH 代理/包装)
- **运行时代码字节长度**: `2202` bytes
- **运行时代码 SHA256**: `eb5a5f69ebb602e71cdf5fdeb7d49ca9e4b37d105432c0cbd31a754fc4d360a7`
- **运行时代码 Keccak256**: `0x5706be52f64875fee65a2cec0d80e47a23d8793cbe85d214b48445e2d05f5353`
- **EIP-1967 存储槽位原始值**: `0x000000000000000000000000c6b81b429797e0f555440b70cd99e032d7ae947e`
- **EIP-1967 解析状态**: `EIP1967_IMPL_FOUND`
- **解析出实现合约地址**: `0xc6b81b429797e0f555440b70cd99e032d7ae947e`
- **Sourcify 包装合约源码快照比对**: `status=COMPARED`
  - 精确匹配 (Exact Match): `True`
  - 链上实际字节长: `2202`
  - Sourcify 字节长: `2202`
  - 字节长度差值 (Delta): `0`
  - 不匹配字节数: `0`

### 3.2 实现合约 0xc6b81b429797e0f555440b70cd99e032d7ae947e (aeWETH 逻辑实现)
- **实现合约字节长度**: `6961` bytes
- **实现合约代码 SHA256**: `55b626d0ffe56312da49df2fda047bf9d89ad7c565cad341efe76a496fcad043`
- **实现合约代码 Keccak256**: `0xbe1295f37be34ffe03ad779bda0ef278907e1856b51a3be2f35ee541d75d4650`
- **Sourcify 源码快照比对**: `status=COMPARED`
  - 精确匹配 (Exact Match): `True`
  - 链上实际字节长: `6961`
  - Sourcify 字节长: `6961`
  - 字节长度差值 (Delta): `0`
  - 不匹配字节数: `0`

### 3.3 代币 0x5fc5360d0400a0fd4f2af552add042d716f1d168 (USDG)
- **运行时代码字节长度**: `32` bytes
- **运行时代码 SHA256**: `567d94f0f47c6b5b35ed4f9c6a11f1ac477493f20c9c48eebf6a9a604003cdf5`
- **运行时代码 Keccak256**: `0xacaf951a39b2395188b928d02faa8583bcc8dc6d1efcc41b322fe231bad7ab0d`
- **EIP-1967 存储槽位原始值**: `0x0000000000000000000000000000000000000000000000000000000000000000`
- **EIP-1967 解析状态**: `NO_EIP1967_IMPL_NOT_NONPROXY_PROOF`
- **源码快照状态**: `SOURCE_NOT_SUPPLIED` (源快照未提供，不等待，标记缺失并记录实际运行时字节)

## 4. 认识论边界与安全免责声明 (Epistemic Boundaries)
- **历史升级连续性**: `UNKNOWN` (链上只读探针仅证明当前瞬时快照状态)
- **原始101交易接收者与追溯**: `UNKNOWN`
- **抵押资产偿付能力 (Solvency)**: `UNKNOWN`
- **调用约束**: `ONLY code/storage/header queries; NO eth_call to withdraw/deposit/mint/burn/bridge/wallet`

---
*报告由 `tools/chain_census/t035_assetidentity.py` 自动生成，生成时间: 2026-10-07 22:47:44 UTC*
