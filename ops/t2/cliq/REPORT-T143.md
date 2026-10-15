[BLOCKED] RH-HISTORICAL-DAY-REBUILD-NARROW-R1

候选源码与mock回归已交：`ops/c2/liq/rh-historical-rebuild-20261015T074244Z/`；报告 `REPORT-RH-HISTORICAL-DAY-REBUILD-NARROW-R1-FINAL.md`。
Rebuilder SHA `8a1a4523e659c9c18034ad26fdf7a2f7ecdf98212a2a7f9eec399a0e566c20d8`；native SHA `bb88b02c0598d79fb2fe638a36c41185e31b67e720a9c9f84bd80b36d4b89838`。
闭日模式固定读首块前一块与日末块/次日首块，核父哈希、UTC时间、完整nonce序列、canonical交易块及余额解释；前日proof连完整输入递归重建后才计入carry。当前日latest/pending闸保持。
Mock结果：10/14日费/窗口费=10/10 wei；10/15=20/20 wei；carry=30 wei。历史100条archive不消耗sender剩余46；47条拒绝；sender序列跨嵌套proof聚合并检查>=0.5秒间隔。
测试：原基线34/34 exit0，fee/early-smoke 25/25 exit0，全套43/43 exit0。socket guard本地假urllib探针被拦截，exit0。worker RPC/SSH/key/生产锁/账本写/签名/发送/部署均为0。
配置SHA叶差4；executor/runtime/initcode/授权SHA冻结。交付副本在OUT `delivery-final-r2-20261015T075603Z-2f0f1e3b`，delivery manifest SHA `d7320bd24f6927f0bc0e2b244588c3e64eef0dcf6205edfc8c6b9bea4e6b04ab`，逐文件1687项、错0。
BLOCKED原因：历史归档源真实性/家庭调用账需root或AGY预注册验证；实际历史输入重建、独立high复核及root同SHA只读尚未执行。实际root样本n=0，频率推断DEGENERATE，不计入裁决。
