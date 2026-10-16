[ESCALATE] T410：v3.1e窄规格已成，等v3.1d冻结后派码

2026-10-16T08:14:28.581372+00:00。规格 ops/c2/liq/specs/T410-V31E-UNSIGNED-POSTHOC-RECORDING-LUNA-XHIGH-20261016T081428Z.md，SHA 24760c190676ad2bc40bed2734a1bf42a38c07734b61d6b933e692e0f1ce4aaf。覆盖T407全部字段，公开unsigned cd0/final分相位、逐腿输入/输出/minOut、N态与执行环境、来源锚、未构造final拒伪造；无signedtx/key材料、不改签名意图。固定256×16KiB队列/8KiB calldata/32MiB新增内存/64MiB滚段/512MiB每run硬帽，纯writer线程编码与写盘，try_send满只记缺证，退出排空≤2s。原恰1fdatasync与业务闸不动。

计划codex luna xhigh第1次实现、一级只读审；当前未派/PID=null，明确WAIT_V31D_ACCEPT_AND_FROZEN_SHA。一级接收后才实填BASELINE-RECEIPT并在新/data2 ROOT开工，不改并发作者ROOT。本轮只起草，4在途模型不添槽。
