unattended, do not ask Proceed.
同任务R008公开doc第2次交付：独立tree /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r008-eira-doc，初版62b15b758f4f2ec827ce0cb35267769b44391262。父初审发现核心claim过度，最多5项修：
1首行标签[DONE]/[BLOCKED]规范，原报告保留git历史，新报告<=40行。将“条件拒绝后nonce安全可复用”改为不能仅凭-32003自动释放nonce/预算或重发：EIRA HTTP403 keyblocked同code，网络/聚合outcome未知必须UNKNOWN。写实际counterexample解释，真路线仍未试；不评资金动作授权。
2 primary源码追完整SendConditionalTx接纳路径而非仅Nitro PreTxFilter。公开OffchainLabs/go-ethereum/arbitrum/conditionaltx.go调用APIBackend.SendConditionalTx，要继续查backend CurrentBlock/StateAndHeader与options.Check、Nitrobackend实现，记录具体commit/行。若最早要求latest已落链header.Time>=S0，则可能等首S0块后才能接纳，是否损害第一S0块idx1？只作源码限定推论，RH/EIRA后端实际UNKNOWN。
3纠正“条件成立上链时间必满足/零gas/nonce可复用”的绝对词：检查在哪些阶段和header时间，有PreTxFilter可证明特定Nitro实现逻辑，不证明EIRA实际所有routes/queue/重组/执行成功；不要拿generic源码当RH实测。协议拒绝不是receipt，对账状态独立。不得承诺可提前hold等待。
4补免费sustained2/s/burst5/1s/20每10s/日20000字段，官方完整链接。区分同/跨entrydedup和32000UNKNOWN，不能自动retry/region绕限。blockNumberMin/Max实际Nitro字段是否L1BlockNumber需明确，未知不要硬映射RH L2 block。
5实际公开source获取输出和小段scratch证据文件SHA核，提交自己branch/status，新报告提供sourcecommit+URL。只公共docs/source，不SSH/key/sendendpoint(含ping/chainId)、不真实资金/交易/~/rh/feed；不删任何文件/dir/branch/reset/forcepush，不改共享树，tmp外置。旧材料不重写假原始证据，新增文件保存修订。父另有luna-high独立审正在核核心语义，会交叉审本报告。不要停在计划，不把“获取源失败”写成功。
