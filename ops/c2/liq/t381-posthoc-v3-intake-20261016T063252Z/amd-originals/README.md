# T378 候选绑定实验

入口：`scripts/liq_posthoc_candidate_cli_v10.py`，严格 binder：`scripts/liq_posthoc_binding_v3_t378_final4.py`。
输入由 `tools/make_t373_input_v8.py` 从 T373 冻结原件逐字节生成；原始请求、响应及独立来源 SHA 均由实际读取计算。
两条 T373 样本标为 `N_POST_BLOCK, diagnostic=true`：原固定态为 N-1，目标标记为 N；不构造成 PREFIX，也不视作自然候选。
CLI 默认离线；7 个真实 CLI 子进程均由 socket audit hook 禁止网络。未运行 `--rpc`，未访问 8547。
`tests/run_t378_checks_v9.py` 覆盖基线、calldata/quote/id/parent/prefix 篡改和来源 manifest 自洗。
`MANIFEST.json` 由 `tools/build_manifest_t378.py` 对实际文件字节生成，包含输入、代码、测试和运行输出。
生产准入独立于诊断 CLI；本包不授权交易或部署，毛利事件值不等于净收益。
