# T566 未决项与放行边界

## 仍未闭合的T551→批量协调器接缝

1. 唯一可用的T551样本文件 `T551-writer-offline-records.jsonl` 只有两条历史LAB回放记录；记录标记 `sample_context=LAB_REPLAY_ONLY`、`producer_boot_id=LAB-REPLAY`、`clock_basis=LAB_REPLAY/linux:CLOCK_MONOTONIC`。它们可证明公开字节的historical BOUND和V2拒绝，不可通过生产freshness。
2. 冻结的T551 writer实现 `references/t551/source/g2_contract.rs:70-94` 只向原record的`would_send`追加schema规定的九个unsigned calldata字段。对冻结的T551 source及schema做精确字段检查，没有 `sender_intent_reference`、`gas_evidence_reference` 或 `tax_evidence_reference`。当前sender的`RuntimeIntent`仍要求与raw record绑定的gas和zero-tax证据路径/sha，并需要由同一快照派生的prepared intent。
3. 新CLI现将这些缺项列在`missing_runtime_source_fields()`并fail-closed；不能由wall time、mtime、调用方prepared时间、测试投影或calldata hash推导真实gas/tax/当前链头，也没有猜值。实时路径在缺项时只写NOT_READY并退出，不读signer、不取生产锁、不写真实ledger、不签名或提交。
4. 由于缺真实同机T551 `SHADOW_WOULD_SEND`输出和上述source-bound输入，本轮没有执行production RPC、没有执行完整readonly CLI到签前读链边界，也没有执行live CLI。测试中的T551记录是LAB fixture；共享协调器两笔回归只使用127假服务、candidate内合成ledger/锁及内存signer。

## A审和其他生产前置

- 一级最终A类审查、当日320 current proof、实际生产readonly、最终host/source SHA、6小时数据、POSTHOC阈值、正式前置evidence、冻结SMOKE最终native pin重基和生产批次用户最终绑定均未在本代码测试任务中完成。
- 当前报告和代码均为`NOT_READY`。本轮不生成live命令、不改任何生产源/锁/ledger、不做一级审查，也不构成签发或资金授权。

## 代码范围

- T566候选只改active `arb_candidate.py`、`arb_runtime_adapter.py`、新增`r7_batch.py`及离线测试；冻结native、bridge、R2签名/提交原语、head gate、binary runtime及T551 producer源字节不变。
- `arb_candidate.py`旧研究Harness里仍有FX/USD helper，但active CLI `main()`已转到R7批量入口；R7共享sender runtime按固定wei caps执行，不调用旧USD helper。没有修改冻结模块来消除这段旧代码。
- 没有编译Cargo/Rust；没有在AMD或节点机运行；Mac所有新文件与pytest临时目录均在本T566外置盘ROOT。
