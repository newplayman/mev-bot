[ESCALATE] T382 POSTHOC入口修复交付，未满足自然候选完整call/raw/event/source绑定，需升级评估。

- 主入口 `/data2/liq-t382-posthoc-luna-r2-20261016T063512Z/candidate-source-v10/t382_posthoc_cli_v3.py` 实际运行RC=0；记录 `run_t382_cli_amd_v8.command.json`，无RPC。
- 自然观察：events.jsonl:19 与 nodestate-events.jsonl:19；原文件SHA、行SHA记录于本报告早期版本及最终manifest。原日志有calldata SHA/长度，无raw calldata、caller/from、状态语义、JSONRPC req/resp、receipt、trusted quote。
- T378 manifest独立pin已核，未含v31源文件引用；source manifest binding=UNKNOWN。parent link只证冻结记录间链接，canonicality=UNKNOWN。
- execution、economicnet、税/收益均UNKNOWN；recorded fee不是结算fee；production admission=NOT_REQUESTED。
- 自然入口CLI baseline+8 tamper，历史T373 baseline+3 tamper均有真实输出/RC；prefix与quote差异缺原字段/可信报价，未测试。
- 成功历史T373诊断独立分列；不作为自然候选或生产准入。
- 共享pacer导入与claim(task)成功原件见bootstrap_v2.*；代码、输入、输出、命令及AMD镜像见最终manifest。
- 偶然创建的 `ops/t2/cliq/REPORT-T381.md` 在本WT内且未修改；新报告路径为 `ops/t2/cliq/REPORT-T382.md`。
