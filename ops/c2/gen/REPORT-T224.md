[DONE] T224：T222裁A最小gen改动与局部离线验收完成；进入真机演练准备，未运行observer/未获付费试跑授权。

- 实现：ops/c2/gen/scheme_c_t224/gen_c112_base_shadow.py，SHA256 05982211344bb2be17f9c5aa5b9d0feb76aa7398bb3f49ec79d33fd8089bd922；基线1bee0c55。严格等于已写PROPOSED patch，实际+7/-3（15–40是估算，未凑行）。只改_prefetch_paid_morpho_logs与process_block；另35个类方法AST未变，其余4模块字节相同。新bundle在/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-c-gen-root-t224-9w93iilc/bundle，旧原件保留。
- 行为：去逐块public eth_getBlockByNumber与对应比较；保原2–20范围/hash格式/冲突/重复/排序/cache；唯一日志块循环poll_head(4s)/write_heartbeat/STOP；events/positions/liquidations新行标canonical=UNVERIFIED。未把研究数据改成独立核验，未伪造hash，原cursor/gap/费用与参数不变。
- 本地真实方法测试：指定脚本17/17，失败0/错误0/network attempts0/exit0，0.004s；没有discovery/自动删除。调用本轮完整模块方法，17项覆盖排序/空缓存/格式/范围/冲突/去重/STOP/poll失败/三文件标记/cursor/gap/无日志/状态失败。门控与decoder为stub，不能声称真实心跳或网络节奏过闸。原命令和输出：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-c-gen-root-t224-9w93iilc/TEST-EXEC.json；方法结果/三trace：test-artifacts/RESULT.json。
- 唯一非作者high27953/guard27952实际exit0、109.37s，书面接受局部diff/测试；root对三trace方法计数与关键状态3/3。原件/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-c-gen-t224-independent-sv0f1xxk/RAW-STRUCTURED-REVIEW.json；repo留NONAUTHOR-REVIEW.json与ACCEPTANCE.json，模型请求为gemini-3.8-flash-high，backend身份未公开故UNVERIFIED。不把其全系统REJECT当实际运行失败：组合路径未评估。
- 防删扫描：新增测试与diff无unlink/rmtree/os.remove/TemporaryDirectory/TempDir调用；临时输出mkdtemp只建不删。新增源码与5模块bundle写新路径，无生产覆盖/进程动作/密钥读取。
- 演练准备：SCHEME-C-GEN-T224-REHEARSAL-PREP-CN.md 已落，列新run_id/controller pins、真实public≤3+paid/sign/send stub、原状态/S0不变核、保现场停；本轮未发真实public，0生产RPC/新增0CU/$0。不能复用0953旧批准。
- 仍有输入缺口：此最小gen不包含scheme_c_v1市场/borrower/来源桥，不改旧topic3研究解析或S0；sender仅等本人在t2-c112贴授权，本线未派。oracle-only/无日志覆盖UNKNOWN，缺证据仍拒；3块/6秒/30秒、STOP/费用/身份闸不得放宽。
- 因此本项DONE仅指局部代码与离线验收；真机完整public演练、sender/候选桥及新试跑审批包未完成，不开启LIVE或observer。
