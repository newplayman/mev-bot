[DONE] S1-POSTDEPLOY

## 完成内容

1. `tools/base_liq/sender/s1_config.live.json` 已填部署地址 `0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF`，`live` 仍为 `false`。
2. 保留 prelaunch 已有产物优先、不重编译的行为，以及 CBOR 元数据剥离和 immutable slot 屏蔽。增加 `--expected-creation-sha`、`--expected-runtime-sha`；产物 creation SHA 与屏蔽 immutable 后的 runtime SHA 必须分别匹配 pin。参数缺失、pin 不匹配均返回 FAIL。链上代码短于 immutable slot 时捕获 `ValueError` 并以字节码不匹配 FAIL 返回。
3. `deploy_s1.py` 部署后对 `owner()`、`morpho()` 和 runtime code 最多重试 3 次，间隔 2 秒，读取均使用 receipt 的 `blockNumber`。sendRawTransaction 成功后记录广播状态和 tx hash；之后异常输出 `broadcast:true`、tx hash、`post_deploy_check: failed`。

## 验证

运行命令（`tools/base_liq/sender`）：

```text
python3 -m unittest test_deploy_s1 test_prelaunch_check test_sender
```

输出：`Ran 73 tests in 0.394s`，`OK`。覆盖包括：两次空/错误 owner 后第三次正确、三次错误失败且错误结果标记已广播、回读使用 receipt block tag、artifact creation 字节节改动失败、缺少 SHA pin 失败、仅 immutable slot 不同仍通过，以及链上短代码触发 immutable 越界时返回 FAIL。

本任务未部署、未广播、未启动 sender。
