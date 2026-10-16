# T1J 只读拷贝：T464 冒烟 live#2 原始 RPC 录制（2026-10-16T11:50Z）

- 来源：实盘机 rh-smoke-ready-20261016T110531Z/execution/live-out-001（42 组 rpc request/response/http/registration + pre-sign-proof）与 verification/T464-live.{stdout,stderr,exit}。
- 172 个文件 REMOTE-SHA256 与 LOCAL-SHA256 逐项一致。
- 用途：授权原文第 3 条要求的'本次真实 RPC 录制回放到合成 key 签名边界'测试。关键帧：rpc-034（块 90036606，basefee 20032000）、rpc-035/040/042（最新块 90036610/11，basefee 20126000/20150000）。
