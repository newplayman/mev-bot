# N015 Stacks 交付说明

- 任务编号：`N015-STACKS`
- 目标网络：Stacks 主网（Clarity VM，Nakamoto 主网阶段）
- 分支：`nevm/n015-stacks`
- 执行器：`gemini-3.8-flash-medium`
- 交付产物路径：
  - 代码工具：
    - `tools/onchain_research/n015_stacks_collector.py`
    - `tools/onchain_research/n015_stacks_probe.py`
    - `tools/onchain_research/n015_stacks_verifier.py`
  - 调研报告：`docs/onchain-research/nevm/N015_STACKS_CN.md`（<= 40 行）
  - 结构化指标：`ops/t2/nevm/N015/STACKS/RESULT.json`
  - N003 拟增行：`ops/t2/nevm/N015/STACKS/PROPOSED_ROW.json`
  - 交付说明：`ops/t2/nevm/N015/STACKS/DELIVERY_CN.md`
- 真实缓存数据与日志：
  - 原始冻结数据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/STACKS/20261010T221023Z`
  - 本轮复核数据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/STACKS/20261010T221023Z-quota-resume-medium`
  - 容量占用：约 4.8 MB（远低于 2GB 上限）
- 验证命令与实际输出：
  - 命令：`python3 tools/onchain_research/n015_stacks_verifier.py`
  - 输出：
    ```
    === [1] Verifying manifests and raw payloads in /Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/STACKS/20261010T221023Z ===
    Verified 17 raw tx pages and 209 candidate details. Total txs: 771
    === [2] Running verifier self-tests ===
    All 3 self-tests passed successfully.
    === [3] Analyzing census window transactions ===
    Census analysis finished: 13 proven cycles, 25 excluded candidates.
    Resume verification manifest saved to /Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/STACKS/20261010T221023Z-quota-resume-medium/verification_manifest.json
    ```
- 提交与状态：
  - Commit SHA: `bfac2ca82f252768c9f33647fd38b9029ae961fc`
  - 交付后状态：`git status` 为 `On branch nevm/n015-stacks; nothing to commit, working tree clean`
- 严格限制与安全遵守：
  - 零交易发送、零私钥/钱包接触、零付费及账户注册。
  - 仅使用公开免 Key REST 端点（Hiro API）。
  - 所有结论均由判据变量计算推导，不包含预设写死结论。
