[ESCALATE] T274 EXTCODEHASH真实批量原件接入窄范围（仅建议；0业务改动/0RPC）

问题：T272两真实paid响应已取得49地址B/L运行时hash，但cf73eb9bc冻结scheme_a_registry.py:135/143/170/:242只认普通eth_call单word与eth_getCode返回bytecode；直接塞入现有格式会拒。不能伪造getCode或把hash当字节码再hash。

建议范围只增两个文件：tools/base_liq/research/scheme_a_registry.py（约60–100业务行上界）及test_scheme_a_registry.py对应固定回归；不改sender/continuous/其余gen/S0/四计费模块/账户/闸值。源基准cf73eb9bc完整SHA沿T260。实现须一级先放行，不以T272只读批准代替改码授权。

- 保普通calls的现有method/两参/selector/长度/真实codehash校验完整不变；manifest另加明确版本的codehash_batch_proof可选入口。无旧getCode、也无合格batch proof仍UNKNOWN；二者同地址冲突直接拒。
- 新入口绑定原请求JSON文件SHA、原响应JSON文件SHA、物理审计paramsSHA、JSON-RPC id/status、8453、B number/hash、EIP1898 requireCanonical true、虚拟override地址和严格runtime模板；核三参、value=0、无from/nonce/签发、data固定、gas上限，以及override只有code且只有该虚拟地址。不得接受任意用户字节码“声称返回codehash”。
- 模板只含NUMBER/TIMESTAMP/CHAINID/EXTCODEHASH/PUSH/MSTORE/RETURN；从每个PUSH20实际地址推导去重列表及对应返回word索引，不信manifest另写索引。固定52word/1664B；meta3必须与B header/8453一致，49地址无重复、零hash/empty-account hash拒。扩批数或另opcode需新范围，不能借此跳未知。
- B证明仅用T272 REQUEST-B的blockHash以及T268独立header原件绑定；导出每地址code_identity为B点[valid_from=B,valid_to=B]，来源rawSHA+word_offset+runtimeSHA+requestSHA可追溯。L只有number/ts而无Lhash，保留作诊断对照，不给L canonical资格，不声明[B,L]期间未变；proxy implementation/配置升级/round/实时源缺证继续UNKNOWN。
- 指定离线翻转至少：错Bhash/chain/meta/地址序列/重复地址/word索引/长度/原rawSHA/请求SHA/selector or任意runtime/额外override/旧getCode冲突/zero及emptyhash；每例应UNKNOWN或拒，禁止给旧普通call放宽。三原raw样本抽核可复用T273独立输出，不能只hash元数据。
- 分级：本模块喂执行闸，按B类非作者high审diff+指定回归（同任务最多两轮），真实预飞不得用mock冒充。新真机0RPC加载真实B批量原件可验证消费；若需要新的真实RPC窗口/生产部署，另报具体run包，不借用T272已耗尽2次。

一级可据此裁是否放行窄适配；未批保持源码不变，晨间仍列BLOCKED，不让UNKNOWN进LIVE。
