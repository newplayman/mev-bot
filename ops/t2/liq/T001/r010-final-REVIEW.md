[DONE] R010 FINAL 离线审查完成（不构成 C2/C3 或真钱放行）
审查时段：2026-10-09 16:11–16:14Z；仅读本地 raw/fixtures/code，无网络、SSH、RPC、feed、钱包或真实凭据访问。
Frozen worktree HEAD=5a79ebdbbe2fac5fa37eae0924de6fbb0e43dce2；source commit=d8bace42cb470224fa85508839ea94ab90cd3adc（可解析）。
source SHA 核对通过：r010_rpc_compare.py fd7fc9509035c37a12b7cb00ac4c505e657c0ae66acc97e8d3cc6391c5d4e119；wrapper 67ed12ac59d7ffcd7a676a29bb9ba683c72f10e835edb8e71f5310f71e2fb670。
raw manifest SHA/bytes=efde3f5a467aea456f8f21fa38cd1df29ce14c8afd240d65665d3a6ef49fca15/9348；summary=e5c9d3b78ff7ab347dcd79938a370c6543dc6eb3603e7ed643589295c48e9542/4395。
四源 raw SHA/bytes 均与 manifest 一致：official 3bfab2781f398f70809f74b3fa890c6dcce2df98f300e3188a28fa5360767b85/1835236；main 7fc28b5e479488086eb692a2b1157528373a34419bbee9638be5ba3d0ab375d5/1803105；shadow e5bbcd101ba9726ad58a2e21544ba15407f595286b5b04340535a5a3ec80dbdf/1806243；Alchemy 13de602cdda6c1b51be1a42b87de5342f1a9be3a589b702cc6b597704f7972dd/1787026。
独立审计脚本：ops/t2/liq/T001/r010_final_audit.py；结果：/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r010-final-audit-output-20261009.json，SHA=8f629f6b6981733ed6d76e321027224c39ad1ab92e7918b1d218925781cab076。
复算确认每源全部 HTTP method start 相邻最小 gap：official 1.070144s、main 1.114843s、shadow 1.115325s、Alchemy 1.090641s；1 秒滚动窗最多 1 start/源，符合 ≤2 rps。
stop=16:09:10.989636Z、hard=16:09:15.989636Z；raw 无 stop 后 start、无 hard 后 complete；summary end=16:09:10.989985Z。stdout 丢失/exit 255 由重建说明披露，summary 有正常结束记录。
HTTP 200：official 1663、Alchemy 1541、两 Chainstack 各 1551；429/4xx=0。main、shadow 各 1 URLError（HTTP status 0，约 5s），其余错误 0；故本样本没有实际 Retry-After/cooldown 触发证据。
JSON-RPC valid 标志全为 true（HTTP 200），但归档未保存 response 的原始 JSON-RPC id，不能仅凭 raw 独立重验返回 id；实现代码有 request id 相等校验。有效 ABI 32-byte eth_call RTT p50/p90/p99 ms：official 25.276/28.803/39.213；main 74.344/83.035/111.197；shadow 74.601/83.668/119.838；Alchemy 198.907/283.283/306.656。
513 个四源共同有效 header 高度均 hash 相同，无冲突；共同有效 eth_call 目标 N=511，四值全部一致。First-seen（用响应完成单调时钟、linear interpolation）复算与 summary 相同；p50/p90/p99 ms：official 759.131/1414.833/1711.697；main 0/24.646/552.818；shadow 0.674/33.695/343.119；Alchemy 445.297/713.314/864.668。
先前有效 null 可界定的样本：official 121/513、main 11/513、shadow 11/513、Alchemy 0/513；其余 left bound UNKNOWN。轮询槽 1.05s，故首见差值受轮询量化/响应 RTT 影响，不代表纯网络优势或可交易领先。
共享 endpoint alias 是否真实同端点：脱敏 raw 无法独立证明，记 UNKNOWN；manifest 声称 singleton endpoint groups 仅作记录，不视为实证。
定向测试实跑 `python3 tools/onchain_research/test_r010_rpc_compare.py`：12 项 PASS，含 host lookalike/userinfo、HTTP 4xx/429 gate、null/error/header、ABI word。独立复算命令 `python3 ops/t2/liq/T001/r010_final_audit.py` 输出与 summary 除无差异；`git diff --check` PASS。
审查结果：样本/代码声明的速率、截止、响应与共识指标得到支持；限制如上。未改生产代码；未声称 C2/C3/真钱放行。
提交后 HEAD、git status 见最终回报；只提交本报告与离线审计脚本。
