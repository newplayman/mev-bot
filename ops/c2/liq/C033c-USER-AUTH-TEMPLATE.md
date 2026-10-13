# 供用户本人在 t2-liq 粘贴的授权原文（一级拟，2026-10-12 ~18:18Z；取代 C033b 版）

> 只能由用户本人粘贴到 t2-liq（codex）窗口；一级 / 二级转达的不算。

【用户授权 C033c】我同意并授权本轮按以下最终版执行：controller `e79dd69d65cec49d`、runner `f3738b213a2b8bea`、transport `2d8a3f4d187cc786`、funds_path `d85b8ccfd25aa1ab`、runpack `4085c721fdabbed7`、reconcile CLI `da827ee478876a57`、manifest `462220085fa15543`（一级 18:18Z 审核 ACCEPT，取代 C033b 版）。步骤：①用 reconcile CLI 只读核对 c020-c027-batch1-20261012T1615Z / nonce 256，四项证据全部通过才写入 RECONCILED_NOT_ONCHAIN，任一不过即停并报告；②部署上述版本到新机，做 fresh stage-budget 与 ProductionBackend 预飞；③批前停长录制，重跑 C020 batch1，参数不变：20 笔官方路由、0 ms、探针 EOA 零值自转账、日 gas ≤$1、10/16 前累计 ≤$3、单窗 1800 s、任何 UNKNOWN 即停、不跑第二批；④批后 ≤2 分钟重起长录制并确认 feed 连上。全程有任何不符即停，不得自行放宽。
