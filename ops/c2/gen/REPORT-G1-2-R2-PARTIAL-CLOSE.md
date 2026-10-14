[DONE] G1②两质量轮部分收口：因果输入缺口，不构成工程资格PASS。

实际UTC 2026-10-14T10:18:59.722189+00:00。原agy首轮后见winner构造假pool不接收，R2 agy网络断线按本线两断线回退codex luna high77416；交付真实generator harness与预检。root重读summary.json并重算trace 406 行；原始state命中不等于可解码state，未来区块quote不允许借作历史因果输入。

实际counts（原raw）：
```json
{
  "causal_quote": 0,
  "decoded_state": 0,
  "events": 406,
  "generator_calls": 406,
  "mock_sign": 0,
  "raw_state_slot": 406,
  "state_miss_unknown": 406,
  "templates": 0,
  "timestamped_events": 0
}
```

未启动600s回放，没有真实签名或链上发送，不报资格PASS；缺timestamp/可解码position/因果quote就STATE_MISS_UNKNOWN，不能用获胜者金额补字段。harness ffd467ec...与summarySHA 978236c4d0014e417923370585f941a731ff066faa62a18ffbfad6fc32e51cae 原件保，下一同spec大轮不派。当前模板0只表输入不足，非机会已证伪。需要补原时点真实quote/state/事件时间而非更多模型重试。未修改生产sender或保护闸。
