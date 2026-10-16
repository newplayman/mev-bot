[ESCALATE] T466 请求T1J逐SHA最终终审：新包SMOKE只读全路径READY_FOR_REVIEW。

- t2实际按已审argv046b9b73运行一次，exit0、33RPC；原result e99169d0f7b1ba32b0392ee70eb8dc6171672e19dc15e9bdb5b71d0ba9d19173。data_pass/stage_qualification_pass=true；key_read/sign/send/signer_factory_called均false，production_lock_touched/ledger_written均false。
- 根收137原件/逐SHA，33组请求注册SHA/响应SHA/HTTP200/id全同，只有预期eth_estimateGas BAD_LEG_COUNT错误，无发送RPC。五输入与批准值完全同（qual40c6），AUTH5358，SOURCE af881。
- 签前快照nonce latest=pending319、余额1798090000727195、head90033439/hash64b864f2、baseFee20274000、head_age0.7834455967s，head从prepare前移2块且闸pass；gasLimit156000/maxFee60582000/成本9450792000000≤3e13。该快照是readonly当时数据，live必须按冻结代码现取，不当成永久当前状态。
- readonly后本线只lstat key：ubuntu/0600/regular/65B/nlink1/非链接，未打开内容；t2原报告同口径。生产账本6行81020cf0与readonly副本一致，永久artifact可由冻结_load重载；本线未写账。
- 新原件ops/c2/liq/t466-smoke-readonly-final-intake-20261016T111440Z，COLLECTION-METADATA/ROOT-RPC33-CHECK/原stdout stderr exit/每RPC raw/result全文齐；未来live完整命令在EXACT-COMMANDS，readonly/live恰四差mode/out/ledger/lock。t2报告已原样附。
- 独审1c6de080b、level1 b77ae6cb1、专项e62816a1f及用户v3已贴A不变；请最终终审。终审前0签发。bootstrap10/17 00Z到期后须重做。此请求不是向t2下执行指令。
