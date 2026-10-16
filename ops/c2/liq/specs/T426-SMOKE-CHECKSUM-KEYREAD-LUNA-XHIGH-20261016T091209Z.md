禁止 rm/unlink/shutil.rmtree/os.remove/TempDir自动清理/覆盖重建。产物只追加新路径；测试mkdtemp只建不删。禁宽ps/args/cmdline/environ/pgrep，只查已知PID安全字段。禁读任何真实key/secrets，禁改AGENTS，禁动生产锁/账本/服务/feed，禁向t2下指令。
任务T426：sign/send窄修，第二档codex gpt-6-luna xhigh第1次。唯一允许输出OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t426-smoke-checksum-20261016T091209Z/evidence-20261016T091209Z；CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t426-smoke-checksum-20261016T091209Z；现在实际写码与跑测试，不只计划。不派子代理(单一作者/≤4槽)。
授权：一级09:09Z及直接用户消息裁，T273范围内只修签名地址/key_read诊断；不动费用/帽/闸，不用生产key，不运行真实预飞/签发/部署。0网络(socket全拦)；只离线合成key与chain31337测试。
基线唯一已冻结候选=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/rh-smoke-t361-negative-ni-20261016T060000Z，early_smoke19a1deffaf370478bc1a0bafcf014ad6bd5faee75c7cb7825c9e569a0416b653/create_entrypoint ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b/manifest4c2b5755。新唯一candidate复制原件，禁止就地改基线。复制完整85源及公开支持资料，必要configpin/manifest重新冻结，所有old→newSHA逐键列清；不能用旧ACCEPT冒充新版本资格。
真实根因证据 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t425-smoke-sign-failure-readonly-20261016T090750Z、ops/t2/liq/REPORT-T273-LIVE-001.md；实机eth-account0.13.7小写to TypeError，checksum合成签OK。_final_sign_gate已过，但R2FileSigner sign失败，真实key已按引用读取，CLI错误报key_read=false。
仅允许：
1. 所有进入签名字典地址字段from/to签名前to_checksum_address(或加载deployment时规范化)，保留原地址数值身份不变；CREATE没有to则不新增，非法形状必须拒绝。不放宽任何别的tx字段。readonly仍不得构造signer。
2. key_read真实跟踪：读前失败=false、真实读发生=true、无法证明可标UNKNOWN，任何异常不得无条件false。只记录状态，不落盘key/签名/rawtx/敏感异常repr。字段正确穿过constructor/sign/RPC失败分支与main日志。不要为可观测性改账户/密码格式。
3. 不再把公开地址TypeError无区分吞掉：安全错误码如SIGN_TX_ADDRESS_INVALID，禁止原样打印可能包含敏感tx/key的异常。
4. 合成key实测小写to→旧代码失败/修后真实依赖签名成功(只打印179B类长度/恢复地址是否匹配，不写签名字节)；合法checksum/非法地址/from身份/CREATE无to回归；key构造读前/读后异常truthful、readonlykey0/未授权sign0。新测试包含完整协调器到真实合成signer边界而非stub，避免再次假绿；禁止真实EOA/key参与。
重跑原112全套、gas专项7、T361 11负例(若位置见既有T393/T380审计原件，定位而不造测试数)，并新增专项，原stdout/stderr/rc全部保留；不改测试期望掩盖资金闸。源禁删scan与网络0证齐。
重要：native_wei.py、native_ledger_rebuild.py、r2_sender.py、合约/runtime/各帽规则本单必须SHA不变。生产ledger seq4 UNKNOWN保留；账本补终态不在本单，不能加settle或释放预留，也不能改native_wei。若其他阻断只列LIMITATIONS交回。
交付REPORT、candidate、narrow diff、源码85清单、原测试、test artifact合成标记、旧新SHA与pin差异、真实作者UUID。20min检查点，不在节点/实盘机编译；若AMD只/data2/nice10/≤4GiB。
