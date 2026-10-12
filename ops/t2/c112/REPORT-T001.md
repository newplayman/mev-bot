[DONE] C112 S1 最终版 L1–L4 与 B6 代码交付

- 逐项报告：`REPORT-L1.md`（S1 发端与 21 项单测）、`REPORT-L2.md`（部署校验脚本，仅写未运行）、`REPORT-L3.md`（只读日对账）、`REPORT-L4.md`（七日 S0 签名影子）、`REPORT-B6.md`（健康度前置检查与 mock）。
- 验证命令：sender `python3 -m unittest test_sender` 21/21；research `python3 -m unittest test_research` 12/12；`forge test` mock 17/17，fork 3 项因未设置 `BASE_FORK_URL` 跳过；Python `py_compile` 与三个 shell `bash -n` 均通过。
- B6 早退只调用 `isHealthy` 后 revert `NotLiquidatable()`；测试估算包含 calldata intrinsic 为 38,627 gas，未调用 swap。
- 未运行部署、未连接主网/Flashblocks、未 SSH、未加载密钥、未广播；c2 需完成 B6 fork 复跑并交一级抽审，热钱包 keygen 仍由 c2 在新机负责。
- `git status` 无法读取：worktree `.git` 指向上级仓库时收到 `fatal: unable to access .../.git/config: Operation not permitted`；未尝试绕过，代码由 c2 按角色卡提交。
