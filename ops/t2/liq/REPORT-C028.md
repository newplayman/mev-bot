[DONE] C028：C020 batch1 专用离线资金配置生成器与回归测试已完成

- 新增 `ops/c2/liq/feedguard/make_c020_batch1_config.py`（SHA256 `b85201259ec95c293ccd6c95ab452bd9fcdb0f7dbfcecd341ba69e24b31ca5b6`）。只读输入文件并生成配置对象；不访问网络、不读取密钥内容；CLI 仅接受认证文件/环境变量引用，输出文件以 0600 独占新建且拒绝覆盖。
- 参数锁定为 batch1：feed 触发、`rh_official`、0 ms、20 笔、固定探针 EOA、日预算 $1、累计预算 $3、1800 秒窗口；明确记录 EOA→EOA、value=0。不同 policy 一律拒绝。
- 输入钉 SHA：R028 模板 `82c6ed01883f025b647e34a424bf2545028d9b1618c567984717d230944a2fbf`；registry `407f9c8c47bbe571d19c809ec98f76c24931056777bf836b03ed48667f140a1f`；target evidence `f3c8a8a82bb34feeb0e36721aaf89aa4932dfadc6f737ab95dca1785d655d1bb`；真实 C024 golden event `8ada22ada9ee381e85bd15389e2e67d93c1f5b1ddc943c8955802e9ccf00bf8a`。
- 新增 `ops/c2/liq/tests/test_make_c020_batch1_config.py`（SHA256 `a424263ee0cbe08be20887ca676293b4a85a5ba29a350b9a5b1734397d172dee`）。13 项通过：真实录制事件的 raw_tx/RLP 字段正例；生成结果通过不可变 R028 runner 本地配置校验；10 类授权参数漂移拒绝；输入/报价漂移拒绝；0600 独占写入且不覆盖。
- 定向测试：`python3 -m pytest -q ops/c2/liq/tests/test_make_c020_batch1_config.py` → **13 passed in 0.10s**。测试临时目录在外置盘 `/Volumes/My Passport/Local-Migrations/codex-t2/tmp-pytest-c028/`。
- `make_timed_config.py` 未修改，当前 SHA `eaa8862cb5b6a4e25215f46739a89e0730c32cce5dd3563acfe50aa7418f2f1b`。未运行新 helper 的 CLI，未生成生产配置、部署、激活、连接 feed、签名或广播；C027 仍须由一级按独立预飞流程处理。
