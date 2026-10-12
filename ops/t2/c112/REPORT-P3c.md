[DONE] P3c：部署后 morpho() 校验改用正确选择器 0xd8fbc833，新增 keccak 断言单测。

## 改动

- `tools/base_liq/sender/deploy_s1.py`：`morpho()` 选择器从错误的 `0x6dc7e1a0` 改为由 `keccak(text="morpho()")[:4]` 生成的 `0xd8fbc833`；owner 校验改用具名常量。
- `tools/base_liq/sender/test_deploy_s1.py`：新增单测，断言 `MORPHO_SELECTOR == keccak("morpho()")[:4]` 且等于 `0xd8fbc833`。
- 保留 c2 对 `fork_rehearsal.py` 的 `_capture_test_key(proc, timeout_s=600)` 修改。

## 选择器核查与验证

- 对照 Keccak 复算：`owner()` = `0x8da5cb5b`、`morpho()` = `0xd8fbc833`、`balanceOf(address)` = `0x70a08231`、`latestRoundData()` = `0xfeaf968c`；代码中的其余硬编码选择器与对应签名一致。其余 fork harness 调用选择器由签名动态生成。
- `python3 -m unittest tools.base_liq.sender.test_deploy_s1 -v`：1 test，OK。
- `git diff --check`：通过。
- 未运行 fork 彩排；请 c2 使用现有代理重跑部署校验及完整彩排。
