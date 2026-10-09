[DONE] T-008 R008-DOC公开来源证据修复

- 修复冻结基线 `f1bb8454f9a81dc84957e6f2d4714ecdd92444ea` 的报告及片段：SubmitConditionalTransaction 定位到 geth `conditionaltx.go:L33`；SendConditionalTx 定位到 `apibackend.go:L737`。`backend.go:L114` 与 Nitro `sequencer.go:L614/L780/L789` 原定位保留。
- 两个 Eira 官方 Markdown 页面和五个固定 commit 的 GitHub raw 源文件已实际获取，HTTP 全为 200；原始 body、URL/UTC/status/bytes/SHA256、curl 输出见 `scratch/r008-source-fetch/`。
- 证据：`scratch/r008-source-fetch/manifest.json` SHA256 `29348b71cedd3e411eac245e5e4871d985480724560758a06f57d635b0498e8a`；Eira send-http body SHA256 `75fd063ce24c03f07a13bec962588e3abe143103e01ac0d230cb300f3ed01697`；源文件 SHA 在 manifest。
- 官方 send-http 原文 L156–158 明确说明同 entry、30 秒内重复不计 limits；保留“options 随 RPC 入队、在候选 header 阶段检查；可能预提交但不保证 hold/包含”的限定，以及 EIRA/RH 真实后端 UNKNOWN、nonce 不因 `-32003` 释放、C3 NOT_READY。
- 验收：行号从保存的 raw body 按 `nl -ba` 核对；本轮未改生产代码、未触碰 key/feed/RPC/发送端点/节点/资金；未运行测试（纯文档修正）。
- 冻结基线：`f1bb8454f9a81dc84957e6f2d4714ecdd92444ea`；本交付位于新分支 `liq/r008-doc-repair`，未改作者 worktree 或共享 root 树。
- 收尾核验：`git status --short --branch` 为 `## liq/r008-doc-repair`（clean）；原作者 worktree 与 root worktree 未修改。
