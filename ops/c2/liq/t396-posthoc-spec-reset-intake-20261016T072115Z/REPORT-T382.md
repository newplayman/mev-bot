[DONE]
# T382 POSTHOC修复报告

- 最终入口 `/data2/liq-t382-posthoc-luna-r2-20261016T063512Z/candidate-source-v10/t382_posthoc_cli_v3.py`；真实运行记录 `run_t382_cli_amd_v8.command.json`，RC=0，stdout/stderr均保全。
- 自然输入为冻结 v31 `events.jsonl:19`，文件/行SHA分别为`d4fb38c07895fe207602518b6a8e3913b5bb7411f83a0067476371e3c319ae01` / `6ff2c1a60d291ac986a01f7166c2d889795970fe9e23e3578b1ed6e150169314`；would-send为真，T378 anchor pin通过，但T378 manifest不含v31文件引用，故source manifest binding=UNKNOWN。
- 原日志可取block/hash、calldata SHA与长度、amount/legs、gross estimate、gas_used/记录fee；nodestate companion提供header parentHash。
- raw calldata、caller/from、state semantics、runtime SHA、JSON-RPC id、request/response、receipt、quote引用、effectiveGasPrice均缺；N_POST_BLOCK与N_PREFIX执行均UNKNOWN、0 RPC。
- companion `nodestate-events.jsonl:19`行SHA为`c9e17574cadd701f6671c01c9b1f9f3c040e0399e1f2f3f3230594d1942ebe21`，header parentHash与line18行SHA `98716406d03fb69305e118c23a0371b3aee5fbbf836a1cb904c40d667a2b619a`中的N-1 blockHash相等，记`recorded_parent_link=BOUND`；缺独立来源锚，canonicality=UNKNOWN。候选交易前缀parent字段缺失。
- 记录gross/gas费用字段只作为原日志字段；未把记录fee当可结算gas fee。quote未绑定且effectiveGasPrice缺，economicnet与全局税/收益保持UNKNOWN。
- T373历史diagnostic单独列出两条SUCCESS；历史源码绑定标`BOUND_DIAGNOSTIC_SOURCE`，不作自然输入或production ACCEPT。
- T373真原件CLI变体：baseline + request id、call_index、calldata三种内存篡改均由实际子进程运行；见`run_t373_historical_cli_tampers_amd_v2.stdout`。原件无prefix_index，未伪造；quote为UNBOUND_LOCAL_QUOTE，quote tamper未测试。
- 自然入口CLI fixture baseline加8项负例：源行字节、错行、路径、错误anchor pin、自带expectedSHA自洗、companion calldata SHA、block hash、parent link；真实字段tamper均MISMATCH，见`run_t382_cli_tamper_amd_v8.stdout`。
- bootstrap已成功导入共享`/data2/liq-m3-four-gates-20261016T003232Z/rpc_pacer.py`并调用`claim(task)`；原命令和实际输出在`bootstrap_v2.command.json`与`bootstrap_v2.stdout`。
- AMD命令使用nice 10、4GiB address-space上限、无后台任务；入口默认封锁socket。未签名、发送、部署或请求生产准入。
- 组件、源输入、子进程命令/stdout/stderr/RC及SHA列于`T382-MANIFEST.json`；manifest自身SHA在`T382-MANIFEST.sha256`。
