[ESCALATE] T261 T259首稿工具验收REJECT，窗口保持0RPC

- 2026-10-15T21:24:51.965689+00:00：作者83681退出/697.14s，交867行driver+manifest/8mock通过原输出/README。代码存在不合安全条件的实分支，README结论不采。
- root实跑非mock_mode preflight的合成反例：源SHA错+坏ledger时仍正常返回，preflight_guard为PASS，ledger_before含error却吞掉。0网络、无生产写。证据 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t261-driver-reject-proof-40qja6ko/RESULT.json。
- 静态真实缺陷：public _dispatch_raw_socket从未acquire原host/native/hour共享闸；导入失败standalone PASS；source mismatch仅warn；core._read_ledger漏anchor致真账也必拒后被吞；paid响应read=lambda无size签名，与冻结transport.read(MAX_BYTES)不兼容；paid从function transport.urlopen_fn不存在属性取计时，会混用router耗时；永久4xx只覆盖4种码非全部。未执行此driver/0付费尝试。
- 原8测试主要mock_mode分支/手填指标，不能证明live分支护栏。保留原全部代码和原输出，不改事实为通过。
- 一级批准上限与cf73独审仍有效，未开物理窗口不算一次失败运行，不需重新授权。按阶梯v3同任务第2质量轮agy2 high T262定点修工具，0RPC、不改业务/冻结fee模块。再未达标按v3升codex luna xhigh或精确报一级，不三轮agy。
