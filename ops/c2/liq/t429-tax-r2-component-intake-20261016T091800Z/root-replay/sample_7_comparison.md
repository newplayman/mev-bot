# T423 抽样代币底层原始 RPC 校验对照表 (7 币)

| 序号 | 标识 | 代币地址 | 独立重算状态 | 实际税率 (bps) | 证据等级 | 生产授权 | stateOverride | 调用性质 |
|---|---|---|---|---|---|---|---|---|
| 7 | WETH | `0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73` | ZERO_TAX_OBSERVED | 0 | TRANSFER_SCREEN | false | 无 (0次) | TRANSFER_SCREEN_ONLY_NOT_FULL_SWAP |
| 51 | USDG | `0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168` | ZERO_TAX_OBSERVED | 0 | TRANSFER_SCREEN | false | 无 (0次) | TRANSFER_SCREEN_ONLY_NOT_FULL_SWAP |
| 31 | TAX_0x378a | `0x378A50eaC56f45Fb74e4cE7F1962dbCA33515c14` | TAX_OBSERVED | 300 | TRANSFER_SCREEN | false | 无 (0次) | TRANSFER_SCREEN_ONLY_NOT_FULL_SWAP |
| 1 | ZERO_RND_1 | `0x00000000D61733e7A393A10A5B48c311AbE8f1E5` | ZERO_TAX_OBSERVED | 0 | TRANSFER_SCREEN | false | 无 (0次) | TRANSFER_SCREEN_ONLY_NOT_FULL_SWAP |
| 2 | ZERO_RND_2 | `0x020bfC650A365f8BB26819deAAbF3E21291018b4` | ZERO_TAX_OBSERVED | 0 | TRANSFER_SCREEN | false | 无 (0次) | TRANSFER_SCREEN_ONLY_NOT_FULL_SWAP |
| 71 | TAX_RND_1 | `0x862cDCCB67C8a22FDb247D09A08B1dAD09447777` | TAX_OBSERVED | 500 | TRANSFER_SCREEN | false | 无 (0次) | TRANSFER_SCREEN_ONLY_NOT_FULL_SWAP |
| 134 | UNKNOWN_1 | `0xF130C9630efA5Fd5F660C90E71aAadA344FF8D2B` | UNKNOWN | None | NONE | false | 无 (0次) | TRANSFER_SCREEN_ONLY_NOT_FULL_SWAP |


## 逐币双档双向前后余额实测明细

### WETH (`0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73`)
- **分类**: MANDATORY_WETH | **独立状态**: ZERO_TAX_OBSERVED | **税率**: 0 bps
- **Code SHA256**: `0xeb5a5f69ebb602e71cdf5fdeb7d49ca9e4b37d105432c0cbd31a754fc4d360a7`
- **Code Keccak256**: `0x5706be52f64875fee65a2cec0d80e47a23d8793cbe85d214b48445e2d05f5353`
- **档位 small - 方向 1 (池 -> 执行器)**:
  - Request: `raw_requests/req_00083_470c5755_t416-simd1-7-0.json`, Response: `raw_responses/resp_00083_470c5755_t416-simd1-7-0.json`
  - 池扣除前: 670831886290508532410, 执行器转入前: 0
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池扣除后: 670831886290508531410, 执行器转入后: 1000
  - 净扣除: 1000, 净到账: 1000, 损耗差额: 0, out_bps: 0
- **档位 small - 方向 2 (执行器 -> 池)**:
  - Request: `raw_requests/req_00084_d8c81d59_t416-simd2-7-0.json`, Response: `raw_responses/resp_00084_d8c81d59_t416-simd2-7-0.json`
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池最终: 670831886290508532410, 执行器最终: 0
  - 净扣除: 1000, 净到账: 1000, 损耗差额: 0, in_bps: 0
- **档位 normal - 方向 1 (池 -> 执行器)**:
  - Request: `raw_requests/req_00085_8c5f45af_t416-simd1-7-1.json`, Response: `raw_responses/resp_00085_8c5f45af_t416-simd1-7-1.json`
  - 池扣除前: 670831886290508532410, 执行器转入前: 0
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池扣除后: 670161054404218023878, 执行器转入后: 670831886290508532
  - 净扣除: 670831886290508532, 净到账: 670831886290508532, 损耗差额: 0, out_bps: 0
- **档位 normal - 方向 2 (执行器 -> 池)**:
  - Request: `raw_requests/req_00086_5a216e4a_t416-simd2-7-1.json`, Response: `raw_responses/resp_00086_5a216e4a_t416-simd2-7-1.json`
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池最终: 670831886290508532410, 执行器最终: 0
  - 净扣除: 670831886290508532, 净到账: 670831886290508532, 损耗差额: 0, in_bps: 0

### USDG (`0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168`)
- **分类**: MANDATORY_USDG | **独立状态**: ZERO_TAX_OBSERVED | **税率**: 0 bps
- **Code SHA256**: `0xc85d18dc1e49769e01f9f88981176e213b2bc24d2f14d33a81d54bc06579f6db`
- **Code Keccak256**: `0x864cc9ad53b338b82da1f7cab85ab0b3d5c8861acb422b6fec63cf36234f36a6`
- **档位 small - 方向 1 (池 -> 执行器)**:
  - Request: `raw_requests/req_00514_4d9ec4fb_t416-simd1-51-0.json`, Response: `raw_responses/resp_00514_4d9ec4fb_t416-simd1-51-0.json`
  - 池扣除前: 2480414937229, 执行器转入前: 0
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池扣除后: 2480414936229, 执行器转入后: 1000
  - 净扣除: 1000, 净到账: 1000, 损耗差额: 0, out_bps: 0
- **档位 small - 方向 2 (执行器 -> 池)**:
  - Request: `raw_requests/req_00515_820e4117_t416-simd2-51-0.json`, Response: `raw_responses/resp_00515_820e4117_t416-simd2-51-0.json`
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池最终: 2480414937229, 执行器最终: 0
  - 净扣除: 1000, 净到账: 1000, 损耗差额: 0, in_bps: 0
- **档位 normal - 方向 1 (池 -> 执行器)**:
  - Request: `raw_requests/req_00516_caa7c6c7_t416-simd1-51-1.json`, Response: `raw_responses/resp_00516_caa7c6c7_t416-simd1-51-1.json`
  - 池扣除前: 2480414937229, 执行器转入前: 0
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池扣除后: 2480413937229, 执行器转入后: 1000000
  - 净扣除: 1000000, 净到账: 1000000, 损耗差额: 0, out_bps: 0
- **档位 normal - 方向 2 (执行器 -> 池)**:
  - Request: `raw_requests/req_00517_77f23687_t416-simd2-51-1.json`, Response: `raw_responses/resp_00517_77f23687_t416-simd2-51-1.json`
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池最终: 2480414937229, 执行器最终: 0
  - 净扣除: 1000000, 净到账: 1000000, 损耗差额: 0, in_bps: 0

### TAX_0x378a (`0x378A50eaC56f45Fb74e4cE7F1962dbCA33515c14`)
- **分类**: MANDATORY_KNOWN_TAX | **独立状态**: TAX_OBSERVED | **税率**: 300 bps
- **Code SHA256**: `0xf37178f91c9ea4405c3615f5306bd62d9fd88c9689e0752d4b12d246672d5120`
- **Code Keccak256**: `0x635f06188aeb04ead61225581cf8748da8cca7ae771e198424924c184ad28ab9`
- **档位 small - 方向 1 (池 -> 执行器)**:
  - Request: `raw_requests/req_00312_db872f3b_t416-simd1-31-0.json`, Response: `raw_responses/resp_00312_db872f3b_t416-simd1-31-0.json`
  - 池扣除前: 1158075536747471321260697, 执行器转入前: 0
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池扣除后: 1158075536747471321259697, 执行器转入后: 970
  - 净扣除: 1000, 净到账: 970, 损耗差额: 30, out_bps: 300
- **档位 small - 方向 2 (执行器 -> 池)**:
  - Request: `raw_requests/req_00313_ed04eab8_t416-simd2-31-0.json`, Response: `raw_responses/resp_00313_ed04eab8_t416-simd2-31-0.json`
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池最终: 1158075536747471321260638, 执行器最终: 0
  - 净扣除: 970, 净到账: 941, 损耗差额: 29, in_bps: 298
- **档位 normal - 方向 1 (池 -> 执行器)**:
  - Request: `raw_requests/req_00314_838ef3d2_t416-simd1-31-1.json`, Response: `raw_responses/resp_00314_838ef3d2_t416-simd1-31-1.json`
  - 池扣除前: 1158075536747471321260697, 执行器转入前: 0
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池扣除后: 1158074536747471321260697, 执行器转入后: 970000000000000000
  - 净扣除: 1000000000000000000, 净到账: 970000000000000000, 损耗差额: 30000000000000000, out_bps: 300
- **档位 normal - 方向 2 (执行器 -> 池)**:
  - Request: `raw_requests/req_00315_dc0cf4e0_t416-simd2-31-1.json`, Response: `raw_responses/resp_00315_dc0cf4e0_t416-simd2-31-1.json`
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池最终: 1158075477647471321260697, 执行器最终: 0
  - 净扣除: 970000000000000000, 净到账: 940900000000000000, 损耗差额: 29100000000000000, in_bps: 300

### ZERO_RND_1 (`0x00000000D61733e7A393A10A5B48c311AbE8f1E5`)
- **分类**: RANDOM_ZERO_1 | **独立状态**: ZERO_TAX_OBSERVED | **税率**: 0 bps
- **Code SHA256**: `0xfef3ae8394e0614ea6b37d1987726ac0a46b764816775759faf918eaf95590d5`
- **Code Keccak256**: `0xb5f2bc3fe9cbd5aa15f3ee1f89d8f15cb65d8baf511af36aef9999fb7a27d49b`
- **档位 small - 方向 1 (池 -> 执行器)**:
  - Request: `raw_requests/req_00012_a22da723_t416-simd1-1-0.json`, Response: `raw_responses/resp_00012_a22da723_t416-simd1-1-0.json`
  - 池扣除前: 37289407191752263424678, 执行器转入前: 0
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池扣除后: 37289407191752263423678, 执行器转入后: 1000
  - 净扣除: 1000, 净到账: 1000, 损耗差额: 0, out_bps: 0
- **档位 small - 方向 2 (执行器 -> 池)**:
  - Request: `raw_requests/req_00013_9c53b360_t416-simd2-1-0.json`, Response: `raw_responses/resp_00013_9c53b360_t416-simd2-1-0.json`
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池最终: 37289407191752263424678, 执行器最终: 0
  - 净扣除: 1000, 净到账: 1000, 损耗差额: 0, in_bps: 0
- **档位 normal - 方向 1 (池 -> 执行器)**:
  - Request: `raw_requests/req_00014_8d6c75dc_t416-simd1-1-1.json`, Response: `raw_responses/resp_00014_8d6c75dc_t416-simd1-1-1.json`
  - 池扣除前: 37289407191752263424678, 执行器转入前: 0
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池扣除后: 37288407191752263424678, 执行器转入后: 1000000000000000000
  - 净扣除: 1000000000000000000, 净到账: 1000000000000000000, 损耗差额: 0, out_bps: 0
- **档位 normal - 方向 2 (执行器 -> 池)**:
  - Request: `raw_requests/req_00015_e75f2dca_t416-simd2-1-1.json`, Response: `raw_responses/resp_00015_e75f2dca_t416-simd2-1-1.json`
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池最终: 37289407191752263424678, 执行器最终: 0
  - 净扣除: 1000000000000000000, 净到账: 1000000000000000000, 损耗差额: 0, in_bps: 0

### ZERO_RND_2 (`0x020bfC650A365f8BB26819deAAbF3E21291018b4`)
- **分类**: RANDOM_ZERO_2 | **独立状态**: ZERO_TAX_OBSERVED | **税率**: 0 bps
- **Code SHA256**: `0x224b54d0c42295f65953edd380ab828d3aa3dddb11c9b0ea7922a84875432017`
- **Code Keccak256**: `0x725781ccca82a0bf9b1f8920b2fe58ea1e4facf46d0db9f50226d6409de890fe`
- **档位 small - 方向 1 (池 -> 执行器)**:
  - Request: `raw_requests/req_00029_46ef2229_t416-simd1-2-0.json`, Response: `raw_responses/resp_00029_46ef2229_t416-simd1-2-0.json`
  - 池扣除前: 11496917955256045966563271, 执行器转入前: 0
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池扣除后: 11496917955256045966562271, 执行器转入后: 1000
  - 净扣除: 1000, 净到账: 1000, 损耗差额: 0, out_bps: 0
- **档位 small - 方向 2 (执行器 -> 池)**:
  - Request: `raw_requests/req_00030_ac0732db_t416-simd2-2-0.json`, Response: `raw_responses/resp_00030_ac0732db_t416-simd2-2-0.json`
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池最终: 11496917955256045966563271, 执行器最终: 0
  - 净扣除: 1000, 净到账: 1000, 损耗差额: 0, in_bps: 0
- **档位 normal - 方向 1 (池 -> 执行器)**:
  - Request: `raw_requests/req_00031_6d0e3572_t416-simd1-2-1.json`, Response: `raw_responses/resp_00031_6d0e3572_t416-simd1-2-1.json`
  - 池扣除前: 11496917955256045966563271, 执行器转入前: 0
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池扣除后: 11496916955256045966563271, 执行器转入后: 1000000000000000000
  - 净扣除: 1000000000000000000, 净到账: 1000000000000000000, 损耗差额: 0, out_bps: 0
- **档位 normal - 方向 2 (执行器 -> 池)**:
  - Request: `raw_requests/req_00032_d0b21dd3_t416-simd2-2-1.json`, Response: `raw_responses/resp_00032_d0b21dd3_t416-simd2-2-1.json`
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池最终: 11496917955256045966563271, 执行器最终: 0
  - 净扣除: 1000000000000000000, 净到账: 1000000000000000000, 损耗差额: 0, in_bps: 0

### TAX_RND_1 (`0x862cDCCB67C8a22FDb247D09A08B1dAD09447777`)
- **分类**: RANDOM_TAX_1 | **独立状态**: TAX_OBSERVED | **税率**: 500 bps
- **Code SHA256**: `0x04bc51087e8359eb9c37957eba5038afc27855c441cd74644a41d42743e3fb0e`
- **Code Keccak256**: `0x1f7329acc6991363cb4a128f189a4251e4b873879b19d59db67162dba42615b6`
- **档位 small - 方向 1 (池 -> 执行器)**:
  - Request: `raw_requests/req_00692_dc0d393c_t416-simd1-71-0.json`, Response: `raw_responses/resp_00692_dc0d393c_t416-simd1-71-0.json`
  - 池扣除前: 147528246594708349071915824, 执行器转入前: 0
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池扣除后: 147528246594708349071914824, 执行器转入后: 950
  - 净扣除: 1000, 净到账: 950, 损耗差额: 50, out_bps: 500
- **档位 small - 方向 2 (执行器 -> 池)**:
  - Request: `raw_requests/req_00693_9114157c_t416-simd2-71-0.json`, Response: `raw_responses/resp_00693_9114157c_t416-simd2-71-0.json`
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池最终: 147528246594708349071915727, 执行器最终: 0
  - 净扣除: 950, 净到账: 903, 损耗差额: 47, in_bps: 494
- **档位 normal - 方向 1 (池 -> 执行器)**:
  - Request: `raw_requests/req_00694_50d9aea3_t416-simd1-71-1.json`, Response: `raw_responses/resp_00694_50d9aea3_t416-simd1-71-1.json`
  - 池扣除前: 147528246594708349071915824, 执行器转入前: 0
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池扣除后: 147528245594708349071915824, 执行器转入后: 950000000000000000
  - 净扣除: 1000000000000000000, 净到账: 950000000000000000, 损耗差额: 50000000000000000, out_bps: 500
- **档位 normal - 方向 2 (执行器 -> 池)**:
  - Request: `raw_requests/req_00695_5e86a728_t416-simd2-71-1.json`, Response: `raw_responses/resp_00695_5e86a728_t416-simd2-71-1.json`
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池最终: 147528246497208349071915824, 执行器最终: 0
  - 净扣除: 950000000000000000, 净到账: 902500000000000000, 损耗差额: 47500000000000000, in_bps: 500

### UNKNOWN_1 (`0xF130C9630efA5Fd5F660C90E71aAadA344FF8D2B`)
- **分类**: MANDATORY_UNKNOWN | **独立状态**: UNKNOWN | **税率**: None bps
- **Code SHA256**: `0x81ac3018008414248ea1c5e0c5d19fc5cee060434099733bf1f4873711ff5a2a`
- **Code Keccak256**: `0x01d42003d1ed9de108bd19ff2205962f1be2f7bba9fdf250baa927f18531736c`
- **档位 small - 方向 1 (池 -> 执行器)**:
  - Request: `raw_requests/req_01257_f20e910f_t416-simd1-134-0.json`, Response: `raw_responses/resp_01257_f20e910f_t416-simd1-134-0.json`
  - 池扣除前: 140423115609385149060, 执行器转入前: 0
  - Transfer 状态: 0x1 (返回: 0x0000000000000000000000000000000000000000000000000000000000000001)
  - 池扣除后: 140431220907926619977, 执行器转入后: 1000
  - 净扣除: -8105298541470917, 净到账: 1000, 损耗差额: -8105298541471917, out_bps: None
- **档位 small - 方向 2**: 未触发或执行中断
- **档位 normal**: 无模拟数据 (原因: NO_D1_SIM_CALL)

