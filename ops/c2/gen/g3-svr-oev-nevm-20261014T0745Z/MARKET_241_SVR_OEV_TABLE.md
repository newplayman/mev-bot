# Base 241 监控市场 SVR/OEV 全量逐市场对照表

| 序号 | 市场 ID | 借款币 | 抵押品 | 31候选 | 预言机地址 | 适配器类型 | Feed数 | 聚合器/实现 | SVR/OEV状态 | UNKNOWN理由摘要 |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `0x0068a564...b271b0` | USDC | USDS | NO | `0xcf1ec30e...FE1566` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 2 | `0x0103cbcd...3fabb6` | EURC | rETH | YES (P1_31) | `0x4ec7eD23...3a903e` | morpho_chainlink_v2 | 3 | `0x69afba65e4c16f...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=3个均为Ch... |
| 3 | `0x018ac6ef...aa38f7` | USDC | WELL | NO | `0x71FBaD6c...11c852` | UNKNOWN | 2 | `0x68be4c50235205...` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 4 | `0x026ecee9...4e54c5` | USDC | ezETH | NO | `0xC9E90D1a...F967B3` | morpho_chainlink_v2_nonchainlink_feed | 2 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(pyth); 适配... |
| 5 | `0x04f7605a...21d99f` | USDC | PT-USR-24APR2025 | NO | `0x577CA568...949f4b` | morpho_chainlink_v2_nonchainlink_feed | 3 | `0x68be4c50235205...` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(pyth,chai... |
| 6 | `0x07b29b89...6d2268` | USDC | USDS | NO | `0xbD8f9aA7...47d4F3` | morpho_chainlink_v2_nonchainlink_feed | 1 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(fixed_rat... |
| 7 | `0x090bb600...7be5a9` | WETH | BondETH | NO | `0xEBe83F31...20Fd6d` | UNKNOWN | 3 | `0x68be4c50235205...` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 8 | `0x09276541...52e1a5` | USDC | JitoSOL | NO | `0x78F772F5...f9BE1C` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 9 | `0x09327917...b68d4e` | USDC | GRO | NO | `0xff5D3246...72Ab20` | UNKNOWN | 1 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 10 | `0x0a2b68fc...c34606` | USDC | yoUSD | NO | `0x77f59C5C...E36222` | morpho_chainlink_v2 | 0 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=0个均为Ch... |
| 11 | `0x0b2df036...fdf9e3` | USDC | YFI | NO | `0x61c51303...083198` | morpho_chainlink_v2 | 2 | `0x9e086506f7e6c8...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 12 | `0x0ca10126...49bf0d` | USDC | cbETH | YES (P1_31) | `0x97FF9CbD...D18295` | morpho_chainlink_v2 | 1 | `0x71e021bc2e8a70...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 13 | `0x0cc78b1f...6e62a5` | USDC | GOOGLc | NO | `0x24DC1105...d9Cf99` | morpho_chainlink_v2 | 1 | `0x6bf33b7855eb80...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 14 | `0x0ccbb127...7f3e41` | USDC | HERMES | NO | `0x3e7e2cA2...99Ad8a` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 15 | `0x0fd6fd91...7dca3a` | USDC | USDe | NO | `0xc6B5C3cE...57b0C1` | morpho_chainlink_v2_nonchainlink_feed | 1 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(fixed_rat... |
| 16 | `0x100a6574...ee535e` | USDC | WETH | YES (P1_31) | `0xFEa2D58c...93aFE4` | morpho_chainlink_v2 | 2 | `0x05c84a58fe0422...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 17 | `0x104ff0b7...b659a9` | USDC | wUSD+ | NO | `0x510A4C82...03b3E8` | morpho_chainlink_v2_nonchainlink_feed | 2 | `0x68be4c50235205...` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(redstone,... |
| 18 | `0x124d76e1...fd57d6` | USDC | FUSD | NO | `0x304e80A1...2CE797` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 19 | `0x13c42741...5a55ae` | USDC | wstETH | YES (P1_31) | `0xD7A1abA1...e9289A` | morpho_chainlink_v2 | 3 | `0x1b70e0ee4041fa...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=3个均为Ch... |
| 20 | `0x14261885...3c7f69` | USDC | REIT | NO | `0x392999e5...b00f26` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 21 | `0x144bf18d...929b45` | WETH | wsuperOETHb | NO | `0x28C964c9...c7CF93` | morpho_chainlink_v2 | 0 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=0个均为Ch... |
| 22 | `0x1478d70d...bd5008` | USDC | RLP | NO | `0x3B55c5FC...F26730` | morpho_chainlink_v2_nonchainlink_feed | 2 | `0x68be4c50235205...` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(pyth,chai... |
| 23 | `0x14e52bfc...d3920f` | USDC | HERMES | NO | `0x0cb75bc5...3c6780` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 24 | `0x1502318b...6a4705` | USDC | MDLP | NO | `0xa9253b68...9727F6` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 25 | `0x163c465c...250aa4` | USDC | CBHP | NO | `0x10BcbE35...b2a77a` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 26 | `0x16b62167...d44ae3` | USDC | mTBILL | NO | `0x3D536487...9b03dd` | UNKNOWN | 2 | `0x68be4c50235205...` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 27 | `0x171d5a09...fb4f06` | USDC | HERMES | NO | `0x535BeD79...14daa2` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 28 | `0x175435b6...5fe727` | USDC | HP | NO | `0x82192688...603beB` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 29 | `0x17cbb67e...bc5afe` | WETH | AERO | NO | `0xc7eb5925...b35429` | UNKNOWN | 2 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 30 | `0x18316ce4...5d2f81` | USDC | reUSD | NO | `0x04C10C80...3C9bc0` | morpho_chainlink_v2_nonchainlink_feed | 1 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(custom_ad... |
| 31 | `0x19f2c88d...ada1d0` | USDC | PT-sjEUR(jEURx)-2026/10/13 | NO | `0x5a5bA7F1...EFBF74` | morpho_chainlink_v2_nonchainlink_feed | 3 | `0x46ba9365c7ce12...` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(chainlink... |
| 32 | `0x1a3e69d0...979137` | USDC | yoUSD | NO | `0x77f59C5C...E36222` | morpho_chainlink_v2 | 0 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=0个均为Ch... |
| 33 | `0x1c1c0818...c601bb` | USDC | VNXAU | NO | `0x714D6Ddd...80DaEA` | morpho_chainlink_v2_nonchainlink_feed | 3 | `0x3591ffd547db65...` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(chainlink... |
| 34 | `0x1c21c59d...0a2fad` | USDC | cbETH | YES (P1_31) | `0xb40d93F4...5cCD96` | morpho_chainlink_v2 | 3 | `0x53fdcab0650570...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=3个均为Ch... |
| 35 | `0x1daadd2c...3b9f55` | USDC | HERMES | NO | `0xa4CB3d8E...6372dD` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 36 | `0x1dcd83ec...aeb87f` | USDC | kk | NO | `0xF4b17C79...A39A47` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 37 | `0x20cd987b...ce3c05` | cbBTC | PT-LBTC-scaled18-25SEP2025 | NO | `0x6d83e8C5...12727F` | UNKNOWN | 1 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 38 | `0x214c2bf3...32d561` | WETH | wrsETH | NO | `0x55E6DE62...a78D0e` | morpho_chainlink_v2 | 1 | `0x925861a08cc74d...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 39 | `0x2319fa11...94c6ac` | USDC | sUSDe | NO | `0xeFE4A8e5...a51967` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 40 | `0x23c2ad09...d7ef9d` | WETH | VIRTUAL | NO | `0x9C412b7C...CB4ef1` | UNKNOWN | 2 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 41 | `0x2990655b...e8ef18` | USDC | cbBTC | YES (P1_31) | `0x663BECd1...9639B9` | morpho_chainlink_v2 | 1 | `0xe5ec87a39445b8...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 42 | `0x29ae7ac0...752d0b` | USDC | mGLO | NO | `0x182e072F...c6A109` | morpho_chainlink_v2_nonchainlink_feed | 1 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(custom_ad... |
| 43 | `0x29d6ab40...64d186` | USDC | SAFEMOON | NO | `0x8f6B1bDB...114756` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 44 | `0x2a366fd2...47e0fb` | USDC | USR | NO | `0xD28F3a92...A286d1` | morpho_chainlink_v2_nonchainlink_feed | 2 | `0x68be4c50235205...` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(pyth,chai... |
| 45 | `0x2c10e050...2a1a0c` | USDC | PT-cUSDO-1752537609 | NO | `0x478964dd...a32652` | UNKNOWN | 2 | `0x68be4c50235205...` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 46 | `0x2c533b38...e70333` | USDC | USDS | NO | `0x91059fbA...7c4272` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 47 | `0x2ce8b299...7650a2` | USDC | cbBTC | NO | `0x4846d437...09f615` | UNKNOWN | 2 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 48 | `0x2d3c4e84...96b6a1` | USDC | TELP | NO | `0xf6a8d7c4...68B60B` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 49 | `0x2e254839...c6b75d` | USDC | uniBTC | NO | `0x9932FAbE...fBE3a3` | morpho_chainlink_v2_nonchainlink_feed | 3 | `0xe5ec87a39445b8...` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(chainlink... |
| 50 | `0x2e26ecfe...75af62` | USDC | sUSN | NO | `0x29cde719...91a6cB` | morpho_chainlink_v2_nonchainlink_feed | 2 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(stork); 适... |
| 51 | `0x30767836...79a8d7` | cbBTC | LBTC | NO | `0x9Ae0E86e...BAD0EA` | morpho_chainlink_v2_nonchainlink_feed | 1 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(redstone)... |
| 52 | `0x31d65cad...7d345a` | USDC | efixDI | NO | `0xF4e20ff5...D85aA9` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 53 | `0x32ab6553...a371db` | USDC | SKI | NO | `0x87487892...8c4DD2` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 54 | `0x34f676bd...b60913` | USDC | wbCOIN | NO | `0x0a7084cc...267cc5` | UNKNOWN | 1 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 55 | `0x3897f782...be11ac` | USDC | PERP | NO | `0xab3a4EA9...75De7d` | morpho_chainlink_v2_nonchainlink_feed | 2 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(pyth); 适配... |
| 56 | `0x3a4048c6...c801ba` | WETH | wstETH | YES (P1_31) | `0x4A11590e...77Ca65` | morpho_chainlink_v2 | 1 | `0x1e536d8f053fea...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 57 | `0x3ae22844...2f6cea` | USDC | MAMO | NO | `0x18d1325e...c42D5C` | UNKNOWN | 2 | `0x68be4c50235205...` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 58 | `0x3b3769cf...7eabb5` | WETH | USDC | NO | `0xD09048c8...FC4858` | morpho_chainlink_v2 | 2 | `0x68be4c50235205...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 59 | `0x3b450af5...5367af` | WETH | cbXRP | NO | `0x783019f1...6637Db` | UNKNOWN | 2 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 60 | `0x3b82e29f...c4bc10` | USDC | cbZEC | NO | `0x3a7A65bC...58ecf7` | morpho_chainlink_v2 | 2 | `0xb00e68fb3754ee...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 61 | `0x3bd6ad3c...59c342` | USDC | HERMES | NO | `0x61092DEB...C035b4` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 62 | `0x3c41bb7b...1e4a1c` | USDC | bwUSDC | NO | `0x4B129DB6...cE92F9` | morpho_chainlink_v2 | 0 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=0个均为Ch... |
| 63 | `0x3fa37d9c...ada1d3` | WETH | weETH | NO | `0xfb3ba172...B65355` | morpho_chainlink_v2_nonchainlink_feed | 2 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(pyth); 适配... |
| 64 | `0x40ac09f3...a2b794` | USDC | RSS | NO | `0x284EC3A9...627D2e` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 65 | `0x41ecf0f1...a9dcd6` | USDC | deJAAA | NO | `0xB55619b5...d043D5` | UNKNOWN | 1 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 66 | `0x4217fed6...e2aba6` | USDC | savUSD | NO | `0xFfa96076...cfe4A4` | morpho_chainlink_v2 | 2 | `0x9bae03dead97d3...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 67 | `0x4440abd9...206604` | USDC | deSPXA | NO | `0x98c27f1C...e85b6d` | UNKNOWN | 1 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 68 | `0x44b343b5...f37ca5` | USDC | METAc | NO | `0x4752B27d...020dC7` | morpho_chainlink_v2 | 1 | `0xa7155928bee400...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 69 | `0x45f3b568...3611f8` | USDC | mBASIS | NO | `0xc8b785c7...0d3bc9` | UNKNOWN | 2 | `0x68be4c50235205...` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 70 | `0x482b7937...4fed1a` | USDC | HERMES | NO | `0x8071DC65...5Cc83e` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 71 | `0x491ceb59...12c39b` | USDC | HERMES | NO | `0x2C848005...52c17A` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 72 | `0x4944a116...20c48e` | cbBTC | LBTC | NO | `0xDddc41f6...e1bEe2` | morpho_chainlink_v2_nonchainlink_feed | 1 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(composite... |
| 73 | `0x4aa5debe...de2bde` | USDC | SOL | NO | `0x73d3cA15...E8c30E` | morpho_chainlink_v2 | 1 | `0x43151d66d653ad...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 74 | `0x4af3d306...06dfad` | USDC | msAAPL | NO | `0xc300405C...6b73b2` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 75 | `0x4b18b684...0b2841` | USDC | HERMES | NO | `0xD4f1D3E6...A6Ae0d` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 76 | `0x4b35fee2...5b3431` | USDC | WELL | NO | `0x245951c8...133F0b` | morpho_chainlink_v2 | 2 | `0x82a8739c5c19da...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 77 | `0x4dda3d40...5794f3` | WETH | LsETH | NO | `0xeC6FEc10...C84788` | morpho_chainlink_v2 | 1 | `0x07093eb55b7321...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 78 | `0x4e5b4db5...5828b1` | USDC | CADC | NO | `0x50637Ec5...5F4c85` | morpho_chainlink_v2 | 2 | `0x9d779986f86181...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 79 | `0x4f06ffe8...3b7ab4` | WETH | cbLTC | NO | `0x1d53A3D5...f1691D` | UNKNOWN | 2 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 80 | `0x4f9329a8...2a7318` | USDC | MSFTc | NO | `0x5a4CEB32...8E38be` | morpho_chainlink_v2 | 1 | `0xd72b34be6c2180...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 81 | `0x5189c48e...053fde` | USDC | steakSUSDS | NO | `0xFC79cd46...0A4593` | UNKNOWN | 2 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 82 | `0x52a2a376...5a079f` | USDC | LBTC | NO | `0x6E877Ff8...388e4F` | morpho_chainlink_v2_nonchainlink_feed | 2 | `0xe5ec87a39445b8...` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(redstone,... |
| 83 | `0x52f04b08...3648a5` | USDC | syrupUSDC | NO | `0x8e558111...0da50C` | morpho_chainlink_v2 | 1 | `0xc6c99357d01814...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 84 | `0x5301093a...b9328e` | USDC | sjEUR | NO | `0xE60ca21a...507Bd4` | morpho_chainlink_v2 | 2 | `0x46ba9365c7ce12...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 85 | `0x54cf9be5...0b7354` | USDC | USDe | NO | `0xF4b17C79...A39A47` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 86 | `0x58bf7ed3...42e20e` | USDC | USDz | NO | `0xF9022589...25c654` | UNKNOWN | 1 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 87 | `0x5a242508...3916ec` | USDC | wstUSR | NO | `0x31fB7631...69604A` | morpho_chainlink_v2_nonchainlink_feed | 3 | `0x5d37a28c16feba...` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(pyth,chai... |
| 88 | `0x5a6010a7...46951e` | USDC | stBRZ | NO | `0xa549916e...BdFCB7` | morpho_chainlink_v2 | 2 | `0x70f3a88dfd546d...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 89 | `0x5b347b3d...3e79d7` | USDC | sAMM-USDC/cUSDO | NO | `0x4e0175f6...8ff6f9` | UNKNOWN | 1 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 90 | `0x5c01254d...cf93fe` | USDC | PT-apxUSD-18JUN2026 | NO | `0x15d6Cf4a...DF9D1F` | UNKNOWN | 3 | `0x68be4c50235205...` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 91 | `0x5d46483a...a68366` | USDC | eUSD | NO | `0x44bc82a9...5CC750` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 92 | `0x5d965642...efdef2` | USDC | uSUI | NO | `0x6e49a6E8...08f114` | morpho_chainlink_v2_nonchainlink_feed | 2 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(pyth); 适配... |
| 93 | `0x5dffffc7...84a94c` | WETH | cbBTC | YES (P1_31) | `0x10b95702...1D320E` | morpho_chainlink_v2 | 2 | `0xe5ec87a39445b8...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 94 | `0x5f42e9a4...045cb7` | USDC | wsrUSD | NO | `0x1A2681ba...e63b3F` | UNKNOWN | 1 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 95 | `0x64fc8c1b...fb51d9` | USDC | HERMES | NO | `0x4d3FA441...48eaB9` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 96 | `0x65e7fc98...cc28e8` | USDC | MDLP | NO | `0x854cAD40...30F81B` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 97 | `0x6600aae6...cdca91` | WETH | cbETH | YES (P1_31) | `0xB03855Ad...21d9E6` | morpho_chainlink_v2 | 1 | `0x4c78dea223b013...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 98 | `0x663d1c57...caa5d5` | USDC | smcbBTC | NO | `0x17e5A6D1...a982c4` | morpho_chainlink_v2 | 1 | `0xe5ec87a39445b8...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 99 | `0x669b68ae...43ae81` | USDC | PT-USR-25SEP2025 | NO | `0x6AdeD60f...8D9085` | morpho_chainlink_v2_nonchainlink_feed | 3 | `0x68be4c50235205...` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(pyth,chai... |
| 100 | `0x67a66cba...1eb538` | USDC | superOETHb | NO | `0xFEa2D58c...93aFE4` | morpho_chainlink_v2 | 2 | `0x05c84a58fe0422...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 101 | `0x67ebd84b...5f049e` | EURC | cbBTC | YES (P1_31) | `0xA857411C...67d799` | morpho_chainlink_v2 | 2 | `0xe5ec87a39445b8...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 102 | `0x68c9aa4a...a20793` | cbBTC | wstETH | YES (P1_31) | `0x885dA8F1...935aa5` | morpho_chainlink_v2 | 3 | `0x1b70e0ee4041fa...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=3个均为Ch... |
| 103 | `0x69a25d6c...82c773` | USDC | HERMES | NO | `0x9A31B26b...Cc3067` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 104 | `0x6a2d168c...a5dd3a` | USDC | HERMES | NO | `0x9F4D61c4...7b9da1` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 105 | `0x6a331b22...951eb7` | USDC | weETH | YES (P1_31) | `0xaacbD2Bb...d0FAB0` | morpho_chainlink_v2 | 3 | `0x764a8f2fced356...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=3个均为Ch... |
| 106 | `0x6aa81f51...a23cc0` | WETH | wstETH | YES (P1_31) | `0xaE10cbdA...4fa7A4` | morpho_chainlink_v2 | 1 | `0x54f6b1e6642c88...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 107 | `0x6b526941...dcf225` | USDC | KTA | NO | `0x550eFC70...2D1384` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 108 | `0x6e0c9ca7...70cd09` | USDC | LAUR | NO | `0x1D1EAc10...6899Fb` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 109 | `0x6e0f34fc...62e6e5` | USDC | stUSD | NO | `0x2d3d5024...De346e` | morpho_chainlink_v2 | 0 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=0个均为Ch... |
| 110 | `0x71511d93...72a87f` | WETH | MORPHO | NO | `0xFbe99311...FB4915` | UNKNOWN | 2 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 111 | `0x729aca58...91ebfa` | USDC | wstETH | YES (P1_31) | `0x813137F9...859e5F` | morpho_chainlink_v2 | 3 | `0x1b70e0ee4041fa...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=3个均为Ch... |
| 112 | `0x73527ddd...8875d8` | USDC | cbDOGE | NO | `0xA9D36600...3091B2` | morpho_chainlink_v2 | 1 | `0x243d5582c12c90...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 113 | `0x74918a87...481280` | USDC | sPINTO | NO | `0x774c111F...6cf7A6` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 114 | `0x754c962f...22fa91` | USDC | cbETH | YES (P1_31) | `0xEfbEac81...7Ef6B7` | morpho_chainlink_v2 | 2 | `0x71e021bc2e8a70...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 115 | `0x758ac82c...e99bb1` | USDC | TOSHI | NO | `0x830aF617...20587a` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 116 | `0x76629002...b4c0a8` | USDC | cbHYPE | NO | `0x7FaD8B8D...9E4bFf` | morpho_chainlink_v2 | 1 | `0xaa768940e12b59...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 117 | `0x76b66461...b28a45` | USDC | cNGN | NO | `0xE7CCA29A...948A31` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 118 | `0x76be79fa...121b22` | USDC | WETH | NO | `0x9Da62bD5...bA0109` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 119 | `0x78d11c03...440971` | WETH | weETH | YES (P1_31) | `0xcE629400...Eef490` | morpho_chainlink_v2 | 1 | `0x764a8f2fced356...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 120 | `0x7bce9c40...5513e0` | USDC | USDe | NO | `0xF4b17C79...A39A47` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 121 | `0x7c08b606...fcbbe5` | USDC | VITTA | NO | `0x4630a89B...d73565` | UNKNOWN | 2 | `0x68be4c50235205...` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 122 | `0x7dc02ff6...75782b` | USDC | SOL | NO | `0xE9725430...F45DC7` | morpho_chainlink_v2 | 1 | `0x57b823541ab83e...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 123 | `0x7f04c6c6...da0633` | WETH | cbADA | NO | `0x16C5eb5a...C9DAba` | UNKNOWN | 2 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 124 | `0x7f90d726...d1edc7` | WETH | bsdETH | NO | `0xD41310aC...76Dff6` | UNKNOWN | 1 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 125 | `0x7fbf1133...7f18ce` | USDC | wUSDM | NO | `0x8255593A...6f412D` | morpho_chainlink_v2 | 1 | `0x68be4c50235205...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 126 | `0x7fc498dd...64929a` | EURC | cbETH | YES (P1_31) | `0x8C87DbD7...80fE2F` | morpho_chainlink_v2 | 3 | `0x53fdcab0650570...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=3个均为Ch... |
| 127 | `0x82e01c45...ffcb08` | USDC | MOCK | NO | `0x4b5e24ba...c9b304` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 128 | `0x84662b4f...cdfe8c` | WETH | cbETH | YES (P1_31) | `0xB03855Ad...21d9E6` | morpho_chainlink_v2 | 1 | `0x4c78dea223b013...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 129 | `0x85bafa41...2bacff` | USDC | WMTX | NO | `0x1c1E58D0...4d2012` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 130 | `0x86021ffe...b58996` | WETH | ezETH | NO | `0xcca88a97...83AF05` | morpho_chainlink_v2 | 1 | `0x4369451a6a853d...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 131 | `0x8703ebcb...d58675` | USDC | PT-reUSD-10DEC2026-(ETH) | NO | `0x772043f6...062AA4` | UNKNOWN | 1 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 132 | `0x8793cf30...ba1bda` | USDC | WETH | YES (P1_31) | `0xFEa2D58c...93aFE4` | morpho_chainlink_v2 | 2 | `0x05c84a58fe0422...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 133 | `0x8e1a0776...1942d7` | USDC | DEGEN | NO | `0x53c8041b...baeeAd` | morpho_chainlink_v2 | 2 | `0x8597c19e048ea1...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 134 | `0x8e671236...9e104d` | USDC | DEGEN | NO | `0x55D2b52A...2dB39F` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 135 | `0x9103c3b4...191836` | USDC | cbBTC | YES (P1_31) | `0x663BECd1...9639B9` | morpho_chainlink_v2 | 1 | `0xe5ec87a39445b8...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 136 | `0x9125d0fa...4583c3` | USDC | cbLTC | NO | `0x47f961E6...d8a00d` | morpho_chainlink_v2 | 1 | `0xd175aa4ed3aecc...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 137 | `0x91360eea...f1612a` | USDC | NVDAc | NO | `0xE0AE3137...A969ea` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 138 | `0x918015b2...af44c7` | USDC | HERMES | NO | `0x434afb48...aE5220` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 139 | `0x9250dd85...250ff8` | USDC | TOSHI | NO | `0x7f346Db0...4D3Da0` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 140 | `0x94f344f8...3ae269` | WETH | yoETH | NO | `0xBF991c8c...e71DBC` | morpho_chainlink_v2 | 0 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=0个均为Ch... |
| 141 | `0x96d3ac6b...2e0072` | WETH | wstETH | NO | `0x6cB45d19...1c6C9A` | morpho_chainlink_v2_nonchainlink_feed | 2 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(pyth); 适配... |
| 142 | `0x9840633f...bfd453` | USDC | TBA | NO | `0xeD5f6Efb...D7cA6a` | morpho_chainlink_v2_nonchainlink_feed | 2 | `0x68be4c50235205...` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(chainlink... |
| 143 | `0x99418721...b843c7` | USDC | HERMES | NO | `0x34C201E8...E3328d` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 144 | `0x99f294c4...affc7a` | USDC | cUSDO | NO | `0xa0C13161...8B8881` | morpho_chainlink_v2 | 0 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=0个均为Ch... |
| 145 | `0x9a670338...4fac17` | USDC | satUSD | NO | `0x74Ba0b0F...2398D5` | UNKNOWN | 2 | `0x68be4c50235205...` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 146 | `0x9a697eb7...380024` | cbBTC | PT-LBTC-29MAY2025 | NO | `0x421722ca...f7A199` | UNKNOWN | 1 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 147 | `0x9b1946de...e47bce` | USDC | WETH | YES (P1_31) | `0x3342AA69...682927` | morpho_chainlink_v2 | 2 | `0x05c84a58fe0422...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 148 | `0x9bd75c55...3a14a3` | USDC | HERMES | NO | `0x679E9463...2D1231` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 149 | `0x9c9b5caf...60aebb` | USDC | USDai | NO | `0x585E193a...567cFe` | morpho_chainlink_v2_nonchainlink_feed | 1 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(fixed_rat... |
| 150 | `0x9d3725e1...176b9d` | USDC | PAXG | NO | `0x8E67Ef9A...695125` | morpho_chainlink_v2 | 1 | `0x3591ffd547db65...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 151 | `0x9f52c2f3...3aa04f` | USDC | cbXRP | NO | `0xef199045...Aa724c` | morpho_chainlink_v2 | 2 | `0x440a3800e459e3...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 152 | `0xa066f389...b7f1f0` | USDC | wstETH | YES (P1_31) | `0x957e76d8...F2ce5F` | morpho_chainlink_v2 | 3 | `0x54f6b1e6642c88...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=3个均为Ch... |
| 153 | `0xa17e381f...14b3ee` | USDC | omWBNB | NO | `0x5A0357e1...489771` | morpho_chainlink_v2 | 2 | `0x450a83ef601b9e...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 154 | `0xa3913d89...e684cc` | USDC | GOOGLc | NO | `0x24DC1105...d9Cf99` | morpho_chainlink_v2 | 1 | `0x6bf33b7855eb80...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 155 | `0xa426ca68...5d08fa` | USDC | uXRP | NO | `0x81C730EB...358181` | morpho_chainlink_v2_nonchainlink_feed | 2 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(pyth); 适配... |
| 156 | `0xa4e28434...62ddc3` | USDC | weETH | NO | `0x9DBcd79e...584406` | morpho_chainlink_v2_nonchainlink_feed | 2 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(pyth); 适配... |
| 157 | `0xa4f99c29...206661` | USDC | NVDA | NO | `0x61bb9733...C6e1eA` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 158 | `0xa56aa13e...ae93da` | USDC | JAB78 | NO | `0x9FD82d5F...cE382E` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 159 | `0xa60e9b88...3085ea` | USDC | uSOL | NO | `0xcA73BdD1...7fADbA` | morpho_chainlink_v2 | 2 | `0x57b823541ab83e...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 160 | `0xa67954ab...046909` | USDC | SKI | NO | `0xb02cacB1...cDEf4F` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 161 | `0xa76a6374...353894` | USDC | HERMES | NO | `0xf3f45b2f...ee1Bb3` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 162 | `0xa7813c75...3af2f6` | cbBTC | WETH | YES (P1_31) | `0x05D26184...B393dC` | morpho_chainlink_v2 | 2 | `0x05c84a58fe0422...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 163 | `0xa84351c9...bc3c5b` | WETH | VVV | NO | `0x2c032893...295c62` | UNKNOWN | 2 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 164 | `0xa9b5142f...2edb0b` | EURC | WETH | YES (P1_31) | `0xE1bb8E5b...F14B37` | morpho_chainlink_v2 | 2 | `0x05c84a58fe0422...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 165 | `0xaa5b2464...10188e` | cbBTC | PT-LBTC-29MAY2025 | NO | `0x2F8386B6...7fee50` | morpho_chainlink_v2_nonchainlink_feed | 2 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(redstone,... |
| 166 | `0xace0ea2f...2a393d` | USDC | MAMO | NO | `0x18d1325e...c42D5C` | UNKNOWN | 2 | `0x68be4c50235205...` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 167 | `0xade6749e...03bfdf` | WETH | wstETH | YES (P1_31) | `0x4A11590e...77Ca65` | morpho_chainlink_v2 | 1 | `0x1e536d8f053fea...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 168 | `0xae1a3048...8c3c28` | USDC | AAPLc | NO | `0xEcC5c9bf...60AB0e` | morpho_chainlink_v2 | 1 | `0xc37b6f754e90d4...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 169 | `0xaf9d03bf...9dbc22` | USDC | wUSDM | NO | `0x32B923ff...B6D666` | morpho_chainlink_v2 | 0 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=0个均为Ch... |
| 170 | `0xafa2d80f...b2fd6e` | USDC | PT-USDe-11DEC2025 | NO | `0x15af6e45...00A1cA` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 171 | `0xb1c74e62...261431` | USDC | sUSDe | NO | `0x5aB4519e...c48842` | morpho_chainlink_v2 | 1 | `0x3f296b981a34a3...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 172 | `0xb230ad6a...535e20` | USDC | JAB01 | NO | `0xA39c90c1...74A41A` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 173 | `0xb2d1ee70...ab5baa` | USDC | HERMES | NO | `0xB591eFEC...779Cbb` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 174 | `0xb3920b96...fa53c2` | USDC | stkWELL | NO | `0xc842d95b...Fb1722` | UNKNOWN | 2 | `0x68be4c50235205...` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 175 | `0xb4b42dd6...a63d13` | USDC | NVDAc | NO | `0x4F698C04...453f84` | morpho_chainlink_v2 | 1 | `0xf72b1eb5932800...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 176 | `0xb609f1d8...a88920` | USDC | yUSD | NO | `0x2766C711...9f5370` | UNKNOWN | 1 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 177 | `0xb9e11c3e...def335` | USDC | LCAP | NO | `0x186C4ffd...7c7659` | morpho_chainlink_v2_nonchainlink_feed | 2 | `0x68be4c50235205...` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(stork,cha... |
| 178 | `0xc005e686...6cf224` | USDC | HERMES | NO | `0x02610679...3C318A` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 179 | `0xc0401033...23ad57` | USDC | AI7 | NO | `0x7BB7af53...e20105` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 180 | `0xc0e5b2b3...cae688` | USDC | CBHP | NO | `0x8C6efDe6...FF14aa` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 181 | `0xc1261980...2effc9` | USDC | cbHYPE | NO | `0xC15A17ab...cfff69` | morpho_chainlink_v2 | 2 | `0xaa768940e12b59...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 182 | `0xc3d21882...d05201` | USDC | CETES | NO | `0xcE023D22...d8890B` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 183 | `0xc464ed52...418a15` | USDC | wUTXO | NO | `0x54CED7D8...109f6A` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 184 | `0xc57c2494...c87e47` | USDC | MSTR | NO | `0x8F2cd746...9fB1A1` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 185 | `0xc807df67...5e832e` | USDC | WETH | NO | `0xd4818ABe...04EC64` | UNKNOWN | 1 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 186 | `0xc819df16...6d55d5` | USDC | TSLAc | NO | `0xFDD26bC9...a9905c` | morpho_chainlink_v2 | 1 | `0x0288234d9311c3...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 187 | `0xc8f8ef36...2dc06f` | USDC | jEUR | NO | `0xeb9d3E67...B5eCC2` | morpho_chainlink_v2 | 2 | `0x46ba9365c7ce12...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 188 | `0xcbaf950a...b478e5` | USDC | HERMES | NO | `0x2870bAc4...1c180d` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 189 | `0xcc6659e4...cb1c09` | USDC | TSLA | NO | `0xbd713f6a...Ad3C77` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 190 | `0xcca091ad...8dcd42` | USDC | AMZNc | NO | `0x52cE337E...814769` | morpho_chainlink_v2 | 1 | `0x4816cb7ee43ee1...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 191 | `0xcd609cea...bebcaf` | WETH | cbHYPE | NO | `0xe2d8C6E5...B51fBf` | UNKNOWN | 2 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 192 | `0xce88294a...e21c4f` | WETH | cbZEC | NO | `0x99E74ce5...61f40e` | UNKNOWN | 2 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 193 | `0xce983b9e...9cecf6` | USDC | SPCXc | NO | `0x9079857a...4A6483` | morpho_chainlink_v2 | 1 | `0xa994b7fc3123ae...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 194 | `0xcf21c3ca...e58613` | USDC | PT-USR-24APR2025 | NO | `0x1Eea5F30...B70d31` | morpho_chainlink_v2_nonchainlink_feed | 1 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(pendle); ... |
| 195 | `0xcf368235...01cfe5` | WETH | cbDOGE | NO | `0x039d33EB...61cC37` | UNKNOWN | 2 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 196 | `0xd119d5d4...dcd45e` | USDC | HERMES | NO | `0x07b59BaB...8a0e62` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 197 | `0xd1892032...c0abdf` | USDC | wBLT | NO | `0xf690D869...451A55` | UNKNOWN | 1 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 198 | `0xd381cbd6...6ca5ab` | USDC | PENDLE-LPT | NO | `0xD5AFa2bb...105479` | morpho_chainlink_v2_nonchainlink_feed | 3 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(pyth,rate... |
| 199 | `0xd4a903dc...6e4109` | USDC | cbXRP | NO | `0x031b2EFC...b60fdE` | morpho_chainlink_v2 | 1 | `0xfa9ebd1fc381c5...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 200 | `0xd7520ad1...36e41d` | USDC | cbADA | NO | `0x35D87a74...7Ce45f` | morpho_chainlink_v2 | 1 | `0x540e67a10128a3...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 201 | `0xd75387f3...34901c` | WETH | cbETH | NO | `0xD7E2307B...C9ceC3` | morpho_chainlink_v2_nonchainlink_feed | 2 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(pyth); 适配... |
| 202 | `0xdaa04f68...c453d7` | USDC | AERO | NO | `0x96F1485D...Cb2269` | morpho_chainlink_v2 | 2 | `0xfcddfb2294beba...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 203 | `0xdb0bc9f1...a1b535` | USDC | rETH | YES (P1_31) | `0x7E1136C0...58b228` | morpho_chainlink_v2 | 3 | `0x69afba65e4c16f...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=3个均为Ch... |
| 204 | `0xdba352d9...15cd0c` | USDC | cbETH | YES (P1_31) | `0x4756c26E...8F9425` | morpho_chainlink_v2 | 3 | `0x4c78dea223b013...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=3个均为Ch... |
| 205 | `0xdc0d7ca7...ee00f7` | USDC | HERMES | NO | `0xc2099e7B...8c5208` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 206 | `0xdc69cf2c...41c165` | WETH | rETH | YES (P1_31) | `0x05f73c99...6098f2` | morpho_chainlink_v2 | 1 | `0x69afba65e4c16f...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 207 | `0xdd7b21be...7690f3` | USDC | HERMES | NO | `0x6Aa800b2...Cf8D7F` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 208 | `0xde70aae6...2ed8fd` | WETH | AFAKE | NO | `0x01794708...Ca0c9E` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 209 | `0xdf13c46b...20c7cf` | WETH | ezETH | NO | `0x09ECeE1A...A5D91F` | morpho_chainlink_v2 | 1 | `0xa56ab337482c19...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 210 | `0xdf6aa0df...8ea81f` | WETH | bsdETH | NO | `0x237a2021...3AebE2` | morpho_chainlink_v2 | 1 | `0xc49f0dd98f38c5...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 211 | `0xdfdd1d56...eeaa1a` | USDC | HP | NO | `0x31d2ddeB...421419` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 212 | `0xe0a6ea61...c7cc89` | USDC | uAPT | NO | `0x5110A038...b6e9E9` | morpho_chainlink_v2 | 2 | `0x6ebcc00496e994...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 213 | `0xe1986e80...931fb8` | USDC | HERMES | NO | `0x83Ea4F28...ffe81e` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 214 | `0xe1e2f0eb...a2239b` | USDC | WXRWA1 | NO | `0x96F43B8b...C0678E` | UNKNOWN | 2 | `0x68be4c50235205...` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 215 | `0xe3f8996e...6dfdaf` | USDC | PT-sjEUR(jEURx)-2027/01/13 | NO | `0xa8236A82...375736` | morpho_chainlink_v2_nonchainlink_feed | 3 | `0x46ba9365c7ce12...` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(chainlink... |
| 216 | `0xe458a501...ce1327` | USDC | cbZEC | NO | `0xa3CB2d72...F7A272` | morpho_chainlink_v2 | 1 | `0xb00e68fb3754ee...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 217 | `0xe557d02e...9fd343` | USDC | sjEUR | NO | `0xE60ca21a...507Bd4` | morpho_chainlink_v2 | 2 | `0x46ba9365c7ce12...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 218 | `0xe563d85d...85b69a` | USDC | WELL | NO | `0xC940a463...043373` | morpho_chainlink_v2 | 2 | `0x82a8739c5c19da...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 219 | `0xe6dbb295...ff0f28` | USDC | yUSD | NO | `0xE930D2f8...164309` | UNKNOWN | 1 | `NONE_IN_CACHE` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 220 | `0xe9e3bec9...4b888f` | USDC | wstUSR | NO | `0x17E3a630...2d41b7` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 221 | `0xea494c7c...9bb7cf` | USDC | MDLP | NO | `0xB1B893e0...92f075` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 222 | `0xeba7ce44...882484` | USDC | RXX | NO | `0x23638f56...dEFb1c` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 223 | `0xed3f140f...3f369a` | USDC | CBHP | NO | `0xC9B9d8A9...8C56FD` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 224 | `0xed83a5d1...64c02e` | USDC | HERMES | NO | `0x4AAEF7f2...2690e2` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 225 | `0xef5969a6...6c83ed` | WETH | LevETH | NO | `0x54c13915...7ad206` | UNKNOWN | 3 | `0x68be4c50235205...` | **UNKNOWN** | 注册表oracle_type识别为UNKNOWN; 原因: unidentifi... |
| 226 | `0xf0b0922f...1b1e8a` | USDC | HERMES | NO | `0x934C431c...6a50Cf` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 227 | `0xf24417ee...a75fa2` | USDC | ezETH | NO | `0x1BAaB218...c0C973` | morpho_chainlink_v2 | 3 | `0xa56ab337482c19...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=3个均为Ch... |
| 228 | `0xf26b0607...dd254e` | USDC | MOCK | NO | `0xC3966ceB...2eE4fD` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 229 | `0xf2a59ad1...28c6ab` | USDC | cbADA | NO | `0x35D87a74...7Ce45f` | morpho_chainlink_v2 | 1 | `0x540e67a10128a3...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 230 | `0xf2be0e79...3dbf52` | USDC | MOCK | NO | `0x0065801D...6663Ce` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 231 | `0xf4254bb9...b33635` | USDC | doginme | NO | `0x68a8F1f8...2e879a` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 232 | `0xf4d219ed...c700f3` | USDC | aprUSR | NO | `0x53c07Aa4...F8b5e0` | morpho_chainlink_v2_nonchainlink_feed | 2 | `0x68be4c50235205...` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(pyth,chai... |
| 233 | `0xf6bbfcc1...06e4d1` | USDC | HERMES | NO | `0x798658F1...a356b2` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 234 | `0xf7e40290...719561` | EURC | wstETH | YES (P1_31) | `0xa54122f0...f454F4` | morpho_chainlink_v2 | 3 | `0x1b70e0ee4041fa...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=3个均为Ch... |
| 235 | `0xf8c7456b...0a5561` | USDC | eqBLOCK-SLOBR12 | NO | `0x1E999B5C...e58E3E` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 236 | `0xfd0895ba...a0cfea` | WETH | weETH | YES (P1_31) | `0xcE629400...Eef490` | morpho_chainlink_v2 | 1 | `0x764a8f2fced356...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 237 | `0xfdde1b6d...bb2d69` | USDC | WETH | YES (P1_31) | `0x0A8C46Ec...7FCF94` | morpho_chainlink_v2 | 2 | `0x05c84a58fe0422...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=2个均为Ch... |
| 238 | `0xfdfecf85...959783` | USDC | cbXRP | NO | `0x031b2EFC...b60fdE` | morpho_chainlink_v2 | 1 | `0xfa9ebd1fc381c5...` | **UNKNOWN** | Morpho V2工厂(0x2dc205...)产出; feeds=1个均为Ch... |
| 239 | `0xfef5641f...ffe479` | USDC | NVDAc | NO | `0x1E2b20B4...E00b02` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
| 240 | `0xff0f2bd5...d03f89` | USDC | USR | NO | `0xa40E4a5C...Ae9EFB` | morpho_chainlink_v2_nonchainlink_feed | 2 | `NONE_IN_CACHE` | **UNKNOWN** | Morpho V2工厂产出但含非标准Chainlink适配器(pyth); 适配... |
| 241 | `0xff607b63...90a057` | USDC | RST0001-UAE-DUBAI-BAYZ BY DANUBE-01 | NO | `0xd22B48Ad...D43Be4` | custom | 0 | `NONE_IN_CACHE` | **UNKNOWN** | 非Morpho ChainlinkOracleV2工厂创建(isMorphoCh... |
