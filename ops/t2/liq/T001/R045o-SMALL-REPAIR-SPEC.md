unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你已是三级luna medium，自己本地修，禁止再委派/MCP/Gemini/agy/其他模型/子agent。原预算一次小修，截止2026-10-11T04:03:31.783329Z不变，不加预算不升级。原spec0网络/RPC/SSH/key3/env/secret/钱包/节点/真钱/删除/reset/他人branch全部不变。
根首验6c760656：pytest5PASS0.04s，positive只有classify_tuple/helper，没真实完整流水positive。实际复现A from/to都空、B正常、方向模式时返回('OBSERVED_BRACKET_PATTERN','STRICT')。旧strict0不直接接受，因为删unknown方向/removed/bad事件和multi-event tx后可能把非相邻三笔桥接成相邻（不能默删中间事件），分母755与727含不同过滤口径。
必修最小范围：
1 交易完整身份严格address from/to校验（20byte0x）、hash/blockHash完整32byte、txIndex/logIndex非负，missing不允许空相等STRICT。两端samefrom+sameto且中间与这两个账户任一身份重叠按保守口径排除；弱fromonly明确单列。只tx.from相同/不同不代表实际entity或获利，无攻击者/受害者判词。
2 pool事件原始序列中Unknown/malformed/removed/multiple same-tx swap都保留为barrier，不能删除后拼接相邻tuple。相关池未知方向但pool地址可知就该池barrier；receipt整体conflict/身份错/缺口如果无法定位池保守该block不可strict分析。failed receipt无logs单列状态不等于identityunknown；UNKNOWNstatus/缺receipt整体block隔离，不能先drop再valid完整块。只有真complete batch、序列完整从0..n-1、samevalidblockHash、无receipt conflict证明的块作为完整模式分母。empty batch单列不要和缺block混。
3 cash_observation使用strict sanitizer完整Transfer身份/badabi不造0收益、gas负值UNKNOWN；from==to一次/两端同身份并集现金流可观察但每txgas独立列，不跨币扣。
4 实际production scan/run cache→输出fixture至少有效3完整receipt正pattern（真实ABI/V2或V3、全identity、完整block batch）、同向negative、缺A地址拒绝、B与A地址交叉重叠拒绝、weaklayer、incompleteblock、failed/unknownstatus/conflicting/removed/crossidentity隔离、中间unknown方向/多事件barrier不能bridge、去重tuple与零candidate。别用classify/helper代完整测；保持tmp fixture与真实data隔离。
5 每tuple都导出三个receipt来源绝对路径行SHA，stream一次预索引不每候选反复读cache。raw3取至少3个不同真实tuple（严格不足则normal negative显式标），包含3笔完整receipt与swap/index/原始字段；当前只取第一tuple3receipt可以核但不能说三tuple抽样。清楚模式n0DEGENERATE，evaluatedtuple_n和barrier拒绝counts分开；浓度仅strict/weak样本可算无则UNKNOWN不是泛0。
6 固定inputSHA failclosed（可加fixture注入），真实全量重跑新repair目录保留old，report≤30、summary/coverage/code/test/artifactSHA与commandsstdout，git明确本题files commit/status，完成退出守护通知根不新派/notify一级。两轮后已证可部分UNKNOWN，但别不修生产判据却称完成。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

