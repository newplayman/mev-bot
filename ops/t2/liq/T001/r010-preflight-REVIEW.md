[BLOCKED] R010 shadow loader增量复审发现host白名单过宽

- 最新review对象：`liq/r010-rpc-compare` HEAD `d475a29caf4b48636fa0728aac5bd803a239dd20`；main runner SHA256 `a621723add1c166328ffb5a03eea7d893f8bca2d5199c676cca888a7e8330638`，writer tree clean。父/作者报告现场shadow bootstrap失败为0 RPC，诊断仅暴露获准shadow文件变量名`RH_SHADOW_RPC_HTTP_URL`；本审查未读真实env/不访问现场。
- 12项离线mock tests、py_compile、`git diff --check`通过。shadow筛选仅由独立bash进程source传入文件，stdout为捕获的NUL分隔私有pipe，值不进argv/终端/日志；`run()`仍在loader前限定三条真实路径。fixture确认HTTPS p2pify选择、相同URL alias去重、不同URL歧义fail-closed、WSS/无关provider拒绝；ambiguous错误仅列变量名。
- 阻塞：`r010_rpc_compare.py` shadow host判定用`"chainstack" in host`任意子串。离线反例`not-chainstack.attacker.invalid`被当成合法HTTPS候选并返回。该逻辑可能从授权文件误选匹配变量名但实际指向无关host的endpoint；须改为明确可信domain suffix allowlist并补lookalike negative fixture。
- 输出证据：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r010-review-20261009T153000Z/shadow-loader-fixtures.log`、`shadow-loader-boundary-final.log`；源码SHA复核由`shasum -a 256 tools/onchain_research/r010_rpc_compare.py`得到上列值。
- 此修复前不通过启动gate。R010此前4xx分组停止、429共享退避、1795s停止新HTTP/1800s外墙、raw路径与三来源隔离仍依前次审查；writer称taskroot已stage三文件且raw尚不存在，须父按最终manifest/SHA复核后再启动。
